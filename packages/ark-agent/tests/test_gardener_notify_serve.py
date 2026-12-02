"""The gardener's notification channel through the real `ark serve`: one notice per terminal state.

Ticket 07 (`07-notifications-and-rerun`) is the same seam tickets 02-04 opened: the plugin runs a
job, the job ends in a terminal state, and the plugin tells the user through `ctx.notify`. Every
observation here is public - the served notification records, the plugin's own routes, the job
records under `.ark/jobs/`, and the channel note the host writes as plain Markdown. Nothing
imports the gardener backend.

The delivery round is a `* * * * *` cron, so the scenarios drive time through the production
`Scheduler(clock=..., sleep=...)` seam (the injected virtual clock) instead of waiting a real
minute - the `test_reminders_serve.py` idiom.

Every wait is on the business artifact (the job record's status, the served notification, the
note's text), never on a model counter: a cold interpreter spends seconds in LiteLLM setup before
its first request, so sampling counters races the run.
"""

import json
import time
from datetime import date

import httpx
from test_confirmation import ENV
from test_gardener_serve import (
    REPORT,
    SOURCE_A,
    SOURCE_B,
    VAULT_FILES,
    gardener_toml,
    plugin_job,
    reply,
    report_block,
    submit,
)
from test_job_lifecycle_serve import wait_until
from virtual_clock import VirtualClock, settle

#: The channel note the host keeps this plugin's pending/confirmed state in: plain Markdown in
#: the plugin's own data directory, so the user can read and undo it.
CHANNEL_NOTE = "Ark 工作区/gardener/notifications.md"

#: The location a notice opens: the gardener page, addressed at that job's report. A `path` is
#: otherwise opened as a vault note, so the shell routes this scheme to the view's `reveal`.
PAGE = "ark://plugin/gardener/workbench"


def start(start_serve, fake_model, *, daily: int = 1000000, clock=None):
    return start_serve(
        toml=gardener_toml(fake_model.api_base, daily=daily),
        env=ENV,
        files=VAULT_FILES,
        seed_commit=True,
        clock=clock,
    )


def notices(http) -> list[dict]:
    """The pending notices the receiving protocol serves right now."""
    response = http.get("/v1/plugins/gardener/notifications")
    assert response.status_code == 200, response.text
    return response.json()["notifications"]


def wait_for_notices(http, wanted, timeout: float = 60.0) -> list[dict]:
    """The receiver side polls the public API until every wanted identity is served."""
    deadline = time.monotonic() + timeout
    served = []
    while time.monotonic() < deadline:
        served = notices(http)
        if set(wanted) <= {record["id"] for record in served}:
            return served
        time.sleep(0.02)
    raise AssertionError(f"never served {wanted}, last: {served}")


def wait_plugin_status(http, job_id: str, wanted: str, timeout: float = 90.0) -> dict:
    """Poll this plugin's own job route to a terminal status; a monotonic deadline, no sleep."""
    deadline = time.monotonic() + timeout
    while True:
        record = plugin_job(http, job_id)
        if record["status"] == wanted:
            return record
        assert time.monotonic() < deadline, f"job {job_id} stayed {record['status']}"
        time.sleep(0.02)


def scan(clock: VirtualClock) -> None:
    """One delivery round: wake the `* * * * *` registration by crossing a minute boundary."""
    clock.wait_for_sleepers()
    clock.advance(seconds=65)


def confirm(http, notice_id: str) -> dict:
    response = http.post("/v1/plugins/gardener/notifications", json={"id": notice_id})
    assert response.status_code == 200, response.text
    return response.json()


# ------------------------------------------------------------------ one notice per terminal state


def test_a_succeeded_notice_counts_the_report_even_before_the_callback_stored_it(
    start_serve, fake_model
):
    """A delivery round can land between the terminal record and the finish callback.

    That is a real ordering, not a hypothetical: the startup round runs while the engine is
    still replaying the callbacks a dead process owed. The notice's body must read the report
    the way the page does - the stored `result` when there is one, else the fence in
    `result_text` - so the counts are never missing for a reason nobody can see.
    """
    fake_model.script = [reply("已整理。\n\n" + report_block(REPORT))]
    clock = VirtualClock()
    server = start(start_serve, fake_model, clock=clock)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        accepted = submit(http, entry="paths", paths=[SOURCE_A])
        record = wait_plugin_status(http, accepted["id"], "succeeded")
        # The callback's own write may not have landed yet; the fence in `result_text` has.
        assert "gardener-report" in record["result_text"]
        scan(clock)
        notice = next(item for item in wait_for_notices(http, [f"{accepted['id']}:succeeded"])
                      if item["id"] == f"{accepted['id']}:succeeded")

    assert "新建 1 篇" in notice["body"]


