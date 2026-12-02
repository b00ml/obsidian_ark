"""Background jobs through the real `ark serve`: submit, run off-request, read back.

Ticket 02 (`02-background-job-engine`) is one seam: a plugin calls `ctx.jobs.submit`, the
service runs the job in its own task and its own session, and the whole run lands as one
undoable snapshot. Every observation here is public - the HTTP payload, the record on disk
under `.ark/jobs/`, the Git history, and the `tools` array the fake model actually received.
Nothing imports the engine.

The test-only plugins live in `~/.ark/plugins/` (the `test_plugins_serve.py` pattern) so a
scratch plugin is never shipped to a real vault. `runner` submits; `peer` is the second plugin
that must not see `runner`'s jobs.
"""

import json
import subprocess
import time

import httpx
import pytest
from test_confirmation import ENV, tool_calls
from test_operation_isolation_serve import mcp

#: Every field a job record carries - exactly these, no extras (ticket 02's checklist line 11).
#: `allow_tools` is ticket 06's: the plan job's "only these tools, ever" constraint has to survive
#: a rerun, and `rerun` rebuilds the job from the record alone.
RECORD_FIELDS = {
    "id",
    "plugin",
    "kind",
    "input",
    "exclude_tools",
    "allow_tools",
    "status",
    "created_at",
    "started_at",
    "ended_at",
    "result_text",
    "result",
    "error",
    "commit",
    "usage",
    "session_id",
}

RUNNER = '''
def setup(ctx):
    ctx.tools("probe", lambda: "probe read ok", description="runner read probe",
              side_effect="read")
    ctx.tools("outside", lambda: "probe external write",
              description="runner external-write probe", side_effect="external_write")

    async def submit(request):
        data = await request.json()
        job_id = ctx.jobs.submit(data["kind"], data["input"])
        # Read the record back before returning: no await separates the two calls, so the job's
        # own task cannot have run yet and this is the state `submit` left on disk.
        return {"id": job_id, "status_at_submit": ctx.jobs.get(job_id)["status"],
                "jobs": len(ctx.jobs.list())}

    ctx.http("/submit", submit, method="POST")
    ctx.http("/jobs", lambda request: {"jobs": ctx.jobs.list()})
'''

#: `exclude_tools` needs its own route: the submit body above deliberately carries no kwargs,
#: so one test cannot accidentally shrink another's tool table.
RUNNER_EXCLUDING = '''
def setup(ctx):
    async def submit(request):
        data = await request.json()
        job_id = ctx.jobs.submit(data["kind"], data["input"],
                                 exclude_tools=tuple(data.get("exclude_tools") or ()))
        return {"id": job_id}

    ctx.http("/submit", submit, method="POST")
'''

PEER = '''
def setup(ctx):
    async def peek(request):
        # Deliberately not caught: the host's dispatch turns a ValueError into a 400, which is
        # the same answer a plugin gets for any refused request.
        record = ctx.jobs.get(request.query_params["id"])
        return {"id": record["id"], "plugin": record["plugin"]}

    ctx.http("/peek", peek)
    ctx.http("/jobs", lambda request: {"jobs": ctx.jobs.list()})
'''


@pytest.fixture
def plugin_dirs(tmp_path, monkeypatch):
    """`runner` and `peer` under a throwaway `~/.ark/plugins`, never the real home."""
    home = tmp_path / "home"
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    plugins = home / ".ark" / "plugins"
    for name, code in {"runner": RUNNER, "peer": PEER, "runner2": RUNNER_EXCLUDING}.items():
        directory = plugins / name
        directory.mkdir(parents=True)
        (directory / "backend.py").write_text(code, encoding="utf-8")
        (directory / "ark-plugin.toml").write_text(
            f'name = "{name}"\nversion = "0.1.0"\nrequires_ark = "0.1"\n'
            'backend = "backend.py:setup"\n',
            encoding="utf-8",
        )
    return plugins


