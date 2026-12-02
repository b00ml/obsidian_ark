"""Job lifecycle through the real `ark serve`: cap, order, restart, rerun, budget, conflicts.

Ticket 03 (`03-job-lifecycle`) is the same seam ticket 02 opened: a plugin calls `ctx.jobs`, the
service runs the job, and everything observable is public - the HTTP record, the files under
`.ark/jobs/`, the Git history, and the `tools` array the fake model received. Nothing here
imports the engine.

The test-only plugins live in `~/.ark/plugins/` (the `test_plugins_serve.py` pattern), so a
scratch plugin is never shipped to a real vault. `lifecycle` is the plugin under test; it
registers a durable finish handler at setup and appends what that handler saw to a file, which
is how "the callback ran exactly once" is asserted without trusting the engine's bookkeeping -
and, after a restart, from a different process than the one that wrote it.
"""

import json
import os
import signal
import subprocess
import sys
import time
from datetime import date

import httpx
import pytest
from test_confirmation import ENV
from test_jobs_serve import job_toml

#: Where the test plugin appends every finish callback it actually received. The path arrives
#: through the environment, like every other test-only knob in this repo, so the plugin itself
#: needs no knowledge of the vault's absolute location.
CALLBACK_LOG = "ARK_TEST_LIFECYCLE_CALLBACKS"

LIFECYCLE = '''
import json
import os

def setup(ctx):
    def record_finish(record):
        """The submitter's durable handler: called once per terminal job, in any process."""
        path = os.environ["ARK_TEST_LIFECYCLE_CALLBACKS"]
        with open(path, "a", encoding="utf-8") as stream:
            stream.write(json.dumps({"id": record["id"], "status": record["status"],
                                     "error": record["error"]}, ensure_ascii=False) + "\\n")
        return {"observed": record["status"], "plugin_saw": record["commit"]}

    # Registered at every start, which is what makes a job that ends after a restart reachable.
    ctx.jobs.on_finish(record_finish)

    async def submit(request):
        data = await request.json()
        job_id = ctx.jobs.submit(data["kind"], data["input"],
                                 exclude_tools=tuple(data.get("exclude_tools") or ()),
                                 allow_tools=(
                                     None if data.get("allow_tools") is None
                                     else tuple(data["allow_tools"])
                                 ))
        return {"id": job_id}

    ctx.http("/submit", submit, method="POST")
    ctx.http("/jobs", lambda request: {"jobs": ctx.jobs.list()})
'''

#: A second enabled plugin that owns none of `lifecycle`'s jobs: the ownership check's negative.
PEER = '''
def setup(ctx):
    ctx.http("/jobs", lambda request: {"jobs": ctx.jobs.list()})
'''


@pytest.fixture
def plugin_dirs(tmp_path, monkeypatch):
    """`lifecycle` and `peer` under a throwaway `~/.ark/plugins`, never the real home."""
    home = tmp_path / "home"
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    logs = tmp_path / "callbacks.jsonl"
    monkeypatch.setenv(CALLBACK_LOG, str(logs))
    plugins = home / ".ark" / "plugins"
    for name, code in {"lifecycle": LIFECYCLE, "peer": PEER}.items():
        directory = plugins / name
        directory.mkdir(parents=True)
        (directory / "backend.py").write_text(code, encoding="utf-8")
        (directory / "ark-plugin.toml").write_text(
            f'name = "{name}"\nversion = "0.1.0"\nrequires_ark = "0.1"\n'
            'backend = "backend.py:setup"\n',
            encoding="utf-8",
        )
    return plugins


def start(start_serve, fake_model, *, daily: int = 1000000, session: int = 100000):
    """A serve whose enabled plugins are `lifecycle` and `peer`, over the shared job config."""
    toml = job_toml(fake_model.api_base, daily=daily, session=session).replace(
        'enabled = ["runner", "runner2", "peer"]', 'enabled = ["lifecycle", "peer"]'
    )
    return start_serve(toml=toml, env=ENV, seed_commit=True)