def test_a_succeeded_job_notifies_once_with_exactly_id_body_and_path(start_serve, fake_model):
    """The finished run shows up as exactly `{id, body, path}`: the id is the job plus its
    terminal state, the body says which run ended and how, the path is the gardener page at
    that job's report - and the confirmation retires the identity for good."""
    fake_model.script = [reply("已整理。\n\n" + report_block(REPORT))]
    clock = VirtualClock()
    server = start(start_serve, fake_model, clock=clock)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        accepted = submit(http, entry="paths", paths=[SOURCE_A])
        wait_plugin_status(http, accepted["id"], "succeeded")
        notice_id = f"{accepted['id']}:succeeded"
        scan(clock)
        served = wait_for_notices(http, [notice_id])
        record = next(item for item in served if item["id"] == notice_id)

        assert set(record) == {"id", "body", "path"}
        assert "整理完成" in record["body"] and "手动多选 1 篇" in record["body"]
        assert record["path"] == f"{PAGE}?job={accepted['id']}"

        # A second poll re-serves the same pending identity, never a second notice.
        assert [item["id"] for item in notices(http)] == [notice_id]

        assert confirm(http, notice_id) == {"id": notice_id, "state": "confirmed"}
        assert notices(http) == []
        channel = (server.vault / CHANNEL_NOTE).read_text(encoding="utf-8")
        assert "state: confirmed" in channel

        # A later scan asserts the same job again and still serves nothing: the identity is
        # retired, so exactly-once is the channel's own doing and needs no second dedup here.
        scan(clock)
        settle(0.2)  # a quiet round writes nothing; give a rogue write its chance to show
        assert notices(http) == []
        assert "state: confirmed" in (server.vault / CHANNEL_NOTE).read_text(encoding="utf-8")


def test_a_failed_job_notifies_with_its_reason(start_serve, fake_model):
    """A failure is news too, and the body carries the reason the record states - the same text
    the page shows, not a summary of it."""
    fake_model.script = [{"status": 503}]
    clock = VirtualClock()
    server = start(start_serve, fake_model, clock=clock)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        accepted = submit(http, entry="paths", paths=[SOURCE_A])
        failed = wait_plugin_status(http, accepted["id"], "failed")
        scan(clock)
        served = wait_for_notices(http, [f"{accepted['id']}:failed"])
        record = next(item for item in served if item["id"] == f"{accepted['id']}:failed")

    assert failed["error"]
    assert "整理失败" in record["body"]
    assert failed["error"] in record["body"]


def test_a_budget_exhausted_failure_notifies_and_reads_as_budget(start_serve, fake_model):
    """The daily budget is already spent, so the job fails with 预算用尽: the page's row and the
    notice both say it, and no model call was ever made."""
    fake_model.content = "不该被问到"
    clock = VirtualClock()
    server = start(start_serve, fake_model, daily=1, clock=clock)
    (server.vault / ".ark" / "agent-daily-usage.json").write_text(
        json.dumps({"tokens": 500, "date": str(date.today())}), encoding="utf-8"
    )
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        accepted = submit(http, entry="paths", paths=[SOURCE_A])
        failed = wait_plugin_status(http, accepted["id"], "failed")
        scan(clock)
        record = next(item for item in wait_for_notices(http, [f"{accepted['id']}:failed"])
                      if item["id"] == f"{accepted['id']}:failed")

    assert "预算用尽" in failed["error"]
    assert "预算用尽" in record["body"]
    assert fake_model.requests == []


def test_each_row_carries_the_usage_of_its_own_job(start_serve, fake_model):
    """The page's row shows what the run spent: the record's `usage`, read back through the
    plugin's own route (the shape the view renders)."""
    fake_model.script = [
        {"content": "花了钱", "usage": {"prompt_tokens": 300, "completion_tokens": 120,
                                       "total_tokens": 420}}
    ]
    server = start(start_serve, fake_model)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        accepted = submit(http, entry="paths", paths=[SOURCE_A])
        succeeded = wait_plugin_status(http, accepted["id"], "succeeded")
        listed = http.get("/v1/plugins/gardener/jobs").json()["jobs"]

    row = next(item for item in listed if item["id"] == accepted["id"])
    assert row["usage"] == {"input": 300, "output": 120}
    assert succeeded["usage"] == row["usage"]