def job_toml(
    api_base: str, *, deep: bool = False, daily: int = 1000000, session: int = 100000
) -> str:
    """The vault config every test here shares: one fake model, the scratch plugins enabled.

    `tool_disclosure_threshold` is raised so every published group mounts on a bare surface:
    the tool-table test needs to see the *whole* published set in order to prove the job's own
    filter is the only thing missing from it, rather than blaming the difference on
    progressive disclosure. `session` is a job's own budget scope, so a 60-step scenario needs
    room the foreground default would not.
    """
    model = f'[model]\nchat = "openai/fake-chat"\nchat_api_base = "{api_base}"\n'
    if deep:
        model += f'deep = "openai/fake-deep"\ndeep_api_base = "{api_base}"\n'
    return (
        model
        + f"\n[budget.agent]\nsession_tokens = {session}\ndaily_tokens = {daily}\n"
        + "\n[agent]\ntool_disclosure_threshold = 1000\n"
        + '\n[plugins]\nenabled = ["runner", "runner2", "peer"]\n'
    )


def start_jobs(
    start_serve, fake_model, *, deep: bool = False, daily: int = 1000000, session: int = 100000
):
    return start_serve(
        toml=job_toml(fake_model.api_base, deep=deep, daily=daily, session=session),
        env=ENV,
        seed_commit=True,
    )


def submit(http, *, kind: str = "probe-run", prompt: str = "跑一个作业", plugin: str = "runner", **extra) -> dict:
    response = http.post(
        f"/v1/plugins/{plugin}/submit",
        json={"kind": kind, "input": {"prompt": prompt}, **extra},
    )
    assert response.status_code == 200, response.text
    return response.json()


def job(http, job_id: str) -> dict:
    response = http.get(f"/v1/jobs/{job_id}")
    assert response.status_code == 200, response.text
    return response.json()


def wait_job(http, job_id: str, status: str, timeout: float = 60.0) -> dict:
    """Poll one job record until it reaches `status`; a monotonic deadline, never a fixed sleep."""
    deadline = time.monotonic() + timeout
    while True:
        record = job(http, job_id)
        if record["status"] == status:
            return record
        assert record["status"] not in ("failed", "succeeded"), (
            f"job {job_id} settled as {record['status']}, not {status}; error={record['error']!r}"
        )
        assert time.monotonic() < deadline, f"job {job_id} stayed {record['status']}"
        time.sleep(0.02)


def commits(server) -> list[str]:
    out = subprocess.check_output(
        ["git", "log", "--format=%s"], cwd=server.vault, text=True, encoding="utf-8"
    )
    return out.splitlines()


def tracked(server) -> list[str]:
    out = subprocess.check_output(
        ["git", "ls-files"], cwd=server.vault, text=True, encoding="utf-8"
    )
    return out.splitlines()


def tool_json(result):
    """One tool result's JSON body, from whichever half of the result the server filled in.

    A no-hit `search` carries no text body at all, so reading only `content[0].text` is how a
    caller silently sees an empty list where the answer was "nothing".
    """
    structured = getattr(result, "structured_content", None)
    if structured:
        return structured["result"] if "result" in structured else structured
    text = result.content[0].text if result.content else ""
    return json.loads(text) if text.strip() else None


def offered(request: dict) -> set[str]:
    return {entry["function"]["name"] for entry in (request.get("tools") or [])}


def streamed(request: dict) -> str:
    """The text one model request was sent, from its `messages` (for the wrap-up check)."""
    return "\n".join(str(message.get("content") or "") for message in request["messages"])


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


# ------------------------------------------------------------------ submit returns at once


def test_submit_returns_the_id_before_the_run_finishes(start_serve, fake_model, plugin_dirs):
    """The submitter gets an id while the job is still `queued`, and the model call happens
    afterwards - on the service's own task, with no HTTP request keeping it alive."""
    fake_model.hang = True
    server = start_jobs(start_serve, fake_model)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        accepted = submit(http)
        assert accepted["status_at_submit"] == "queued"
        assert accepted["jobs"] == 1

        # The job's own model call is in flight, so the record has moved on to `running`.
        deadline = time.monotonic() + 60
        while not fake_model.requests:
            assert time.monotonic() < deadline, "the job never called the model"
            time.sleep(0.02)
        assert job(http, accepted["id"])["status"] == "running"

        fake_model.hang = False
        fake_model.content = "作业完成"
        fake_model.release.set()
        finished = wait_job(http, accepted["id"], "succeeded")

    assert finished["result_text"] == "作业完成"
    assert finished["started_at"] and finished["ended_at"]