def submit(http, *, kind: str = "probe", prompt: str = "跑一个作业", **extra) -> dict:
    response = http.post(
        "/v1/plugins/lifecycle/submit", json={"kind": kind, "input": {"prompt": prompt}, **extra}
    )
    assert response.status_code == 200, response.text
    return response.json()


def job(http, job_id: str) -> dict:
    response = http.get(f"/v1/jobs/{job_id}")
    assert response.status_code == 200, response.text
    return response.json()


def statuses(http, ids: list[str]) -> list[str]:
    """The status of each job, read from the HTTP record (never from engine memory)."""
    return [job(http, job_id)["status"] for job_id in ids]


def wait_status(http, job_id: str, wanted: str, timeout: float = 90.0) -> dict:
    """Poll one record to `wanted`; a monotonic deadline, never a fixed sleep."""
    deadline = time.monotonic() + timeout
    while True:
        record = job(http, job_id)
        if record["status"] == wanted:
            return record
        assert time.monotonic() < deadline, f"job {job_id} stayed {record['status']}"
        time.sleep(0.02)


def wait_until(condition, what: str, timeout: float = 90.0) -> None:
    """Poll a predicate with a monotonic deadline, so no test asserts on elapsed time."""
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, f"timed out waiting for {what}"
        time.sleep(0.02)


def callbacks(tmp_path) -> list[dict]:
    """Every finish callback the plugin actually received, in the order it received them."""
    path = tmp_path / "callbacks.jsonl"
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def git(server, *args: str) -> str:
    return subprocess.check_output(
        ["git", "-c", "core.quotePath=false", *args],
        cwd=server.vault, text=True, encoding="utf-8",
    )


def tool_call(name: str, call_id: str, **arguments) -> dict:
    return {
        "tool_calls": [
            {
                "index": 0,
                "id": call_id,
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(arguments, ensure_ascii=False)},
            }
        ]
    }


def recorded_tools(server) -> list[dict]:
    """The run log's tool-call entries, in order: what the model called and whether it worked."""
    path = server.vault / ".ark" / "agent-runs.jsonl"
    if not path.is_file():
        return []
    entries = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [entry for entry in entries if entry.get("type") == "tool_call"]


# ------------------------------------------------------------------ concurrency, then order


def test_at_most_two_jobs_run_and_the_third_waits_for_a_slot(start_serve, fake_model, plugin_dirs, tmp_path):
    """Three submissions: exactly two reach `running` while the model is held, the third stays
    `queued`; releasing the model lets all three finish.

    The gate is the fake model's own `hang` flag, so every assertion is on record states
    sampled while the work really is in flight - never on elapsed time.
    """
    fake_model.hang = True
    server = start(start_serve, fake_model)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        ids = [submit(http, prompt=f"作业{index}")["id"] for index in range(1, 4)]

        wait_until(lambda: sorted(statuses(http, ids)) == ["queued", "running", "running"],
                   "two running and one queued")
        # Held steady: a cap of 3 would show three `running` here on the next sample.
        for _ in range(5):
            assert sorted(statuses(http, ids)) == ["queued", "running", "running"]
            time.sleep(0.05)

        fake_model.hang = False
        fake_model.release.set()
        for job_id in ids:
            wait_status(http, job_id, "succeeded")

    assert len(fake_model.requests) == 3


def test_queued_jobs_start_in_submission_order(start_serve, fake_model, plugin_dirs, tmp_path):
    """The slots go to the first two submissions, not to whichever tasks the loop scheduled
    first, and the third starts only after one of them ends."""
    fake_model.hang = True
    server = start(start_serve, fake_model)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        ids = [submit(http, prompt=f"作业{index}")["id"] for index in range(1, 4)]
        wait_until(lambda: sorted(statuses(http, ids)) == ["queued", "running", "running"],
                   "the cap to hold the third job")

        holding = statuses(http, ids)
        assert holding[:2] == ["running", "running"]
        assert holding[2] == "queued"

        fake_model.hang = False
        fake_model.release.set()
        records = [wait_status(http, job_id, "succeeded") for job_id in ids]

    started = [record["started_at"] for record in records]
    assert all(started), started
    assert started == sorted(started), started