# ------------------------------------------------------------------------------------ restart


def test_an_interrupted_job_notifies_after_a_restart(start_serve, fake_model):
    """A run killed by a restart ended in a process that could never tell the user. The next
    process's startup round arms the channel and reports it at once - and a second start
    announces it no more, because the confirmation (or the record's own dedup) says so."""
    fake_model.hang = True
    clock = VirtualClock()
    server = start(start_serve, fake_model, clock=clock)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        accepted = submit(http, entry="paths", paths=[SOURCE_A])
        wait_until(lambda: plugin_job(http, accepted["id"])["status"] == "running",
                   "the job to start")
        server.restart()
        fake_model.hang = False
        fake_model.release.set()

        notice_id = f"{accepted['id']}:interrupted"
        served = wait_for_notices(http, [notice_id])
        record = next(item for item in served if item["id"] == notice_id)
        wait_plugin_status(http, accepted["id"], "interrupted")

        # The confirmation retires it; the next start's round must not announce it again.
        confirm(http, notice_id)
        server.restart()
        assert notices(http) == []

    assert "整理中断" in record["body"] and "重启" in record["body"]


# -------------------------------------------------------------------------------------- rerun


def test_rerun_submits_a_new_job_with_the_same_input_and_leaves_the_original_alone(
    start_serve, fake_model
):
    """A failed job reruns as a new id with the same input: the list gains a fresh row, the
    failed one keeps its own status, reason and sources, and the new row carries its usage."""
    fake_model.script = [
        {"status": 503},
        reply("已整理。\n\n" + report_block(REPORT)),
    ]
    server = start(start_serve, fake_model)
    jobs_dir = server.vault / ".ark" / "jobs"
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        accepted = submit(http, entry="paths", paths=[SOURCE_A, SOURCE_B])
        failed = wait_plugin_status(http, accepted["id"], "failed")
        before = sorted(path.name for path in jobs_dir.glob("*.json"))

        rerun = http.post(f"/v1/plugins/gardener/jobs/{accepted['id']}/rerun")
        assert rerun.status_code == 200, rerun.text
        new_id = rerun.json()["id"]
        assert new_id != accepted["id"]
        assert sorted(path.name for path in jobs_dir.glob("*.json")) == sorted(
            [*before, f"{new_id}.json"])
        succeeded = wait_plugin_status(http, new_id, "succeeded")
        listed = http.get("/v1/plugins/gardener/jobs").json()["jobs"]

    rows = {row["id"]: row for row in listed}
    # The list gained the new run beside the old one (same-second `created_at` makes the order
    # between them the id's, which is not this ticket's business).
    assert set(rows) == {accepted["id"], new_id}
    assert succeeded["sources"] == failed["sources"]
    assert rows[accepted["id"]]["status"] == "failed"
    assert rows[accepted["id"]]["error"] == failed["error"]
    assert rows[new_id]["sources"] == failed["sources"]
    assert rows[new_id]["usage"]["input"] > 0


def test_rerun_refuses_a_succeeded_or_running_job_with_the_stated_reason(start_serve, fake_model):
    """Only a run whose work never landed can be repeated: `succeeded` is already a committed
    snapshot and a running job is still somebody's, and each refusal says which case it is."""
    fake_model.hang = True
    server = start(start_serve, fake_model)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        accepted = submit(http, entry="paths", paths=[SOURCE_A])
        wait_until(lambda: plugin_job(http, accepted["id"])["status"] == "running",
                   "the job to start")
        running = http.post(f"/v1/plugins/gardener/jobs/{accepted['id']}/rerun")
        assert running.status_code == 400, running.text
        assert "still running" in running.json()["error"]

        fake_model.hang = False
        fake_model.release.set()
        wait_plugin_status(http, accepted["id"], "succeeded")
        done = http.post(f"/v1/plugins/gardener/jobs/{accepted['id']}/rerun")
        assert done.status_code == 400, done.text
        assert "already succeeded" in done.json()["error"]

        unknown = http.post("/v1/plugins/gardener/jobs/does-not-exist/rerun")
        assert unknown.status_code == 400, unknown.text
        assert "unknown job" in unknown.json()["error"]