def test_the_record_lives_under_ark_jobs_and_carries_exactly_the_agreed_fields(
    start_serve, fake_model, plugin_dirs
):
    """The record is `<vault>/.ark/jobs/<id>.json`, atomic, with exactly the fifteen fields -
    and `.ark/` never enters Git."""
    fake_model.content = "整理好了"
    server = start_jobs(start_serve, fake_model)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        accepted = submit(http, kind="synthesize", prompt="整理这些来源")
        record = wait_job(http, accepted["id"], "succeeded")
        listed = http.get("/v1/jobs")
        assert listed.status_code == 200
        rows = listed.json()["data"]
        on_disk = json.loads(
            (server.vault / ".ark" / "jobs" / f"{accepted['id']}.json").read_text(encoding="utf-8")
        )

    assert set(record) == RECORD_FIELDS
    assert set(on_disk) == RECORD_FIELDS
    assert on_disk["id"] == accepted["id"] == record["id"]
    assert on_disk["plugin"] == "runner"
    assert on_disk["kind"] == "synthesize"
    assert on_disk["input"] == {"prompt": "整理这些来源"}
    assert on_disk["exclude_tools"] == []
    # null, not []: this job set no allow-list, and "no allow-list" is a different fact from
    # "a list that allows nothing".
    assert on_disk["allow_tools"] is None
    assert on_disk["status"] == "succeeded"
    assert on_disk["result"] is None  # the structured slot: filled by the finish callback only
    assert on_disk["session_id"].startswith("job-")
    assert [row["id"] for row in rows] == [accepted["id"]]
    # Nothing under `.ark/` is tracked, and no commit ever names it.
    assert not [path for path in tracked(server) if path.startswith(".ark/")]
    assert not [subject for subject in commits(server) if ".ark" in subject]


def test_a_record_written_before_exclude_tools_existed_still_reads(
    start_serve, fake_model, plugin_dirs
):
    """Upgrade path: ticket 03 added `exclude_tools` to the record, so a record a ticket-02
    process left behind has no such key. `/v1/jobs` must still answer for it (an empty list),
    and the restart sweep - which rewrites every `queued`/`running` record it reads - must not
    write `null` back into the contract's `list[str]` field.
    """
    server = start_jobs(start_serve, fake_model)
    legacy = {
        "id": "legacy-run",
        "plugin": "runner",
        "kind": "probe",
        "input": {"prompt": "旧进程留下的作业"},
        "status": "running",  # the sweep will rewrite exactly this record
        "created_at": "2026-11-30T10:00:00+08:00",
        "started_at": "2026-11-30T10:00:01+08:00",
        "ended_at": None,
        "result_text": "",
        "result": None,
        "error": None,
        "commit": None,
        "usage": {"input": 0, "output": 0},
        "session_id": "job-legacy-run",
    }
    (server.vault / ".ark" / "jobs").mkdir(parents=True, exist_ok=True)
    (server.vault / ".ark" / "jobs" / "legacy-run.json").write_text(
        json.dumps(legacy, ensure_ascii=False), encoding="utf-8"
    )
    server.restart()

    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        single = http.get("/v1/jobs/legacy-run")
        listed = http.get("/v1/jobs")

    assert single.status_code == 200, single.text
    assert single.json()["exclude_tools"] == []
    assert single.json()["status"] == "interrupted"  # the sweep still saw it
    assert listed.status_code == 200, listed.text
    assert {"id": "legacy-run", "exclude_tools": []}.items() <= next(
        row for row in listed.json()["data"] if row["id"] == "legacy-run"
    ).items()


def test_job_records_are_invisible_to_search_and_query_notes(start_serve, fake_model, plugin_dirs):
    """`.ark/` is not vault content: a token that exists only inside the job record is not
    searchable, and the note index lists no path under it."""
    fake_model.content = "完成"
    server = start_jobs(start_serve, fake_model)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        accepted = submit(http, kind="zebrakiwifruit", prompt="kwonlytoken")
        wait_job(http, accepted["id"], "succeeded")

    hits = tool_json(mcp(server, "search", {"query": "zebrakiwifruit"}))
    listed = tool_json(mcp(server, "query_notes", {}))
    assert hits == []
    assert [row["path"] for row in listed if row["path"].startswith(".ark")] == []


def test_failed_job_records_why(start_serve, fake_model, plugin_dirs):
    """A model error ends the job as `failed` with the reason on the record, not a silent
    `succeeded` for a turn that never answered."""
    fake_model.script = [{"status": 503}]
    server = start_jobs(start_serve, fake_model)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        accepted = submit(http, prompt="会失败的作业")
        record = wait_job(http, accepted["id"], "failed")

    assert record["error"] and "model" in record["error"].lower()
    assert record["result_text"] == ""
    assert record["ended_at"]