# ------------------------------------------------------------------------------- restart


def test_a_restart_turns_queued_and_running_jobs_into_interrupted(start_serve, fake_model, plugin_dirs, tmp_path):
    """Two jobs in flight and one queued when the service stops; on the next start every one of
    them reads `interrupted`, with the reason on the record, and none of them resumes."""
    fake_model.hang = True
    server = start(start_serve, fake_model)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        ids = [submit(http, prompt=f"作业{index}")["id"] for index in range(1, 4)]
        wait_until(lambda: sorted(statuses(http, ids)) == ["queued", "running", "running"],
                   "two running and one queued")
        # A record reads `running` as soon as the worker writes it, which is *before* the run
        # gets as far as its first model request - and a cold process spends seconds in LiteLLM
        # setup before that request lands. Sampling the count here alone therefore raced the
        # model and read 0 about as often as 2 (deterministically 0 on a cold interpreter, which
        # is why this test failed 10/10 in isolation while a warm whole-file run passed). Wait
        # for the two in-flight runs to actually reach the model, so the assertion below still
        # proves what it claims: exactly those two asked, and the restart resumed nothing.
        wait_until(lambda: len(fake_model.requests) == 2, "both running jobs to reach the model")
        asked_before = len(fake_model.requests)

        server.restart()
        fake_model.hang = False
        fake_model.release.set()
        records = [job(http, job_id) for job_id in ids]

        assert [record["status"] for record in records] == ["interrupted"] * 3
        for record in records:
            assert "重启" in record["error"] and "中断" in record["error"]
            assert record["ended_at"] and record["started_at"] is None or record["started_at"]
        # Nothing was resumed behind the restart: only the two that were running ever asked.
        assert len(fake_model.requests) == asked_before == 2


def test_an_interrupted_jobs_writes_are_a_committed_snapshot_not_a_dirty_tree(
    start_serve_subprocess, fake_model, plugin_dirs, tmp_path
):
    """A job killed in the middle of its run leaves no uncommitted worktree change.

    This is the crossing the ticket names: the process is killed while the job's write sits in
    `.ark/operations/`, and after the restart the note's bytes are in a commit whose subject
    says the turn was incomplete, the record reads `interrupted`, and `git status` is clean.
    Core's recovery runs before the record sweep (`_assemble` calls `create_server` first), so
    the record can never claim a state the worktree contradicts.

    A subprocess serve is the only honest way to kill mid-run: the in-process runtime's stop
    unwinds its own exit stack, which is exactly the path a hard kill does not take.
    """
    # A callable reply keeps the job alive past its write, so the kill provably lands while the
    # operation is still open - not in the gap between the write and the settle.
    def hold(body):
        fake_model.release.wait()
        return {"content": "写了"}

    fake_model.script = [
        tool_call("mcp__ark-core__write", "w1", path="被杀.md", content="# 被杀\n写了一半\n", mode="create"),
        hold,
    ]
    server = start(start_serve_subprocess, fake_model)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        accepted = submit(http, prompt="写一篇然后被杀")
        wait_until(lambda: (server.vault / "被杀.md").is_file(), "the job's write to land")
        # The operation record is on disk and the job is still running (it is blocked on `hold`).
        assert job(http, accepted["id"])["status"] == "running"
        assert list((server.vault / ".ark" / "operations").glob("*.json"))

        pid = json.loads((server.vault / ".ark" / "core.lock").read_text(encoding="utf-8"))["pid"]
        # SIGTERM is how this platform terminates a child; on POSIX the hard kill, so no exit
        # stack runs and the operation record is all recovery has to work from.
        os.kill(pid, signal.SIGTERM if sys.platform == "win32" else signal.SIGKILL)
        fake_model.release.set()
        server.restart()

        record = job(http, accepted["id"])
        assert record["status"] == "interrupted"
        assert "重启" in record["error"]

        # The write is committed under the recovery subject, and the worktree holds nothing.
        recovered = git(server, "log", "-1", "--format=%s", "--grep=Incomplete turn").strip()
        assert "Incomplete turn" in recovered
        assert (server.vault / "被杀.md").read_text(encoding="utf-8") == "# 被杀\n写了一半\n"
        assert git(server, "status", "--porcelain").strip() == ""