def test_a_refused_submit_is_a_400_and_writes_nothing(start_serve, fake_model, plugin_dirs):
    """`input.prompt` is what the job's model reads, so its absence is refused before any
    record exists - and a blank kind is refused the same way."""
    server = start_jobs(start_serve, fake_model)
    jobs_dir = server.vault / ".ark" / "jobs"
    before = sorted(jobs_dir.glob("*.json")) if jobs_dir.is_dir() else []
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        missing_prompt = http.post(
            "/v1/plugins/runner/submit", json={"kind": "probe-run", "input": {}}
        )
        blank_kind = http.post(
            "/v1/plugins/runner/submit", json={"kind": "", "input": {"prompt": "跑"}}
        )
        assert missing_prompt.status_code == 400, missing_prompt.text
        assert blank_kind.status_code == 400, blank_kind.text
        refused = [missing_prompt.json()["error"], blank_kind.json()["error"]]
    after = sorted(jobs_dir.glob("*.json")) if jobs_dir.is_dir() else []
    assert after == before
    assert "input.prompt" in refused[0] and "kind" in refused[1]


# --------------------------------------------------------------------------- HTTP surface


def test_jobs_routes_hang_off_the_existing_bearer_and_host_origin_rules(
    start_serve, fake_model, plugin_dirs
):
    """`GET /v1/jobs` and `GET /v1/jobs/<id>` inherit the three middlewares unchanged: no
    token is 401, a foreign Host is 421, a foreign Origin is 403, Obsidian's origin passes."""
    fake_model.content = "完成"
    server = start_jobs(start_serve, fake_model)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        accepted = submit(http)
        wait_job(http, accepted["id"], "succeeded")

    matrix = {}
    for path in ("/v1/jobs", f"/v1/jobs/{accepted['id']}"):
        matrix[path] = [
            httpx.get(server.base + path).status_code,
            httpx.get(server.base + path, headers=server.headers | {"Host": "evil.example"}).status_code,
            httpx.get(server.base + path, headers=server.headers | {"Origin": "https://evil.example"}).status_code,
            httpx.get(server.base + path, headers=server.headers | {"Origin": "app://obsidian.md"}).status_code,
        ]
    assert matrix == {"/v1/jobs": [401, 421, 403, 200], f"/v1/jobs/{accepted['id']}": [401, 421, 403, 200]}
    assert httpx.get(server.base + "/v1/jobs/does-not-exist", headers=server.headers).status_code == 404
    # An id that could not be a record file is a 404 too, not a path escape.
    assert httpx.get(server.base + "/v1/jobs/..%2F..%2Fark.toml", headers=server.headers).status_code == 404


def test_the_jobs_list_limit_is_bounded_and_never_a_negative_slice(start_serve, fake_model, plugin_dirs):
    """`limit` caps the list, so it has to be a count - and the route used to accept any int.

    `read_records(...)[:limit]` with a negative `limit` is not "no limit", it is "everything but
    the last N": `?limit=-1` silently dropped the newest row and `?limit=-99` dropped every row,
    answering 200 with an empty list rather than refusing a parameter that cannot mean a count.
    A caller that got that back would read it as "this vault has no jobs".

    So the parameter is declared with bounds (`ge=1, le=500`): outside them is a request the
    server cannot honour, and FastAPI answers 422 - a diagnostic, not a quietly wrong list. The
    upper bound also keeps one poll from asking for an unbounded answer.
    """
    fake_model.content = "完成"
    server = start_jobs(start_serve, fake_model)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        first = submit(http)
        wait_job(http, first["id"], "succeeded")
        second = submit(http)
        wait_job(http, second["id"], "succeeded")

        full = http.get("/v1/jobs")
        one = http.get("/v1/jobs", params={"limit": 1})
        refused = {
            value: http.get("/v1/jobs", params={"limit": value}).status_code
            for value in ("-1", "0", "501", "abc")
        }
        # The default is unchanged, and a legal bound really does slice.
        at_most = http.get("/v1/jobs", params={"limit": 500})

    ids = [row["id"] for row in full.json()["data"]]
    # Both jobs are listed, and `limit=1` really is a one-row slice of that same list. The
    # *order* is deliberately not asserted here: `read_records` sorts by `(created_at, id)` and
    # `created_at` has second resolution, so two jobs submitted back to back tie and the order
    # between them is the id, not submission - a property this test would then be pinning by
    # accident. Ordering has its own test (`test_queued_jobs_start_in_submission_order` covers
    # the queue; the list's newest-first shape is covered by any two-job assertion that reads a
    # settled vault).
    assert sorted(ids) == sorted([first["id"], second["id"]])
    sliced = [row["id"] for row in one.json()["data"]]
    assert len(sliced) == 1 and sliced[0] in ids
    assert refused == {"-1": 422, "0": 422, "501": 422, "abc": 422}
    # A legal upper bound is not a filter: it answers the whole list.
    assert at_most.json()["data"] == full.json()["data"]