# --------------------------------------------------------------------------------- rerun


def test_rerun_submits_a_new_job_with_the_same_input_and_leaves_the_original_alone(
    start_serve, fake_model, plugin_dirs, tmp_path
):
    """A failed job reruns as a new id with identical `input`; the failed record keeps its own
    status, error and end time, byte for byte."""
    fake_model.script = [{"status": 503}, {"content": "重跑成功"}]
    server = start(start_serve, fake_model)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        accepted = submit(http, kind="synthesize", prompt="会失败再重跑")
        failed = wait_status(http, accepted["id"], "failed")
        original = server.vault / ".ark" / "jobs" / f"{accepted['id']}.json"
        original_bytes = original.read_bytes()

        rerun = http.post(f"/v1/plugins/lifecycle/jobs/{accepted['id']}/rerun")
        assert rerun.status_code == 200, rerun.text
        new_id = rerun.json()["id"]
        assert new_id != accepted["id"]
        succeeded = wait_status(http, new_id, "succeeded")
        unchanged = job(http, accepted["id"])

    assert succeeded["input"] == failed["input"] == {"prompt": "会失败再重跑"}
    assert succeeded["kind"] == failed["kind"] == "synthesize"
    assert succeeded["plugin"] == failed["plugin"] == "lifecycle"
    assert succeeded["session_id"] != failed["session_id"]
    # The original record is byte-identical: a rerun is a new run, not an edit.
    assert original.read_bytes() == original_bytes
    assert unchanged["status"] == "failed" and unchanged["error"] == failed["error"]


def test_rerun_refuses_a_succeeded_or_unfinished_job_and_says_why(start_serve, fake_model, plugin_dirs, tmp_path):
    """`succeeded` has nothing to rerun and a running job is still somebody's: both answer 400
    with the reason, and neither writes a record."""
    fake_model.hang = True
    server = start(start_serve, fake_model)
    jobs_dir = server.vault / ".ark" / "jobs"
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        running = submit(http, prompt="还在跑")
        wait_until(lambda: job(http, running["id"])["status"] == "running", "the job to start")
        before = sorted(path.name for path in jobs_dir.glob("*.json"))

        refused_running = http.post(f"/v1/plugins/lifecycle/jobs/{running['id']}/rerun")
        assert refused_running.status_code == 400, refused_running.text
        assert "still running" in refused_running.json()["error"]
        assert sorted(path.name for path in jobs_dir.glob("*.json")) == before

        fake_model.hang = False
        fake_model.release.set()
        wait_status(http, running["id"], "succeeded")
        after = sorted(path.name for path in jobs_dir.glob("*.json"))

        refused_done = http.post(f"/v1/plugins/lifecycle/jobs/{running['id']}/rerun")
        assert refused_done.status_code == 400, refused_done.text
        assert "already succeeded" in refused_done.json()["error"]
        assert sorted(path.name for path in jobs_dir.glob("*.json")) == after


def test_rerun_of_another_plugins_job_reads_as_not_found(start_serve, fake_model, plugin_dirs, tmp_path):
    """Ownership is the job client's: a foreign id is `unknown job`, never "not allowed"."""
    fake_model.script = [{"status": 503}]
    server = start(start_serve, fake_model)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        accepted = submit(http, prompt="别的插件看不到")
        wait_status(http, accepted["id"], "failed")
        foreign = http.post(f"/v1/plugins/peer/jobs/{accepted['id']}/rerun")

    assert foreign.status_code == 400
    assert foreign.json()["error"] == f"unknown job: {accepted['id']}"