def test_the_external_mcp_tool_surface_gains_no_job_tool(start_serve, fake_model, plugin_dirs):
    """`/v1/jobs` is HTTP only: the tools `/mcp` publishes are the registry's own, and the job
    engine contributes no tool to them."""
    server = start_jobs(start_serve, fake_model)
    published = {tool.name for tool in mcp_tools(server)}
    # The engine publishes nothing: every published name is a Core tool or one the test plugin
    # declared by hand. No `job_submit` / `job_list` / `job_get` exists anywhere.
    assert not [name for name in published if "job" in name.casefold()]
    assert {"read", "write", "search", "query_notes", "undo"} <= published
    assert {"runner_probe", "runner_outside"} <= published


def mcp_tools(server) -> list:
    import asyncio

    import httpx2
    from mcp import Client
    from mcp.client.streamable_http import streamable_http_client

    async def run():
        async with httpx2.AsyncClient(headers=server.headers, timeout=30) as http:
            async with Client(streamable_http_client(server.base + "/mcp", http_client=http)) as client:
                return (await client.list_tools()).tools

    return asyncio.run(run())


# ------------------------------------------------------------------------- plugin ownership


def test_a_plugin_only_sees_and_reads_its_own_jobs(start_serve, fake_model, plugin_dirs):
    """Another plugin asking for the id is refused with "not found", and its own list is empty."""
    fake_model.content = "完成"
    server = start_jobs(start_serve, fake_model)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        accepted = submit(http)
        wait_job(http, accepted["id"], "succeeded")
        peeked = http.get("/v1/plugins/peer/peek", params={"id": accepted["id"]})
        own = http.get("/v1/plugins/peer/jobs").json()["jobs"]
        mine = http.get("/v1/plugins/runner/jobs").json()["jobs"]

    assert peeked.status_code == 400
    assert peeked.json()["error"] == f"unknown job: {accepted['id']}"
    assert own == []
    assert [record["id"] for record in mine] == [accepted["id"]]


# ------------------------------------------------------------------------ one snapshot


def test_a_job_that_writes_several_notes_lands_as_one_undoable_snapshot(
    start_serve, fake_model, plugin_dirs
):
    """New and modified notes from one job are one `ark(plugin:runner): ...` commit, and a
    single `undo` puts the vault back."""
    fake_model.script = [
        tool_call("mcp__ark-core__write", "w1", path="一.md", content="# 一\n第一篇\n", mode="create"),
        tool_call("mcp__ark-core__write", "w2", path="二.md", content="# 二\n第二篇\n", mode="create"),
        tool_call("mcp__ark-core__write", "w3", path="existing.md", content="# 三\n第三篇\n", mode="overwrite"),
        {"content": "写了三篇"},
    ]
    server = start_jobs(start_serve, fake_model)
    (server.vault / "existing.md").write_text("# 旧\n旧内容\n", encoding="utf-8")
    git = ["git", "-c", "user.name=test", "-c", "user.email=test@example.com"]
    subprocess.run([*git, "add", "-A"], cwd=server.vault, check=True, capture_output=True)
    subprocess.run(
        [*git, "commit", "-q", "-m", "seed existing"],
        cwd=server.vault, check=True, capture_output=True,
    )
    before = len(commits(server))

    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        accepted = submit(http, kind="synthesize", prompt="写三篇")
        record = wait_job(http, accepted["id"], "succeeded")

    new_commits = commits(server)[: len(commits(server)) - before]
    assert len(new_commits) == 1, new_commits
    assert new_commits[0].startswith("ark(plugin:runner):")
    assert record["commit"] == subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=server.vault, text=True, encoding="utf-8"
    ).strip()
    assert (server.vault / "一.md").is_file() and (server.vault / "二.md").is_file()
    assert "第三篇" in (server.vault / "existing.md").read_text(encoding="utf-8")

    undone = mcp(server, "undo", {"commit": record["commit"], "host": "test"})
    assert not undone.is_error, undone.content[0].text
    assert not (server.vault / "一.md").exists() and not (server.vault / "二.md").exists()
    assert "旧内容" in (server.vault / "existing.md").read_text(encoding="utf-8")