def test_a_rerun_keeps_the_tool_exclusions_of_the_run_it_repeats(
    start_serve, fake_model, plugin_dirs, tmp_path
):
    """A rerun repeats the same job, so its model must be offered the same tools.

    The gardener excludes `delete` from every job it submits (spec line 87). If the rerun
    rebuilt the job from `input` alone, the retry would be a *wider* run than the original -
    an unattended model with `delete` in its table, which is exactly what the exclusion exists
    to prevent. So `exclude_tools` rides on the record and the rerun carries it over.
    """
    fake_model.script = [{"status": 503}, {"content": "重跑成功"}]
    server = start(start_serve, fake_model)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        accepted = submit(http, prompt="排除 delete 的作业", exclude_tools=["delete"])
        wait_status(http, accepted["id"], "failed")
        rerun = http.post(f"/v1/plugins/lifecycle/jobs/{accepted['id']}/rerun")
        assert rerun.status_code == 200, rerun.text
        wait_status(http, rerun.json()["id"], "succeeded")
        original = job(http, accepted["id"])
        repeated = job(http, rerun.json()["id"])

    # Both records say what the submitter withheld, and the second run's model saw no `delete`.
    assert original["exclude_tools"] == repeated["exclude_tools"] == ["delete"]
    for request in fake_model.requests:
        names = {tool["function"]["name"] for tool in request.get("tools") or []}
        assert "mcp__ark-core__delete" not in names, names
        assert "mcp__ark-core__write" in names  # the rest of the table is unchanged


def test_a_rerun_keeps_the_allow_list_of_the_run_it_repeats(
    start_serve, fake_model, plugin_dirs, tmp_path
):
    """The allow-list half of the same rule, and the one a plan job depends on.

    A plan's metadata-only guarantee *is* its allow-list (`PLAN_ALLOW_TOOLS`), so a rerun that
    rebuilt the job from `input` alone would be a second unattended run of the same job with every
    published tool attached - a strictly larger surface than the run it repeats, which is the one
    thing a rerun must never be. The record carries `allow_tools` for exactly this, and null is
    preserved as null so an ordinary job stays ordinary.
    """
    fake_model.script = [{"status": 503}, {"content": "重跑成功"}]
    server = start(start_serve, fake_model)
    limited = ["probe", "query_notes", "outline"]
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        accepted = submit(http, prompt="只允许三个工具", allow_tools=limited)
        wait_status(http, accepted["id"], "failed")
        rerun = http.post(f"/v1/plugins/lifecycle/jobs/{accepted['id']}/rerun")
        assert rerun.status_code == 200, rerun.text
        wait_status(http, rerun.json()["id"], "succeeded")
        original = job(http, accepted["id"])
        repeated = job(http, rerun.json()["id"])

    assert original["allow_tools"] == repeated["allow_tools"] == limited
    for request in fake_model.requests:
        names = {tool["function"]["name"] for tool in request.get("tools") or []}
        # Everything outside the list is gone, on both runs - including Core tools nobody
        # excluded by name, which is what makes it an allow-list rather than a deny-list.
        assert names <= {"ark_plan", "mcp__ark-core__probe", "mcp__ark-core__query_notes",
                         "mcp__ark-core__outline"}, names
        assert "mcp__ark-core__read" not in names
        assert "mcp__ark-core__write" not in names


# -------------------------------------------------------------------------------- budget


def test_a_budget_exhausted_job_fails_with_the_stated_reason(start_serve, fake_model, plugin_dirs, tmp_path):
    """The daily budget is already spent, so the job's first model call is refused: it ends
    `failed` with 预算用尽 on the record, with the tracker's own measurement kept beside it."""
    fake_model.content = "不该被问到"
    server = start(start_serve, fake_model, daily=1)
    (server.vault / ".ark" / "agent-daily-usage.json").write_text(
        json.dumps({"tokens": 500, "date": str(date.today())}), encoding="utf-8"
    )
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        accepted = submit(http, prompt="预算已用完")
        record = wait_status(http, accepted["id"], "failed")

    assert "预算用尽" in record["error"]
    assert "Daily token limit reached" in record["error"]
    assert record["result_text"] == "" and record["ended_at"]
    assert fake_model.requests == []
    # No model call ever happened, so the record's spend is truthfully zero.
    assert record["usage"] == {"input": 0, "output": 0}