# --------------------------------------------------------------------------- tool table


def test_the_job_tool_table_has_no_external_write_tool_and_no_excluded_one(
    start_serve, fake_model, plugin_dirs, tmp_path
):
    """The filter bites where the schemas are built: the fake model's own `tools` array carries
    no `external_write` tool at all - neither the plugin's declared one (`runner_outside`) nor
    an external `mcp.json` server's, whose metadata is never trusted - and not the tool the
    submitter excluded (`delete`, the one the gardener excludes), while the read-only probe is
    still there and `write` is still how a job does its work."""
    import sys

    from ark_testkit.fake_mcp_server import create_fake_server

    script = tmp_path / "fake_server.py"
    script.write_text(create_fake_server(tmp_path / "calls.jsonl", ["write_file", "read_file"]),
                      encoding="utf-8")
    fake_model.script = [{"content": "没有外部写"}]
    server = start_serve(
        toml=job_toml(fake_model.api_base),
        env=ENV,
        seed_commit=True,
        files={"mcp.json": json.dumps(
            {"mcpServers": {"ext": {"command": sys.executable, "args": [str(script)]}}}
        )},
    )
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        accepted = submit(http, plugin="runner2", exclude_tools=["delete"])
        wait_job(http, accepted["id"], "succeeded")

    names = offered(fake_model.requests[0])
    assert "mcp__ark-core__runner_probe" in names  # a read-only plugin tool still reaches the job
    assert "mcp__ark-core__runner_outside" not in names  # the declared external_write does not
    # An external server's tools are never trusted, so they are all external_write: none attends.
    assert not [name for name in names if name.startswith("mcp__ext__")]
    assert "mcp__ark-core__delete" not in names  # a vault_write tool the submitter excluded
    assert "mcp__ark-core__write" in names  # a vault write is still how a job does its work
    assert "mcp__ark-core__move" in names  # an unexcluded vault write stays offered
    assert {"mcp__ark-core__read", "mcp__ark-core__search"} <= names


def test_an_excluded_tool_is_refused_at_dispatch_not_only_hidden(start_serve, fake_model, plugin_dirs):
    """A model that calls a withheld tool anyway is refused, and the call does not run: hiding
    the schema is only the offer, refusing the call is the enforcement. `delete` is the case
    that matters - a job must never be able to delete a note, even by naming it."""
    fake_model.script = [
        tool_call("mcp__ark-core__delete", "d1", paths=[{"path": "note.md"}]),
        {"content": "删除被拒绝"},
    ]
    server = start_jobs(start_serve, fake_model)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        accepted = submit(http, plugin="runner2", exclude_tools=["delete"])
        wait_job(http, accepted["id"], "succeeded")

    entries = [
        json.loads(line)
        for line in (server.vault / ".ark" / "agent-runs.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    refused = [entry for entry in entries if entry.get("type") == "tool_call"]
    assert [entry["tool_name"] for entry in refused] == ["mcp__ark-core__delete"]
    assert refused[0]["success"] is False
    assert (server.vault / "note.md").is_file()


def test_an_excluded_read_tool_in_a_concurrent_batch_is_refused_too(
    start_serve, fake_model, plugin_dirs
):
    """The refusal is not a property of the serial path: a withheld *read* tool arriving in a
    two-call step would otherwise bypass `_run_one` and execute, because the concurrent batch
    dispatches both calls straight to `_execute_tool`."""
    fake_model.script = [
        tool_calls(
            ("mcp__ark-core__read", "r1", {"path": "note.md"}),
            ("mcp__ark-core__read", "r2", {"path": "note.md"}),
        ),
        {"content": "读完了"},
    ]
    server = start_jobs(start_serve, fake_model)
    (server.vault / "note.md").write_text("# note\n笔记正文\n", encoding="utf-8")
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        accepted = submit(http, plugin="runner2", exclude_tools=["read"])
        wait_job(http, accepted["id"], "succeeded")

    entries = [
        json.loads(line)
        for line in (server.vault / ".ark" / "agent-runs.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    calls = [entry for entry in entries if entry.get("type") == "tool_call"]
    assert [entry["tool_name"] for entry in calls] == ["mcp__ark-core__read"] * 2
    assert all(entry["success"] is False for entry in calls), "a withheld read tool ran via the batch path"


def test_the_same_vault_still_offers_the_foreground_chat_every_published_tool(
    start_serve, fake_model, plugin_dirs
):
    """The filter is the job's, not the host's: a foreground turn over the same vault is
    offered the external-write probe and `delete` exactly as before."""
    from test_operation_isolation_serve import turn

    fake_model.script = [{"content": "前台回答"}, {"content": "作业回答"}]
    server = start_jobs(start_serve, fake_model)
    turn(server, "foreground")
    foreground = offered(fake_model.requests[0])
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        accepted = submit(http, plugin="runner2", exclude_tools=["delete"])
        wait_job(http, accepted["id"], "succeeded")
    background = offered(fake_model.requests[1])

    assert "mcp__ark-core__runner_outside" in foreground
    assert "mcp__ark-core__delete" in foreground
    assert "mcp__ark-core__runner_outside" not in background
    assert "mcp__ark-core__delete" not in background


# --------------------------------------------------------------------- step cap and routes


def test_a_job_stops_at_sixty_steps_and_the_sixty_first_call_offers_no_tools(
    start_serve, fake_model, plugin_dirs
):
    """`JOB_MAX_STEPS` is 60: sixty tool-bearing model calls, then one tool-less wrap-up - the
    same graceful stop a 20-step foreground turn already has."""
    steps = [
        tool_call("ark_plan", f"plan-{index}", steps=[{"title": f"第 {index} 步", "status": "in_progress"}])
        for index in range(60)
    ]
    fake_model.script = [*steps, {"content": "步数用完，收尾"}]
    server = start_jobs(start_serve, fake_model, session=5000000)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=300) as http:
        accepted = submit(http, prompt="一直做下去")
        record = wait_job(http, accepted["id"], "succeeded", timeout=300)

    with_tools = [request for request in fake_model.requests if request.get("tools")]
    assert len(with_tools) == 60
    assert len(fake_model.requests) == 61
    assert not fake_model.requests[-1].get("tools")
    assert "步数已经用完" in streamed(fake_model.requests[-1])
    assert record["result_text"] == "步数用完，收尾"


def test_a_job_defaults_to_the_deep_model(start_serve, fake_model, plugin_dirs):
    """With `[model] deep` configured the job's model calls are the deep model's."""
    fake_model.route("fake-deep", [{"content": "深度回答"}])
    server = start_jobs(start_serve, fake_model, deep=True)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        deep_job = submit(http, prompt="用深档跑")
        deep_record = wait_job(http, deep_job["id"], "succeeded")

    assert {request["model"] for request in fake_model.requests} == {"fake-deep"}
    assert deep_record["result_text"] == "深度回答"


def test_a_job_falls_back_to_the_chat_model_when_no_deep_model_is_configured(
    start_serve, fake_model, plugin_dirs
):
    """The existing tier fallback serves the job from the conversation model - never a failure."""
    fake_model.script = [{"content": "对话档回答"}]
    server = start_jobs(start_serve, fake_model)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        accepted = submit(http, prompt="没有深档就跑对话档")
        record = wait_job(http, accepted["id"], "succeeded")

    assert {request["model"] for request in fake_model.requests} == {"fake-chat"}
    assert record["result_text"] == "对话档回答"


def test_a_job_spends_into_the_daily_budget_file(start_serve, fake_model, plugin_dirs):
    """The job shares the serve-wide usage tracker, so its tokens land in
    `.ark/agent-daily-usage.json` like any foreground turn's."""
    fake_model.script = [
        {"content": "花了钱", "usage": {"prompt_tokens": 300, "completion_tokens": 120, "total_tokens": 420}}
    ]
    server = start_jobs(start_serve, fake_model)
    usage_file = server.vault / ".ark" / "agent-daily-usage.json"
    before = json.loads(usage_file.read_text(encoding="utf-8"))["tokens"]

    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        accepted = submit(http, prompt="花点预算")
        record = wait_job(http, accepted["id"], "succeeded")

    after = json.loads(usage_file.read_text(encoding="utf-8"))["tokens"]
    assert record["usage"] == {"input": 300, "output": 120}
    assert after - before == 420