def test_a_job_that_fails_on_budget_exhaustion_still_records_what_it_spent(
    start_serve, fake_model, plugin_dirs, tmp_path
):
    """Story 48's cost column has to be right on the runs a user most wants explained.

    A job can spend tokens and *then* run out of budget: the first model call answers with usage,
    the daily allowance is gone by the time the second step asks for another. That path ends the
    turn through `_run_steps`' budget branch, which returns without emitting the final
    `ark.snapshot` - and `_drive` used to take `usage` from that snapshot alone, so the record said
    `{input: 0, output: 0}` for a run that really spent 300/120. The totals live on the turn's
    `TurnState` however the turn ended, which is where the engine now reads them.

    The spend has to be real, so the assertion is not against a constant: it is against what the
    fake model itself reported in `usage`, which is the same number the tracker charged.
    """
    usage = {"prompt_tokens": 300, "completion_tokens": 120, "total_tokens": 420}
    fake_model.script = [
        # A step that spends the allowance and asks for a tool, so the loop comes back around
        # and meets the budget check with a non-zero total already accumulated.
        {**tool_call("mcp__ark-core__read", "r1", path="note.md"), "usage": usage},
        {"content": "不该走到这一步"},
    ]
    # The allowance is exactly what the first call spends: after it, `check_budget` refuses.
    server = start(start_serve, fake_model, daily=420)
    (server.vault / "note.md").write_text("# note\n笔记正文\n", encoding="utf-8")
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        accepted = submit(http, prompt="花完预算再失败")
        record = wait_status(http, accepted["id"], "failed")

    assert "预算用尽" in record["error"]
    # The whole point: a failed run reports the tokens it actually burned, not zeros.
    assert record["usage"] == {"input": 300, "output": 120}, record["usage"]
    # And the number is the model's own, not a second counter invented by the engine.
    assert fake_model.requests, "the job never called the model"


def test_a_foreground_turn_still_says_the_trackers_own_wording(start_serve, fake_model, plugin_dirs, tmp_path):
    """The 预算用尽 wording belongs to the job record: a foreground turn over the same vault
    keeps the `ark.error` message it has always had."""
    from test_operation_isolation_serve import turn

    fake_model.content = "前台回答"
    server = start(start_serve, fake_model, daily=1)
    (server.vault / ".ark" / "agent-daily-usage.json").write_text(
        json.dumps({"tokens": 500, "date": str(date.today())}), encoding="utf-8"
    )
    errors = [data for name, data in turn(server, "budget") if name == "ark.error"]

    assert errors and errors[0]["code"] == "budget"
    assert "预算用尽" not in errors[0]["message"]
    assert "Daily token limit reached" in errors[0]["message"]


# ----------------------------------------------------------------------- write conflicts


def test_a_later_jobs_write_of_the_same_note_is_a_tool_error_not_a_job_failure(
    start_serve, fake_model, plugin_dirs, tmp_path
):
    """Two jobs write one note while both are running. The later write is refused by the
    operation-ownership check, that refusal reaches *its* model as an ordinary tool error, the
    earlier job's content survives, and both records tell the truth: both succeeded.

    Scripted as one callable rather than four entries, because two concurrent jobs interleave
    their model calls: the reply must depend on which job asked, not on arrival order.
    """
    seen = {"先写": 0, "后写": 0}

    def answer(body):
        prompt = body["messages"][-1]["content"]
        who = "先写" if "先写" in prompt else "后写"
        seen[who] += 1
        if seen[who] == 1:
            return tool_call(
                "mcp__ark-core__write", f"{who}-w",
                path="争写.md", content=f"# 争写\n{who}的内容\n", mode="create",
            )
        return {"content": f"{who}结束了"}

    fake_model.script = [answer] * 8
    server = start(start_serve, fake_model)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        first = submit(http, prompt="先写")
        wait_until(lambda: (server.vault / "争写.md").is_file(), "the first job's write")
        # The first job is still running (it has not answered its second step), so its operation
        # still owns the path when the second job tries to write it.
        assert job(http, first["id"])["status"] == "running"
        second = submit(http, prompt="后写")
        first_record = wait_status(http, first["id"], "succeeded")
        second_record = wait_status(http, second["id"], "succeeded")

    content = (server.vault / "争写.md").read_text(encoding="utf-8")
    assert "先写的内容" in content
    assert "后写的内容" not in content

    writes = [entry for entry in recorded_tools(server) if entry["tool_name"] == "mcp__ark-core__write"]
    assert [entry["success"] for entry in writes] == [True, False]
    # The refusal was a tool result the model could react to, not a fatal turn: both jobs ended
    # `succeeded`, and the second one said what it made of the refusal.
    assert first_record["error"] is None
    assert second_record["error"] is None
    assert second_record["result_text"] == "后写结束了"


# -------------------------------------------------------------------- finish callbacks


def test_the_finish_callback_runs_once_and_its_result_lands_on_the_record(
    start_serve, fake_model, plugin_dirs, tmp_path
):
    """`ctx.jobs.on_finish` runs once per terminal job, and the object it returns is the
    record's `result` - readable through `GET /v1/jobs/<id>`."""
    fake_model.script = [{"content": "整理完成"}]
    server = start(start_serve, fake_model)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        accepted = submit(http, prompt="交一次作业")
        wait_status(http, accepted["id"], "succeeded")
        wait_until(lambda: callbacks(tmp_path), "the finish callback")
        wait_until(lambda: job(http, accepted["id"])["result"] is not None, "the result slot")
        record = job(http, accepted["id"])

    assert record["result"] == {"observed": "succeeded", "plugin_saw": record["commit"]}
    assert [(row["id"], row["status"]) for row in callbacks(tmp_path)] == [(accepted["id"], "succeeded")]


def test_an_interrupted_jobs_callback_is_delivered_once_after_a_restart(
    start_serve, fake_model, plugin_dirs, tmp_path
):
    """The hard half: this job ended in a process that could not call back. The next start's
    plugin registers its handler again, the engine replays the one delivery it owed, and a
    second restart adds none - because the claim is a file on disk."""
    fake_model.hang = True
    server = start(start_serve, fake_model)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        accepted = submit(http, prompt="会被重启打断")
        wait_until(lambda: job(http, accepted["id"])["status"] == "running", "the job to start")
        assert callbacks(tmp_path) == [], "no callback before a terminal state exists"

        server.restart()
        fake_model.hang = False
        fake_model.release.set()
        wait_until(lambda: callbacks(tmp_path), "the replayed finish callback")
        replayed = callbacks(tmp_path)

        assert job(http, accepted["id"])["status"] == "interrupted"
        # The replay also fills the structured slot, so `GET /v1/jobs/<id>` carries it across
        # the process boundary that produced it.
        wait_until(lambda: job(http, accepted["id"])["result"] is not None, "the replayed result")
        record = job(http, accepted["id"])

        # A second restart must not fire it again.
        server.restart()
        time.sleep(0.5)

    assert record["result"] == {"observed": "interrupted", "plugin_saw": None}
    assert [(row["id"], row["status"]) for row in replayed] == [(accepted["id"], "interrupted")]
    assert callbacks(tmp_path) == replayed


def test_a_succeeded_jobs_callback_does_not_fire_again_after_a_restart(
    start_serve, fake_model, plugin_dirs, tmp_path
):
    """The in-process delivery already claimed the job, so the restart replay skips it."""
    fake_model.script = [{"content": "完成"}]
    server = start(start_serve, fake_model)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        accepted = submit(http, prompt="正常完成")
        wait_status(http, accepted["id"], "succeeded")
        wait_until(lambda: callbacks(tmp_path), "the in-process finish callback")
        delivered = callbacks(tmp_path)

        server.restart()
        time.sleep(0.5)

    assert [(row["id"], row["status"]) for row in delivered] == [(accepted["id"], "succeeded")]
    assert callbacks(tmp_path) == delivered
