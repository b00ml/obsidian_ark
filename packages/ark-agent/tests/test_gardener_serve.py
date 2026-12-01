"""The gardener plugin through the real `ark serve`: three entries, one job, one report.

Ticket 04 (`04-gardener-material-entry`) is one seam: the user picks material in the workbench,
the plugin submits a `synthesize` job through `ctx.jobs`, the job's own model writes mature notes
under the configured folder, and the finish callback turns the Skill's trailing
`gardener-report` fence into the record's structured `result`.

Ticket 06 (`06-topic-entry-and-vault-plan`) adds the second job kind to the same seam: a `plan`
job either over the whole vault or over one topic text, answering with topic clusters through a
`gardener-plan` fence, which the callback parses and filters. Its metadata-only guarantee is
asserted on the tool table the fake model was *offered* and on the calls it actually made - never
on the prompt's wording.

Every observation here is public: the plugin catalog row, the plugin's own routes, the job
record under `.ark/jobs/`, the vault files, the Git history, and the `tools` array the fake model
was actually offered. Nothing imports the gardener backend.

The gardener ships in `plugins/gardener/` with its Skills in `skills/gardener/` and
`skills/gardener-plan/`, so these tests exercise the real ones - a scratch copy would prove
nothing about what a user gets.
"""

import hashlib
import json
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
from test_confirmation import ENV
from test_jobs_serve import commits, offered, tool_call

NOTES = "笔记"
FOLDER = "整理/"
TARGET = f"{FOLDER}已有成熟笔记.md"
MATURE = f"{FOLDER}甲乙两篇的实证结论.md"

SOURCE_A = f"{NOTES}/甲.md"
SOURCE_B = f"{NOTES}/乙.md"

#: Two real notes with headings, so the report's `[[笔记名#小标题]]` citations can resolve, plus
#: a tag on each so the tag entry has something to find, and one existing mature note to merge
#: into.
VAULT_FILES = {
    SOURCE_A: "---\ntags: [结论, 甲]\n---\n\n# 甲\n\n## 结论\n\n甲的第一条结论。\n\n## 依据\n\n甲的依据。\n",
    SOURCE_B: "---\ntags: [结论, 乙]\n---\n\n# 乙\n\n## 结论\n\n乙的第一条结论。\n",
    TARGET: "# 已有成熟笔记\n\n## 旧结论\n\n旧的结论。\n",
}

#: The mature note the fake model writes; its citations resolve against the two sources.
MATURE_NOTE = """\
# 甲乙两篇的实证结论

## 结论

甲的第一条结论（[[笔记/甲#结论]]）；乙的第一条结论（[[笔记/乙#结论]]）。

## 来源

- [[笔记/甲]]
- [[笔记/乙]]
"""

#: The report fence the Skill requires, exactly as the model would emit it.
REPORT = {
    "created": [{"path": MATURE, "sources": [SOURCE_A, SOURCE_B]}],
    "modified": [],
    "deletions": [],
}


def report_block(report: dict) -> str:
    """One fenced `gardener-report` block, the shape the Skill pins."""
    return "```gardener-report\n" + json.dumps(report, ensure_ascii=False, indent=2) + "\n```\n"


def reply(text: str) -> dict:
    """A scripted model answer that keeps its newlines.

    `FakeModel`'s plain `{"content": ...}` path streams the reply word by word, joining the
    words back with single spaces - which flattens a fenced code block into one line and would
    make this test's report unparsable for a reason the real model never has. One verbatim chunk
    is the honest stand-in for a model that emits the fence it was told to emit.
    """
    return {"content_chunks": [text]}


def gardener_toml(api_base: str, *, daily: int = 1000000, core: str = "") -> str:
    """The vault config every test shares: one fake model, the gardener enabled.

    `tool_disclosure_threshold` is raised so every published group mounts on a bare surface.
    This is load-bearing for the ticket's "the job's tool table has no `delete`" assertion: a
    bare install already publishes past `DEFAULT_TOOL_DISCLOSURE_THRESHOLD` (30), so without
    this pin a group - Core included - could be absent from the model's `tools` array for a
    progressive-disclosure reason, and the test would pass while proving nothing about the job's
    own `exclude_tools` filter. The `test_toolsets_serve.py` `MOUNT_ALL` idiom, pinned here per
    `test_tasks_create_serve.py`'s same fix.

    `core` is extra key lines for the *existing* `[core]` table: `start_serve` writes that header
    and `listen` before appending `toml`, so the first thing `toml` contributes - `core` - is
    still inside `[core]`, and a second `[core]` header would be a TOML error. Ticket 05's tests
    use it to add an `ai_exclude` prefix.
    """
    return (
        f"{core}"
        f'[model]\nchat = "openai/fake-chat"\nchat_api_base = "{api_base}"\n'
        f"\n[budget.agent]\nsession_tokens = 100000\ndaily_tokens = {daily}\n"
        "\n[agent]\ntool_disclosure_threshold = 1000\n"
        '\n[plugins]\nenabled = ["gardener"]\n'
    )


def start_gardener(start_serve, fake_model, *, daily: int = 1000000, files=None):
    return start_serve(
        toml=gardener_toml(fake_model.api_base, daily=daily),
        env=ENV,
        files=VAULT_FILES if files is None else files,
        seed_commit=True,
    )


def submit(http, **body) -> dict:
    response = http.post("/v1/plugins/gardener/jobs", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def plugin_job(http, job_id: str) -> dict:
    response = http.get("/v1/plugins/gardener/job", params={"id": job_id})
    assert response.status_code == 200, response.text
    return response.json()["job"]


def wait_plugin_job(http, job_id: str, status: str = "succeeded", timeout: float = 60.0) -> dict:
    """Poll the plugin's own route until the job is terminal; a monotonic deadline, no sleep."""
    deadline = time.monotonic() + timeout
    while True:
        record = plugin_job(http, job_id)
        if record["status"] == status:
            return record
        assert record["status"] not in ("failed", "succeeded"), (
            f"job {job_id} settled as {record['status']}, not {status}; error={record['error']!r}"
        )
        assert time.monotonic() < deadline, f"job {job_id} stayed {record['status']}"
        time.sleep(0.02)


def bytes_of(server, paths) -> dict[str, bytes]:
    """Each note's raw bytes - the same bytes a `content_hash` is taken over."""
    return {path: (server.vault / path).read_bytes() for path in paths}


def content_of(server, paths) -> dict[str, bytes]:
    """Each note's bytes with line endings normalised, for before/after `undo` comparisons.

    `git revert` may check files out with CRLF on Windows, so a raw comparison after an undo would
    fail on the checkout's style rather than on what the undo restored.
    """
    return {path: raw.replace(b"\r\n", b"\n") for path, raw in bytes_of(server, paths).items()}


def streamed(request: dict) -> str:
    """Everything one model request carried, system message included (the Skill residency check)."""
    return "\n".join(str(message.get("content") or "") for message in request["messages"])


def job_ids(jobs_dir) -> list[str]:
    return sorted(path.stem for path in jobs_dir.glob("*.json"))


def wait_until(condition, what: str, timeout: float = 90.0) -> None:
    """Poll a predicate with a monotonic deadline, never a fixed sleep.

    The cold-process trap this avoids: a job record becomes `succeeded` before the finish callback
    has run, and the fake model's `requests` list is filled by the serving process. Sampling
    either immediately after a status poll can read a business artifact that has not been written
    yet - and on a cold interpreter LiteLLM's first call takes seconds. So every assertion here
    waits on the artifact itself (the parsed clusters, the tool messages) rather than on the job's
    status.
    """
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, f"timed out waiting for {what}"
        time.sleep(0.02)


def plan_block(clusters) -> str:
    """One fenced `gardener-plan` block, the shape the plan Skill pins."""
    return "```gardener-plan\n" + json.dumps({"clusters": clusters}, ensure_ascii=False, indent=2) + "\n```\n"


def tool_calls_made(request: dict) -> list[str]:
    """Every tool name one model request's transcript shows the model calling."""
    names = []
    for message in request.get("messages") or []:
        for call in message.get("tool_calls") or []:
            function = call.get("function") or {}
            if isinstance(function.get("name"), str):
                names.append(function["name"])
    return names


def tool_messages(request: dict) -> list[str]:
    """Every tool receipt one model request carried - what a tool answered, verbatim."""
    return [
        str(message.get("content") or "")
        for message in request.get("messages") or []
        if message.get("role") == "tool"
    ]


def submit_plan(http, **body) -> dict:
    response = http.post("/v1/plugins/gardener/plan", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def confirm(http, **body) -> dict:
    response = http.post("/v1/plugins/gardener/confirm", json=body)
    assert response.status_code == 200, response.text
    return response.json()


# --------------------------------------------------------------- the plugin and its setting


def test_the_plugin_is_enabled_with_a_view_and_one_folder_setting(start_serve, fake_model):
    """The catalog row the shell mounts from, and the one setting the ticket pins: `folder`,
    a string defaulting to `整理/` - and nothing speculative beside it."""
    server = start_gardener(start_serve, fake_model)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        catalog = http.get("/v1/plugins").json()["plugins"]
        row = next(plugin for plugin in catalog if plugin["name"] == "gardener")
        settings = http.get("/v1/plugins/gardener/settings")

    assert row["state"] == "enabled", row["error"]
    assert row["view"] == "/v1/plugins/gardener/assets/view.js"
    assert row["settings"] is True
    assert settings.status_code == 200
    state = settings.json()
    assert state["settings"] == {"folder": FOLDER}
    assert [item["key"] for item in state["declarations"]] == ["folder"]
    assert state["declarations"][0]["type"] == "string"
    assert state["declarations"][0]["default"] == FOLDER
    assert state["note"] is None  # reading the declaration writes nothing


def test_the_workbench_asset_is_the_plugin_view(start_serve, fake_model):
    """`frontend = "view.js"` is served as a real ES module that registers one garden view."""
    server = start_gardener(start_serve, fake_model)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        asset = http.get("/v1/plugins/gardener/assets/view.js")

    assert asset.status_code == 200
    assert "export function setup(ctx)" in asset.text
    assert "registerView" in asset.text


# ------------------------------------------------------------- the three material entries


def test_each_of_the_three_entries_submits_a_synthesize_job(start_serve, fake_model):
    """A directory, a tag and a hand-picked list all become one `synthesize` job, and the job's
    route carries the resolved sources - so the report's paths can be checked against them."""
    answer = reply("已整理。\n\n" + report_block(REPORT))
    fake_model.script = [dict(answer), dict(answer), dict(answer)]
    server = start_gardener(start_serve, fake_model)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        by_folder = submit(http, entry="folder", folder=NOTES)
        by_tag = submit(http, entry="tag", tag="结论")
        by_paths = submit(http, entry="paths", paths=[SOURCE_A, SOURCE_B])
        records = {
            "folder": wait_plugin_job(http, by_folder["id"]),
            "tag": wait_plugin_job(http, by_tag["id"]),
            "paths": wait_plugin_job(http, by_paths["id"]),
        }
        # A tag nothing carries is a clean refusal, not an empty job.
        untagged = http.post("/v1/plugins/gardener/jobs", json={"entry": "tag", "tag": "没有的标签"})
        listed = http.get("/v1/plugins/gardener/jobs").json()

    for entry, record in records.items():
        assert record["kind"] == "synthesize", entry
        assert record["status"] == "succeeded", entry
        assert record["entry"] == entry, entry
    # The folder and tag entries resolve from the index; the hand-picked list keeps the order
    # the user picked, which is the one thing the index cannot know.
    assert {item["path"] for item in records["folder"]["sources"]} == {SOURCE_A, SOURCE_B}
    assert {item["path"] for item in records["tag"]["sources"]} == {SOURCE_A, SOURCE_B}
    assert [item["path"] for item in records["paths"]["sources"]] == [SOURCE_A, SOURCE_B]
    assert untagged.status_code == 400 and "来源" in untagged.json()["error"]
    assert sorted(row["id"] for row in listed["jobs"]) == sorted(
        entry["id"] for entry in (by_folder, by_tag, by_paths)
    )
    assert listed["folder"] == FOLDER


def test_a_refused_submission_writes_no_job_and_no_note(start_serve, fake_model):
    """Every refusal is a 400 before a record exists: no bogus entry name, no empty material,
    no unknown path, no unknown target - and nothing on disk afterwards."""
    server = start_gardener(start_serve, fake_model)
    jobs_dir = server.vault / ".ark" / "jobs"
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        cases = {
            "unknown entry": {"entry": "vault"},
            "no material": {"entry": "folder"},
            "missing path": {"entry": "paths", "paths": ["没有/这篇.md"]},
            "empty paths": {"entry": "paths", "paths": []},
            "bad target": {"entry": "paths", "paths": [SOURCE_A], "target": "没有/目标.md"},
            "blank tag": {"entry": "tag", "tag": "   "},
        }
        refusals = {}
        for name, body in cases.items():
            response = http.post("/v1/plugins/gardener/jobs", json=body)
            assert response.status_code == 400, (name, response.status_code, response.text)
            refusals[name] = response.json()["error"]
        unknown = http.get("/v1/plugins/gardener/job", params={"id": "does-not-exist"})

    assert not (jobs_dir.is_dir() and job_ids(jobs_dir))
    assert unknown.status_code == 400 and "unknown job" in unknown.json()["error"]
    assert all(refusals.values())


# --------------------------------------------------------------------- the whole run, once


def test_the_run_writes_into_the_folder_reports_it_and_leaves_the_sources_untouched(
    start_serve, fake_model
):
    """The end-to-end path ticket 04 exists for: submit -> the job's model writes a mature note
    under `整理/` -> the report fence becomes `result` -> the sources are byte-identical -> the
    whole run is one commit -> `delete` was never on the table."""
    fake_model.script = [
        tool_call("mcp__ark-core__write", "w1", path=MATURE, content=MATURE_NOTE, mode="create"),
        reply("已整理出《甲乙两篇的实证结论》。\n\n" + report_block(REPORT)),
    ]
    server = start_gardener(start_serve, fake_model)
    before_bytes = bytes_of(server, [SOURCE_A, SOURCE_B])
    before_commits = len(commits(server))

    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        accepted = submit(http, entry="paths", paths=[SOURCE_A, SOURCE_B])
        record = wait_plugin_job(http, accepted["id"])

    after_commits = commits(server)
    new_commits = after_commits[: len(after_commits) - before_commits]

    # One mature note in the configured folder, with its source list and its citations.
    mature = (server.vault / MATURE).read_text(encoding="utf-8")
    assert "[[笔记/甲#结论]]" in mature and "[[笔记/乙#结论]]" in mature
    assert mature.rstrip().endswith("- [[笔记/乙]]")

    # The report was parsed into the structured slot, and the view's route renders it.
    assert record["report"] == REPORT
    assert record["report_is_valid"] is True
    assert record["source_count"] == 2
    assert record["target"] is None

    # The sources are untouched, byte for byte - and the record's own hashes say so.
    assert bytes_of(server, [SOURCE_A, SOURCE_B]) == before_bytes
    assert {item["path"]: item["content_hash"] for item in record["sources"]} == {
        path: hashlib.sha256(raw).hexdigest() for path, raw in before_bytes.items()
    }

    # One commit for the whole run, attributed to the plugin.
    assert len(new_commits) == 1, new_commits
    assert new_commits[0].startswith("ark(plugin:gardener):")
    assert record["commit"] == subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=server.vault, text=True, encoding="utf-8"
    ).strip()

    # The Skill regulated the run: its body was in the system area before the first model call,
    # and the prompt told the model which folder to write into. The two phrases below exist only
    # in the Skill body, never in the job's prompt - so finding them proves the `/gardener` line
    # mounted the body rather than the model being told about it.
    system_text = str(fake_model.requests[0]["messages"][0].get("content") or "")
    assert "# 知识园丁：把指定材料整理成成熟笔记" in system_text
    assert "## 删除建议" in system_text
    assert f"成熟笔记文件夹：{FOLDER}" in streamed(fake_model.requests[-1])

    # `delete` was never offered: the spec's hard rule, proved on the wire.
    names = offered(fake_model.requests[0])
    assert "mcp__ark-core__delete" not in names
    assert {"mcp__ark-core__write", "mcp__ark-core__patch", "mcp__ark-core__read"} <= names
    # And the report went back through the Skill's fence, not a tool: no gardener tool exists.
    assert not [name for name in names if "gardener" in name.casefold()]


def test_changing_the_setting_changes_both_the_instruction_and_the_write_target(
    start_serve, fake_model
):
    """The setting is not decoration: a new value re-targets the Skill's instruction and the
    file the job writes, with no code change."""
    other = "成熟笔记/"
    report = {"created": [{"path": f"{other}甲乙两篇的实证结论.md", "sources": [SOURCE_A, SOURCE_B]}],
              "modified": [], "deletions": []}
    fake_model.script = [
        tool_call("mcp__ark-core__write", "w1", path=f"{other}甲乙两篇的实证结论.md",
                  content=MATURE_NOTE, mode="create"),
        reply("写好了。\n\n" + report_block(report)),
    ]
    server = start_gardener(start_serve, fake_model)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        saved = http.put("/v1/plugins/gardener/settings", json={"folder": other})
        assert saved.status_code == 200, saved.text
        assert saved.json()["settings"]["folder"] == other
        accepted = submit(http, entry="paths", paths=[SOURCE_A, SOURCE_B])
        record = wait_plugin_job(http, accepted["id"])

    assert (server.vault / other / "甲乙两篇的实证结论.md").is_file()
    assert not (server.vault / MATURE).exists()
    assert record["report"] == report
    assert f"成熟笔记文件夹：{other}" in streamed(fake_model.requests[-1])


def test_a_target_note_is_merged_into_with_patch_and_creates_nothing(start_serve, fake_model):
    """Target-note mode: the job reads the existing note, patches it with the content hash it
    just read, and no second file appears."""
    server = start_gardener(start_serve, fake_model)
    target_hash = hashlib.sha256((server.vault / TARGET).read_bytes()).hexdigest()
    fake_model.script = [
        tool_call("mcp__ark-core__read", "r1", path=TARGET),
        tool_call(
            "mcp__ark-core__patch", "p1", path=TARGET,
            find="## 旧结论\n\n旧的结论。\n",
            replace="## 旧结论\n\n旧的结论。\n\n## 新结论\n\n甲的结论（[[笔记/甲#结论]]）。\n",
            expected_hash=target_hash,
        ),
        reply("已并入已有笔记。\n\n" + report_block(
            {"created": [], "modified": [{"path": TARGET, "sources": [SOURCE_A]}], "deletions": []})),
    ]
    before_commits = len(commits(server))
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        accepted = submit(http, entry="paths", paths=[SOURCE_A], target=TARGET)
        record = wait_plugin_job(http, accepted["id"])

    merged = (server.vault / TARGET).read_text(encoding="utf-8")
    assert "## 新结论" in merged and "旧的结论。" in merged
    assert record["target"] == TARGET
    assert record["report"]["created"] == []
    assert record["report"]["modified"] == [{"path": TARGET, "sources": [SOURCE_A]}]
    # No second file appeared in the mature-note folder.
    assert sorted(path.name for path in (server.vault / FOLDER).iterdir()) == ["已有成熟笔记.md"]
    new_commits = commits(server)[: len(commits(server)) - before_commits]
    assert len(new_commits) == 1 and new_commits[0].startswith("ark(plugin:gardener):")
    # The prompt asked for the merge and named the note, with the hash discipline in place.
    prompt = streamed(fake_model.requests[-1])
    assert "并入" in prompt and TARGET in prompt and "内容哈希" in prompt


# ------------------------------------------------------------------ the report, and not one


def test_an_invalid_report_keeps_the_job_succeeded_and_shows_the_raw_answer(
    start_serve, fake_model
):
    """A missing report is not a failed job and never an invented one: `result` stays empty so
    the page can show the raw text and say the report was unusable."""
    fake_model.script = [reply("整理好了，但忘了附报告。")]
    server = start_gardener(start_serve, fake_model)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        accepted = submit(http, entry="paths", paths=[SOURCE_A, SOURCE_B])
        record = wait_plugin_job(http, accepted["id"])
        base = http.get(f"/v1/jobs/{accepted['id']}").json()

    assert record["status"] == "succeeded"
    assert record["report"] is None and record["report_is_valid"] is False
    assert "忘了附报告" in record["result_text"]
    assert base["result"] is None and base["status"] == "succeeded"


def test_a_malformed_report_fence_is_not_a_report(start_serve, fake_model):
    """A fence that is not JSON, and one whose arrays are the wrong type, are both refused - the
    shape is validated, not taken on faith. The last fence is the one that counts."""
    draft = {"created": [{"path": f"{FOLDER}草稿.md", "sources": [SOURCE_A]}],
             "modified": [], "deletions": []}
    fake_model.script = [
        reply("第一版。\n\n```gardener-report\nnot json at all\n```\n"),
        reply("第二版。\n\n" + report_block(draft) + "\n" + report_block(REPORT)),
        reply("第三版。\n\n```gardener-report\n" + json.dumps(
            {"created": "甲", "modified": [], "deletions": []}) + "\n```\n"),
    ]
    server = start_gardener(start_serve, fake_model)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=120) as http:
        first = submit(http, entry="paths", paths=[SOURCE_A])
        broken_json = wait_plugin_job(http, first["id"])
        second = submit(http, entry="paths", paths=[SOURCE_A])
        last_fence_wins = wait_plugin_job(http, second["id"])
        third = submit(http, entry="paths", paths=[SOURCE_A])
        wrong_shape = wait_plugin_job(http, third["id"])

    assert broken_json["report"] is None and broken_json["report_is_valid"] is False
    assert broken_json["status"] == "succeeded"
    # A model that drafts twice ends with one report; the last fence describes what it did.
    assert last_fence_wins["report"] == REPORT
    assert wrong_shape["report"] is None and wrong_shape["status"] == "succeeded"


def test_a_report_missing_one_of_the_three_arrays_is_refused(start_serve, fake_model):
    """The report is exactly `created`, `modified` and `deletions`: a model that drops an array
    has not answered the contract, and a partial report would make the page guess."""
    partial = {"created": [{"path": MATURE, "sources": [SOURCE_A]}]}
    # A *well-formed* fence whose JSON is missing two of the three arrays: the shape is what
    # fails here, not the parsing.
    fake_model.content = ""
    fake_model.script = [reply("整理完了。\n\n" + report_block(partial))]
    server = start_gardener(start_serve, fake_model)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        accepted = submit(http, entry="paths", paths=[SOURCE_A])
        record = wait_plugin_job(http, accepted["id"])

    assert record["report"] is None and record["report_is_valid"] is False
    assert record["status"] == "succeeded"


def test_a_terminal_record_a_dead_process_owed_is_replayed_into_its_report(start_serve, fake_model):
    """The durable callback's payoff, on its own seam: a job ended in a process that never got to
    call back, so its record holds the report text but an empty `result`. The next start registers
    the parser again and the engine replays the one delivery it owed - which is exactly what a
    submit-time `on_finish` could never do, because it only lives in the submitting process."""
    # `<vault>/.ark/jobs/<id>.json` is the documented record format and the engine's own input, so
    # seeding one is how "the previous process died" is spelled without racing a hang. Every field
    # the record carries is spelled out, so this cannot pass on a record the engine would reject.
    orphan_id = "11111111-2222-3333-4444-555555555555"
    orphan = {
        "id": orphan_id,
        "plugin": "gardener",
        "kind": "synthesize",
        "input": {"prompt": "整理", "entry": "paths", "folder": FOLDER,
                  "material": None, "target": None,
                  "sources": [{"path": SOURCE_A, "content_hash": "a"}]},
        "status": "interrupted",
        "created_at": "2026-12-01T00:00:00+08:00",
        "started_at": "2026-12-01T00:00:01+08:00",
        "ended_at": "2026-12-01T00:00:02+08:00",
        "result_text": "已整理。\n\n" + report_block(REPORT),
        "result": None,
        "error": "服务重启，作业被中断（原状态 running）",
        "commit": None,
        "usage": {"input": 0, "output": 0},
        "session_id": f"job-{orphan_id}",
    }
    server = start_serve(
        toml=gardener_toml(fake_model.api_base),
        env=ENV,
        files={
            **VAULT_FILES,
            f".ark/jobs/{orphan_id}.json": json.dumps(orphan, ensure_ascii=False),
        },
        seed_commit=True,
    )
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        deadline = time.monotonic() + 30
        while True:
            record = plugin_job(http, orphan_id)
            if record["report"] is not None:
                break
            assert time.monotonic() < deadline, f"the replayed report never landed: {record['status']}"
            time.sleep(0.02)

    assert record["report"] == REPORT
    assert record["report_is_valid"] is True
    # The replay did not invent a run: the record's status and reason are the dead process's own.
    assert record["status"] == "interrupted"
    assert "服务重启" in (record["error"] or "")
    # And the engine wrote the parsed report to the record's structured slot, not just to the view.
    stored = json.loads((server.vault / ".ark" / "jobs" / f"{orphan_id}.json").read_text(encoding="utf-8"))
    assert stored["result"] == REPORT


def test_an_empty_material_selection_is_refused_before_a_job_exists(start_serve, fake_model):
    """A folder with no notes in it is the user's typo, not a job that burns tokens finding out."""
    server = start_gardener(start_serve, fake_model)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        response = http.post("/v1/plugins/gardener/jobs", json={"entry": "folder", "folder": "空目录/"})
        empty_tag = http.post("/v1/plugins/gardener/jobs", json={"entry": "tag", "tag": "没有的标签"})

    assert response.status_code == 400 and "来源" in response.json()["error"]
    assert empty_tag.status_code == 400 and "来源" in empty_tag.json()["error"]
    assert not job_ids(server.vault / ".ark" / "jobs")


# =========================================================== ticket 05: 删除建议与勾选执行
#
# The seam is still the plugin's own HTTP surface plus the vault, the Git history and the
# `tools` array the fake model was offered. Nothing here imports the gardener backend, and no
# test asserts an internal variable: a suggestion is "shown" when the job's route carries it,
# and a note is "deleted" when the file is gone from disk and the commit says so.

#: The third source: a note that links to 甲, so deleting 甲 with a replacement re-points it.
SOURCE_C = f"{NOTES}/丙.md"
LINKER = f"{NOTES}/引用甲的笔记.md"

#: A note under the default `[core] readonly` prefix, and one the vault is told to hide from the
#: AI. Both exist on disk, so a suggestion naming them is refused for its own reason and not
#: because the file is missing.
READONLY_NOTE = "raw/原文.md"
EXCLUDED_DIR = "私人/"
EXCLUDED_NOTE = f"{EXCLUDED_DIR}日记.md"
EXCLUDED_FLAG_NOTE = f"{NOTES}/只给自己看.md"

#: What the deletion tests' vault holds: the two sources, a mature note that absorbed 甲, a note
#: that links to 甲 (to prove the re-point), and the three notes a suggestion must never reach.
DELETE_FILES = {
    **VAULT_FILES,
    MATURE: MATURE_NOTE,
    LINKER: "# 引用甲的笔记\n\n见 [[笔记/甲]] 的结论。\n",
    READONLY_NOTE: "# 原文\n\n只读。\n",
    EXCLUDED_NOTE: "# 日记\n\n私密。\n",
    EXCLUDED_FLAG_NOTE: "---\nark_ai: false\n---\n\n# 只给自己看\n\n私密。\n",
}

#: The config every deletion test runs under: the readonly prefix is the default, the ai-excluded
#: directory is explicit so the test exercises the `[core] ai_exclude` valve rather than assuming it.
DELETE_CORE = 'ai_exclude = ["私人/"]\n'

#: The report with one suggestion per source, so "delete only what was ticked" has two rows.
DELETE_REPORT = {
    "created": [{"path": MATURE, "sources": [SOURCE_A, SOURCE_B]}],
    "modified": [],
    "deletions": [
        {"path": SOURCE_A, "absorbed_by": MATURE, "reason": "结论已全部并入该笔记"},
        {"path": SOURCE_B, "absorbed_by": MATURE, "reason": "结论已全部并入该笔记"},
    ],
}


def delete_toml(api_base: str, *, daily: int = 1000000) -> str:
    """`gardener_toml` plus the `[core] ai_exclude` this ticket's privacy rule is tested against."""
    return gardener_toml(api_base, daily=daily, core=DELETE_CORE)


def start_deleting(start_serve, fake_model, *, files=None, seed_commit=True):
    return start_serve(
        toml=delete_toml(fake_model.api_base),
        env=ENV,
        files=DELETE_FILES if files is None else files,
        seed_commit=seed_commit,
    )


def execute(http, job_id: str, selected) -> dict:
    response = http.post("/v1/plugins/gardener/delete", json={"job": job_id, "selected": selected})
    assert response.status_code == 200, response.text
    return response.json()


def tool_text(result) -> str:
    """A tool result's text, from whichever half of it the server filled in."""
    structured = getattr(result, "structured_content", None)
    if structured:
        value = structured["result"] if "result" in structured else structured
        return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return "\n".join(part.text for part in (result.content or []) if isinstance(part.text, str))


def history_rows(server) -> list[str]:
    """The history page's own source: the `history` tool's rows, one commit each.

    Deliberately not `git log`: the ticket is that the deletion commit is visible *in the history
    page*, so the fact under test is what that page reads, through the tool it reads it with.
    """
    from test_operation_isolation_serve import mcp

    return [row for row in tool_text(mcp(server, "history", {})).splitlines() if row.strip()]


def commit_message(server, rev: str = "HEAD") -> str:
    """One commit's full message (subject and body) - what the history page shows per snapshot."""
    return subprocess.check_output(
        ["git", "-c", "core.quotePath=false", "log", "-1", "--format=%B", rev],
        cwd=server.vault, text=True, encoding="utf-8",
    ).strip()


def head_commit(server) -> str:
    return subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=server.vault, text=True, encoding="utf-8"
    ).strip()


def test_the_job_model_is_never_offered_delete_while_the_foreground_chat_is(
    start_serve, fake_model
):
    """园丁作业发给模型的工具表里没有 `delete` - and the pin that makes that mean something.

    `gardener_toml` raises `[agent] tool_disclosure_threshold` to 1000, so every published group
    mounts on the bare surface. Without it, `delete`'s absence could be progressive disclosure
    hiding a group for a reason unrelated to this ticket, and the assertion would pass while
    proving nothing. The same vault's foreground chat is checked too: it *does* get `delete`,
    so the absence is the job's own `exclude_tools` rather than a vault that lacks the tool.
    """
    fake_model.script = [reply("整理好了。\n\n" + report_block(DELETE_REPORT))]
    server = start_deleting(start_serve, fake_model)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        accepted = submit(http, entry="paths", paths=[SOURCE_A, SOURCE_B])
        wait_plugin_job(http, accepted["id"])
        # The foreground chat, same vault: a normal turn gets the whole published surface.
        with http.stream("POST", "/v1/chat/completions", json={
            "model": "x", "stream": True,
            "messages": [{"role": "user", "content": "你好"}],
        }) as response:
            for _ in response.iter_lines():
                pass

    job_tools = offered(fake_model.requests[0])
    assert "mcp__ark-core__delete" not in job_tools
    # The pin did its job: the job was offered the rest of the write surface, so the model's
    # tool table was not empty for an unrelated reason.
    assert {"mcp__ark-core__write", "mcp__ark-core__patch", "mcp__ark-core__read"} <= job_tools
    # And the same vault's foreground turn still has it: the exclusion is the job's, not the vault's.
    assert "mcp__ark-core__delete" in offered(fake_model.requests[-1])


def test_a_valid_report_offers_each_deletion_suggestion_with_its_absorber_and_reason(
    start_serve, fake_model
):
    """The three facts the page needs per suggestion - 来源路径、吸收它的成熟笔记、理由 - all reach
    the workbench, and each carries no outcome yet because nothing has been executed."""
    fake_model.script = [reply("整理好了。\n\n" + report_block(DELETE_REPORT))]
    server = start_deleting(start_serve, fake_model)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        accepted = submit(http, entry="paths", paths=[SOURCE_A, SOURCE_B])
        record = wait_plugin_job(http, accepted["id"])

    assert record["report_is_valid"] is True
    assert record["report"]["deletions"] == [
        {"path": SOURCE_A, "absorbed_by": MATURE, "reason": "结论已全部并入该笔记", "outcome": None},
        {"path": SOURCE_B, "absorbed_by": MATURE, "reason": "结论已全部并入该笔记", "outcome": None},
    ]
    # Nothing has been executed, so there is no execution to report - and both sources still exist.
    assert record["execution"] is None
    assert (server.vault / SOURCE_A).is_file() and (server.vault / SOURCE_B).is_file()


def test_executing_deletes_exactly_the_ticked_sources_in_one_commit_and_undo_restores_them(
    start_serve, fake_model
):
    """The ticket's core promise, on the two facts that can be observed: the files, and the history.

    One tick of the two suggestions deletes one note and keeps the other; the whole execution is a
    single `ark(...)` commit; and one `undo` puts every byte back - the deleted note, and the note
    whose link was re-pointed.
    """
    fake_model.script = [reply("整理好了。\n\n" + report_block(DELETE_REPORT))]
    server = start_deleting(start_serve, fake_model)
    before = content_of(server, [SOURCE_A, SOURCE_B, LINKER])

    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        accepted = submit(http, entry="paths", paths=[SOURCE_A, SOURCE_B])
        wait_plugin_job(http, accepted["id"])
        before_execute = len(commits(server))
        executed = execute(http, accepted["id"], [SOURCE_A])
        listed = http.get("/v1/plugins/gardener/job", params={"id": accepted["id"]}).json()["job"]

    # Exactly the ticked note is gone; the unticked one is untouched, byte for byte.
    assert not (server.vault / SOURCE_A).exists()
    assert content_of(server, [SOURCE_B]) == {SOURCE_B: before[SOURCE_B]}

    # One commit for the whole execution, attributed to the plugin, and the deletion is named in
    # it - the subject is the plugin operation's own summary and the body lists the delete call.
    new_commits = commits(server)[: len(commits(server)) - before_execute]
    assert len(new_commits) == 1, new_commits
    assert new_commits[0].startswith("ark(plugin:gardener):"), new_commits
    message = commit_message(server)
    assert "delete" in message and SOURCE_A in message, message

    # Both suggestions carry an outcome: the ticked one 已删除, the other 未选.
    assert [(row["path"], row["outcome"]) for row in listed["report"]["deletions"]] == [
        (SOURCE_A, "已删除"),
        (SOURCE_B, "未选"),
    ]
    assert listed["report_is_valid"] is True
    assert executed["execution"]["results"] == [
        {"path": SOURCE_A, "outcome": "已删除"},
        {"path": SOURCE_B, "outcome": "未选"},
    ]

    # One `undo` restores everything, the re-pointed link included.
    from test_operation_isolation_serve import mcp

    mcp(server, "undo", {"commit": head_commit(server)})
    assert content_of(server, [SOURCE_A, SOURCE_B, LINKER]) == before


def test_an_execution_re_points_inbound_links_at_the_absorbing_mature_note(
    start_serve, fake_model
):
    """A note linking to the deleted fragment ends up linking to the mature note that absorbed it,
    so the vault keeps no dangling link - the spec's "指向被删笔记的链接改指向吸收它的成熟笔记"."""
    fake_model.script = [reply("整理好了。\n\n" + report_block(DELETE_REPORT))]
    server = start_deleting(start_serve, fake_model)
    assert "[[笔记/甲]]" in (server.vault / LINKER).read_text(encoding="utf-8")

    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        accepted = submit(http, entry="paths", paths=[SOURCE_A, SOURCE_B])
        wait_plugin_job(http, accepted["id"])
        execute(http, accepted["id"], [SOURCE_A])

    linking = (server.vault / LINKER).read_text(encoding="utf-8")
    assert "[[笔记/甲]]" not in linking
    assert MATURE.removesuffix(".md") in linking
    # The same commit carries the rewrite, so one undo restores the original link (proved above).
    assert SOURCE_A not in linking


def test_a_second_execution_deletes_nothing_and_answers_the_recorded_outcomes(
    start_serve, fake_model
):
    """重复点执行不会再次删除: the second click is a read. The first one is a fact on disk; the
    second makes no commit and reports the same outcomes."""
    fake_model.script = [reply("整理好了。\n\n" + report_block(DELETE_REPORT))]
    server = start_deleting(start_serve, fake_model)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        accepted = submit(http, entry="paths", paths=[SOURCE_A, SOURCE_B])
        wait_plugin_job(http, accepted["id"])
        first = execute(http, accepted["id"], [SOURCE_A])
        after_first = len(commits(server))
        second = execute(http, accepted["id"], [SOURCE_B])

    assert first["executed"] is True
    # The second click asked for the *other* note; it is refused into a no-op by the record, not run.
    assert second["executed"] is False
    assert len(commits(server)) == after_first  # no new snapshot
    assert second["execution"]["results"] == first["execution"]["results"]
    assert not (server.vault / SOURCE_A).exists()
    assert (server.vault / SOURCE_B).is_file()  # the second request's tick did not delete it


def test_simultaneous_executions_delete_one_snapshot_and_agree_on_what_happened(
    start_serve, fake_model
):
    """The idempotency key is written *after* the `delete` call, so two clicks can race it.

    If they did, each would read "no execution yet", both would reach the tool, and the vault would
    end up with two snapshots: one note deleted by the call the record credits with `未选`, and the
    outcome note describing only the loser's tick. The property is therefore not "the second click
    is a read" (that is the sequential case, pinned above) but "**all** concurrent clicks collapse
    into one execution": exactly one commit, one `executed: true`, and a record that agrees with the
    disk.

    Two ticks with *disjoint* paths and *distinct* absorbers on purpose, in their own vault with no
    note linking to both: they share no file for the Core operation guard ("file is being modified
    by active operation") to refuse, which is what made this a real hole rather than a cosmetic one.
    A vault where both deletions rewrite one shared note would only prove the older guard.
    """
    absorbed_a = f"{FOLDER}吸收甲的笔记.md"
    absorbed_b = f"{FOLDER}吸收乙的笔记.md"
    report = {
        "created": [
            {"path": absorbed_a, "sources": [SOURCE_A]},
            {"path": absorbed_b, "sources": [SOURCE_B]},
        ],
        "modified": [],
        "deletions": [
            {"path": SOURCE_A, "absorbed_by": absorbed_a, "reason": "已并入"},
            {"path": SOURCE_B, "absorbed_by": absorbed_b, "reason": "已并入"},
        ],
    }
    fake_model.script = [reply("整理好了。\n\n" + report_block(report))]
    server = start_deleting(
        start_serve,
        fake_model,
        files={
            SOURCE_A: "---\ntags: [结论, 甲]\n---\n\n# 甲\n\n## 结论\n\n甲的结论。\n",
            SOURCE_B: "---\ntags: [结论, 乙]\n---\n\n# 乙\n\n## 结论\n\n乙的结论。\n",
            absorbed_a: "# 吸收甲\n\n甲的结论已成篇。\n",
            absorbed_b: "# 吸收乙\n\n乙的结论已成篇。\n",
        },
    )
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        accepted = submit(http, entry="paths", paths=[SOURCE_A, SOURCE_B])
        wait_plugin_job(http, accepted["id"])
        before_execute = len(commits(server))

        def tick(path):
            with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as client:
                return client.post(
                    "/v1/plugins/gardener/delete",
                    json={"job": accepted["id"], "selected": [path]},
                )

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(tick, [SOURCE_A, SOURCE_B]))
        listed = http.get("/v1/plugins/gardener/job", params={"id": accepted["id"]}).json()["job"]

    assert [response.status_code for response in responses] == [200, 200], [
        response.text for response in responses
    ]
    # One of the two requests performed the execution; the other found it done and answered from it.
    answered = [response.json() for response in responses]
    assert sorted(item["executed"] for item in answered) == [False, True], answered
    # Exactly one snapshot covers both calls, so one `undo` is still the whole story.
    assert len(commits(server)) == before_execute + 1

    # And the record tells the truth about the disk: whatever it says was deleted is gone, and
    # whatever it says was not ticked is still there. This is the assertion the race broke.
    outcomes = {row["path"]: row["outcome"] for row in listed["report"]["deletions"]}
    assert outcomes[SOURCE_A] in ("已删除", "未选")
    for path, outcome in outcomes.items():
        assert (server.vault / path).is_file() is (outcome == "未选"), (path, outcome)


def test_an_invalid_report_keeps_the_job_succeeded_and_offers_no_suggestion(
    start_serve, fake_model
):
    """A report that cannot be parsed is not a failed job, and never a guessed deletion list: the
    structured result stays empty, so the page can only show the raw answer and the sentence."""
    fake_model.script = [reply("整理好了，但忘了附报告。")]
    server = start_deleting(start_serve, fake_model)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        accepted = submit(http, entry="paths", paths=[SOURCE_A, SOURCE_B])
        record = wait_plugin_job(http, accepted["id"])
        # The route refuses to execute against an unusable report, with the spec's own sentence.
        refusal = http.post(
            "/v1/plugins/gardener/delete",
            json={"job": accepted["id"], "selected": [SOURCE_A]},
        )
        base = http.get(f"/v1/jobs/{accepted['id']}").json()

    assert record["status"] == "succeeded"
    assert record["report"] is None and record["report_is_valid"] is False
    assert record["execution"] is None
    assert base["result"] is None
    assert refusal.status_code == 400
    assert refusal.json()["error"] == "报告格式无效，删除建议不可执行"
    assert (server.vault / SOURCE_A).is_file()


def test_suggestions_the_vault_refuses_are_dropped_at_parse_time(start_serve, fake_model):
    """Three refusals, one answer: a suggestion naming a missing note, a note under the readonly
    prefix, or an AI-excluded note never reaches the page - silently, because there is nothing for
    the user to resolve. The suggestions the vault does allow survive untouched."""
    report = {
        "created": [{"path": MATURE, "sources": [SOURCE_A, SOURCE_B]}],
        "modified": [],
        "deletions": [
            {"path": SOURCE_A, "absorbed_by": MATURE, "reason": "已被吸收"},
            {"path": "笔记/根本不存在.md", "absorbed_by": MATURE, "reason": "不存在"},
            {"path": READONLY_NOTE, "absorbed_by": MATURE, "reason": "只读目录"},
            {"path": EXCLUDED_NOTE, "absorbed_by": MATURE, "reason": "ai_exclude 目录"},
            {"path": EXCLUDED_FLAG_NOTE, "absorbed_by": MATURE, "reason": "ark_ai: false"},
        ],
    }
    fake_model.script = [reply("整理好了。\n\n" + report_block(report))]
    server = start_deleting(start_serve, fake_model)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        accepted = submit(http, entry="paths", paths=[SOURCE_A, SOURCE_B])
        record = wait_plugin_job(http, accepted["id"])
        # Forcing one of the dropped paths is refused too: the page is not the only guard.
        forced = http.post(
            "/v1/plugins/gardener/delete", json={"job": accepted["id"], "selected": [READONLY_NOTE]}
        )

    assert [row["path"] for row in record["report"]["deletions"]] == [SOURCE_A]
    assert record["report_is_valid"] is True
    assert forced.status_code == 400
    # The report's other arrays are untouched: the run still says what it wrote.
    assert record["report"]["created"] == [{"path": MATURE, "sources": [SOURCE_A, SOURCE_B]}]
    # And the unfiltered text is only ever the model's own answer, never a place a reader trusts.
    assert READONLY_NOTE in record["result_text"]


def test_the_deletion_commit_is_one_undo_away_and_appears_in_the_history_page(
    start_serve, fake_model
):
    """删除快照的提交信息能在历史页看到: the history page lists the plugin operation that carried
    the deletion, attributed to `plugin:gardener`, and one `undo` restores every deleted byte."""
    fake_model.script = [reply("整理好了。\n\n" + report_block(DELETE_REPORT))]
    server = start_deleting(start_serve, fake_model)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        accepted = submit(http, entry="paths", paths=[SOURCE_A, SOURCE_B])
        wait_plugin_job(http, accepted["id"])
        before_undo = content_of(server, [SOURCE_A, SOURCE_B, LINKER])
        snapshot = head_commit(server)  # the整理 run's own commit, before any deletion
        execute(http, accepted["id"], [SOURCE_A, SOURCE_B])
        deletion_commit = head_commit(server)
        listed = history_rows(server)

    assert not (server.vault / SOURCE_A).exists()
    assert not (server.vault / SOURCE_B).exists()

    # The page lists it: the newest row is the deletion snapshot, attributed to the plugin, and
    # the commit it names is the one HEAD now is.
    assert listed[0].startswith(deletion_commit[:8]), listed[:3]
    assert "ark(plugin:gardener)" in listed[0], listed[0]
    assert "delete" in commit_message(server, deletion_commit)

    # One `undo` of that one commit puts the notes and the re-pointed link back.
    from test_operation_isolation_serve import mcp

    mcp(server, "undo", {"commit": deletion_commit})
    assert content_of(server, [SOURCE_A, SOURCE_B, LINKER]) == before_undo
    assert snapshot != deletion_commit  # the整理 run's snapshot is separate, still in history


# ------------------------------------------------------------------ ticket 06: plan, and confirm

#: The vault ticket 06 plans over. Three directories and two tags give the plan prompt real
#: metadata to carry (titles, directories, tags), and the two excluded notes are what the
#: visibility rule has to keep out of every cluster: one under `[core] ai_exclude`, one whose own
#: frontmatter says `ark_ai: false`.
PLAN_NOTES = f"{NOTES}/甲.md"
PLAN_OTHER = f"{NOTES}/乙.md"
PLAN_LOOSE = "学习/丙.md"
PRIVATE_DIR = "私人/日记.md"
PRIVATE_NOTE = f"{NOTES}/私密.md"

PLAN_VAULT_FILES = {
    **VAULT_FILES,
    PLAN_LOOSE: "---\ntags: [结论, 学习]\n---\n\n# 丙\n\n## 结论\n\n丙的结论。\n",
    PRIVATE_DIR: "# 日记\n\n## 今天\n\n一行只给自己看的话。\n",
    PRIVATE_NOTE: "---\nark_ai: false\n---\n\n# 私密\n\n## 秘密\n\n这篇不给 AI 看。\n",
}

#: The two clusters a vault plan answers with. The first names the two visible sources, the second
#: names the loose note - so a check for "the clusters render with name/description/notes" has two
#: rows to compare rather than one.
PLAN_CLUSTERS = [
    {"name": "甲乙两篇的实证结论",
     "description": "两篇都在同一周记了结论，可以合成一篇带出处的实证综述。",
     "notes": [PLAN_NOTES, PLAN_OTHER]},
    {"name": "学习笔记的整理",
     "description": "单独一篇学习记录，够独立成文。",
     "notes": [PLAN_LOOSE]},
]

#: What an *excluded* note would look like in a plan answer: the model saw neither, so a cluster
#: naming one can only have invented it - which is exactly the case the parse step must drop.
SMUGGLED_CLUSTERS = [
    {"name": "混进来的私密内容",
     "description": "这一簇点名了被 AI 排除的笔记。",
     "notes": [PRIVATE_DIR, PRIVATE_NOTE, PLAN_NOTES]},
]

#: An answer whose *every* cluster names only hidden notes: nothing survives the parse, so the
#: plan is unusable rather than merely trimmed.
HIDDEN_ONLY_CLUSTERS = [
    {"name": "只有私密内容", "description": "整簇都是被排除的笔记。",
     "notes": [PRIVATE_DIR, PRIVATE_NOTE]},
]


#: The notes a plan may see, spelled out so the prompt's candidate list can be asserted against
#: something: the two ticket-04 sources, the loose note, the merge target, and the template
#: vault's own `note.md`. The two excluded notes are deliberately absent.
PLAN_VISIBLE = {SOURCE_A, SOURCE_B, PLAN_LOOSE, TARGET, "note.md"}


def start_planner(start_serve, fake_model, *, daily: int = 1000000, files=None):
    """The plan tests' vault: the ticket-04 files plus the module's own, `ai_exclude` configured.

    `[core] ai_exclude = ["私人"]` is added to the shared toml, and `tool_disclosure_threshold`
    stays pinned high for the *metadata-only* assertion: below the threshold every group would be
    mounted anyway, but a hidden Core group would make "no body-reading tool was offered" true for
    a progressive-disclosure reason instead of the job's own tool filter.

    The key is prepended, not given its own `[core]` header: `start_serve` already emits
    `[core]` with the listen address, and TOML refuses a second declaration of the same table.

    `files` replaces the vault's notes outright, for the scenarios whose *titles* are the input.
    """
    toml = 'ai_exclude = ["私人"]\n' + gardener_toml(fake_model.api_base, daily=daily)
    return start_serve(
        toml=toml, env=ENV, files=PLAN_VAULT_FILES if files is None else files, seed_commit=True
    )


def test_the_topic_box_submits_a_plan_job_whose_answer_becomes_one_cluster(
    start_serve, fake_model
):
    """The topic entry is a `plan` job with `scope: topic` and the text the user typed.

    The answer is one cluster - the topic scope's whole contract - and the record's `result` is
    the parsed clusters rather than a report, so the same record shape serves both job kinds.
    """
    one = [{"name": "关于 Agent 记忆的资料",
            "description": "库里就是这几篇，够写一篇。",
            "notes": [PLAN_NOTES, PLAN_OTHER]}]
    fake_model.script = [reply("库里有三篇相关的。\n\n" + plan_block(one))]
    server = start_planner(start_serve, fake_model)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        accepted = submit_plan(http, scope="topic", text="结合库内笔记写一份记忆方向的学习计划")
        record = wait_plugin_job(http, accepted["id"])
        listed = http.get("/v1/plugins/gardener/jobs").json()["jobs"]

    assert accepted["scope"] == "topic" and accepted["text"] == "结合库内笔记写一份记忆方向的学习计划"
    # The job list the page renders from: one plan row, and it is the job just submitted.
    assert [(row["id"], row["kind"]) for row in listed] == [(accepted["id"], "plan")]
    assert record["kind"] == "plan"
    assert record["scope"] == "topic"
    assert record["text"] == "结合库内笔记写一份记忆方向的学习计划"
    assert record["clusters"] == one
    assert record["plan_is_valid"] is True
    assert record["report"] is None and record["report_is_valid"] is False
    # The candidate snapshot the prompt carried, and the parse filtered against: every visible
    # note, and neither excluded one.
    assert record["candidate_count"] == len(PLAN_VISIBLE)
    assert record["candidate_count"] == accepted["candidate_count"]
    # The Skill regulated the run through its own slash line, not through the synthesise one.
    system_text = str(fake_model.requests[0]["messages"][0].get("content") or "")
    assert "# 知识园丁：只读元数据，规划主题簇" in system_text
    assert "## 只读元数据，不读正文" in system_text


def test_a_topic_plan_answers_with_exactly_one_cluster(start_serve, fake_model):
    """The spec pins one cluster for a topic plan: a model that answers three is cut to the first,
    because the page's whole topic path assumes one confirm button."""
    three = [
        {"name": f"簇 {n}", "description": f"第 {n} 簇。", "notes": [PLAN_NOTES]}
        for n in (1, 2, 3)
    ]
    fake_model.script = [reply("给了三簇。\n\n" + plan_block(three))]
    server = start_planner(start_serve, fake_model)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        accepted = submit_plan(http, scope="topic", text="整理一下")
        record = wait_plugin_job(http, accepted["id"])

    assert [cluster["name"] for cluster in record["clusters"]] == ["簇 1"]
    assert record["plan_is_valid"] is True


def test_a_vault_plan_is_offered_metadata_tools_and_nothing_else(start_serve, fake_model):
    """The spec's hard rule, proved on the wire twice over.

    (1) The tool table: a vault plan is offered exactly Core's two metadata tools plus `ark_plan`.
    It is *not* offered `read`, `search`, `recall`, `links`, `history`, any write, any
    memory/checkpoint tool, this process's annotation pair, or either mount tool - that is the
    job's `allow_tools`, applied where the schemas are assembled.

    (2) The calls: the fake model is scripted to make a metadata call and then answer, and the
    transcript of its *second* request shows exactly one tool call, to `outline`. A body-reading
    call would appear there as a `read`/`search` call, so the assertion is about what the model
    did, not about what it was told.

    The offered-set assertion is also the drift pin, but note *how* it now pins: the plan names a
    three-name allow-list, so the set cannot grow at all - a Core tool added later cannot join this
    table, which is the structural half of what `test_a_note_title_carrying_a_disclosure_keyword_
    does_not_widen_a_plan` proves against a live pre-mount signal.
    """
    fake_model.script = [
        tool_call("mcp__ark-core__outline", "o1", path=PLAN_NOTES),
        reply("规划好了。\n\n" + plan_block(PLAN_CLUSTERS)),
    ]
    server = start_planner(start_serve, fake_model)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        accepted = submit_plan(http, scope="vault")
        wait_plan = accepted["id"]
        wait_until(
            lambda: len(fake_model.requests) >= 2,
            "the plan job to make its second model call",
        )
        record = wait_plugin_job(http, wait_plan)

    first = offered(fake_model.requests[0])
    metadata = {f"mcp__ark-core__{name}" for name in ("query_notes", "outline")}
    # `ark_plan` is the working-checklist tool: it touches no vault data, so it stays. The two
    # *mount* tools do not: `ark_enable_toolset` / `ark_load_skill` could each widen this table to
    # a group the allow-list never named (see `test_a_plan_cannot_mount_a_group_it_was_not_allowed`).
    meta_tools = {"ark_plan"}
    assert first == metadata | meta_tools, sorted(first)
    assert not [name for name in first if "gardener" in name.casefold()]

    # The model's own calls: the outline it was scripted to make, and never a body read.
    made = [name for request in fake_model.requests for name in tool_calls_made(request)]
    assert made == ["mcp__ark-core__outline"]
    for forbidden in ("mcp__ark-core__read", "mcp__ark-core__search", "mcp__ark-core__links"):
        assert forbidden not in made

    # What `outline` answered is a heading list, not a body: the receipt names the sections only.
    receipts = tool_messages(fake_model.requests[-1])
    assert len(receipts) == 1
    assert "headings" in receipts[0] and "content_hash" in receipts[0]
    assert "甲的第一条结论" not in receipts[0]

    assert record["scope"] == "vault" and record["text"] is None
    assert record["clusters"] == PLAN_CLUSTERS
    # A plan writes nothing: its whole run is metadata, so there is no snapshot to undo.
    assert record["commit"] is None


def test_a_plan_cannot_mount_a_group_it_was_not_allowed(start_serve, fake_model):
    """A *group* is the unit progressive disclosure mounts, so an allow-list has to beat mounting.

    `ark_enable_toolset` (and a Skill's `ark_toolsets`) mount a whole group, and a group is free to
    hold a tool the submitter never heard of. The regression this pins was live: a plan that asked
    for `annotations` got `ark_annotations_list` on its next step, and that tool quotes a note's
    text back as 原文 - a body read that never passed through `read`.

    Two halves, because the fix has two: the mount tools are not on the allow-list, so they are
    absent from the table; and `Agent._withheld` refuses any group whose every tool the policy
    refuses, so the call - made anyway, by name - mounts nothing. Asserting both means the
    guarantee survives a future Core tool that this file's list does not name.
    """
    fake_model.script = [
        tool_call("ark_enable_toolset", "e1", groups=["annotations"]),
        reply("规划好了。\n\n" + plan_block(PLAN_CLUSTERS)),
    ]
    server = start_planner(start_serve, fake_model)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        accepted = submit_plan(http, scope="vault")
        wait_until(lambda: len(fake_model.requests) >= 2,
                   "the plan job to make its second model call")
        record = wait_plugin_job(http, accepted["id"])

    # Neither mount tool is offered in the first place.
    first = offered(fake_model.requests[0])
    assert "ark_enable_toolset" not in first and "ark_load_skill" not in first
    # And the call, made anyway by name, was refused rather than honoured: no group appeared.
    assert "ark_enable_toolset" in tool_calls_made(fake_model.requests[-1])
    after = offered(fake_model.requests[-1])
    assert not [name for name in after if "annotation" in name.casefold()], sorted(after)
    assert after == {f"mcp__ark-core__{name}" for name in ("query_notes", "outline")} | {"ark_plan"}

    receipts = [text for text in tool_messages(fake_model.requests[-1]) if "不可用" in text]
    assert receipts, "the refused mount left no explanation for the model"
    assert record["clusters"] == PLAN_CLUSTERS


#: The note the exploit needs: a *title* carrying the annotations group's declared keyword `批注`,
#: so the plan prompt's own candidate list (path | title | directory | tags) hands the pre-mount
#: signal the word. Nothing else about the vault is unusual.
EXPLOIT_TITLE = "笔记/批注写法整理.md"

#: The exploit's proof text: the annotations tool quotes a note's body back as `原文：「…」`, so the
#: sentence a metadata-only plan must never reach is precisely a sentence an annotation carries.
EXPLOIT_BODY = "批注里被引用的正文"

EXPLOIT_FILES = {
    PLAN_NOTES: PLAN_VAULT_FILES[PLAN_NOTES],
    PLAN_OTHER: PLAN_VAULT_FILES[PLAN_OTHER],
    EXPLOIT_TITLE: f"# 批注写法整理\n\n## 结论\n\n{EXPLOIT_BODY}\n",
}


def test_a_note_title_carrying_a_disclosure_keyword_does_not_widen_a_plan(
    start_serve, fake_model
):
    """The plan's tool table is an *allow-list*, proved against the pre-mount signal.

    This is the exploit as it was actually run, and it defeated the denylist twice over:

    (1) `annotations` declares `keywords: ("批注", "改稿", "revise")` and `on_demand: true`, and a
    plan's prompt carries every candidate's *title*. So a vault holding a note titled
    `笔记/批注写法整理.md` put 批注 into the prompt, `_premount_from_signals` called
    `disclosure.activate_for(...)` for it, and the group mounted - even though `_withheld` would
    have refused it, because that method was only consulted on `_activate`'s path.

    (2) It would not have refused it anyway: `ark_annotations_list` is a `read` and
    `ark_annotations_resolve` a `vault_write`, so a denylist shaped like `job_tool_policy` (no
    `external_write`, minus these names) allows both, and `PLAN_EXCLUDE_TOOLS` never named them.

    A deny-list cannot anticipate a group a keyword or a Skill mounts, so the plan's constraint is
    now "these tools and no others": `allow_tools` names the two Core metadata tools and the one
    meta tool, and every other name - published or not, named or not - is refused at all three
    enforcement points. The assertion is on the *offered* table of the first request, which is
    what the model reads before anything else can happen.
    """
    fake_model.script = [reply("规划好了。\n\n" + plan_block(PLAN_CLUSTERS))]
    server = start_planner(start_serve, fake_model, files=EXPLOIT_FILES)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        accepted = submit_plan(http, scope="vault")
        wait_until(lambda: plugin_job(http, accepted["id"])["plan_is_valid"],
                   "the vault plan's clusters to land")

    first = offered(fake_model.requests[0])
    # The title really did reach the prompt: the signal had its chance to fire.
    assert EXPLOIT_TITLE in streamed(fake_model.requests[0])
    # And the table is still exactly the allow-list: no annotation tool, nothing else.
    assert first == {
        "mcp__ark-core__query_notes", "mcp__ark-core__outline", "ark_plan"
    }, sorted(first)
    assert not [name for name in first if "annotation" in name.casefold()], sorted(first)
    # The body an annotation would have quoted back never reached the model.
    assert EXPLOIT_BODY not in streamed(fake_model.requests[-1])


def test_a_group_whose_every_tool_is_denied_is_never_mounted(start_serve, fake_model):
    """`Agent._withheld`, the engine-side half, with no job and no vault needed.

    A Skill that declares `annotations` would otherwise mount it for a run whose policy refuses
    both of its tools - the `ark_load_skill` widening path. The run must keep its table and treat
    the group as unmountable, so a future tool inside a denied group cannot be reached by asking
    for its group rather than for its name.

    `_withheld` reads exactly three things (the policy, the registry, the trusted contracts), so
    this stands them up directly instead of booting an agent: the assertion is about the decision,
    not about how an `Agent` is constructed.
    """
    from types import SimpleNamespace

    from ark_agent import annotations_tools
    from ark_agent.agent import Agent, _local_refs
    from ark_agent.jobs import job_tool_policy
    from ark_agent.toolsets import ToolDisclosure, read_published
    from ark_core import contract

    # `_local_refs` is the exact adapter the agent itself uses for this process's publications.
    refs = read_published(_local_refs(annotations_tools.published()), prefix="")
    disclosure = ToolDisclosure()
    disclosure.register(refs)
    deny = job_tool_policy(("read", "search", "recall", "ark_annotations_list",
                            "ark_annotations_resolve"))
    held = SimpleNamespace(
        tool_allow=deny,
        disclosure=disclosure,
        _contract_meta=lambda name: {"ark": {"side_effect": contract.READ,
                                             "group": annotations_tools.GROUP}},
        # `_withheld` asks the policy through `_allowed`; on a namespace the bound method has to
        # be spelled out, since there is no instance to bind `self` to.
        _allowed=lambda name, meta: deny(name, meta),
    )
    # Every tool of the group is refused, so the group is withheld...
    assert Agent._withheld(held, annotations_tools.GROUP)
    # ...and `core` never is: it is always mounted, its withheld members dropped individually.
    assert not Agent._withheld(held, contract.CORE)
    # A run with no policy withholds nothing, so ordinary agents are untouched.
    assert not Agent._withheld(SimpleNamespace(tool_allow=None), annotations_tools.GROUP)

    # The same answer from an allow-list that never names the group - and this is the shape a
    # plan job uses, so the guarantee cannot depend on somebody remembering to write the tool
    # names down: a group nobody allowed is withheld just as a group everybody denied is.
    allow = job_tool_policy(allow_tools=("query_notes", "outline", "ark_plan"))
    limiting = SimpleNamespace(
        tool_allow=allow,
        disclosure=disclosure,
        _contract_meta=held._contract_meta,
        _allowed=lambda name, meta: allow(name, meta),
    )
    assert Agent._withheld(limiting, annotations_tools.GROUP)
    # And the allow-list admits what it names, through `_mount_groups` - the one place a group is
    # ever mounted, whichever path asked for it.
    assert not Agent._withheld(
        SimpleNamespace(tool_allow=allow, disclosure=disclosure,
                        _contract_meta=held._contract_meta,
                        _allowed=lambda name, meta: allow(name, meta)),
        contract.CORE,
    )


def test_the_plan_prompt_carries_metadata_and_never_a_note_body(start_serve, fake_model):
    """The prompt is the material the plan reasons over, so it must be metadata too.

    The candidate list carries each path, title, directory and tags - and no body line. The check
    is on the sentences only the bodies contain, so it fails if the prompt ever starts quoting
    text (which would make the tool-table exclusion pointless: the model would already have it).
    """
    fake_model.script = [reply("看完了。\n\n" + plan_block(PLAN_CLUSTERS))]
    server = start_planner(start_serve, fake_model)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=90) as http:
        accepted = submit_plan(http, scope="vault")
        wait_until(lambda: plugin_job(http, accepted["id"])["clusters"],
                   "the vault plan's clusters to land")

    prompt = streamed(fake_model.requests[0])
    # Metadata that is present: paths, titles, directories, tags.
    assert PLAN_NOTES in prompt and "## 结论" not in prompt
    assert "甲 | 笔记" in prompt  # path | title | directory
    assert "#结论" in prompt
    # Body text that must not be: the note's own conclusion sentences.
    for body_text in ("甲的第一条结论", "乙的第一条结论", "丙的结论", "一行只给自己看的话"):
        assert body_text not in prompt
    # And the candidate list is the visible set only: neither excluded note is named anywhere in
    # the prompt, so there is nothing for the model to group them into.
    for hidden in (PRIVATE_DIR, PRIVATE_NOTE, "私人/", "私密"):
        assert hidden not in prompt


def test_confirming_one_cluster_submits_a_synthesize_with_only_the_checked_paths(
    start_serve, fake_model
):
    """The candidate list's whole point: the user's ticks decide the job's sources.

    The request carries the cluster's notes, the topic text and the checked paths; the job's
    `input.sources` is exactly the checked ones - an unchecked sibling is not in it, and neither
    is a path the user never had.
    """
    fake_model.script = [
        reply("规划好了。\n\n" + plan_block(PLAN_CLUSTERS)),
        tool_call("mcp__ark-core__write", "w1", path=MATURE, content=MATURE_NOTE, mode="create"),
        reply("整理好了。\n\n" + report_block(REPORT)),
    ]
    server = start_planner(start_serve, fake_model)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=120) as http:
        planned = submit_plan(http, scope="topic", text="把这两篇整理一下")
        wait_until(lambda: plugin_job(http, planned["id"])["clusters"],
                   "the topic plan's cluster to land")
        first = plugin_job(http, planned["id"])["clusters"][0]
        # The user unticks the second note and adds none: the confirmed list is a strict subset.
        body = {"cluster": first["name"], "text": "把这两篇整理一下", "paths": [first["notes"][0]]}
        accepted = confirm(http, **body)
        record = wait_plugin_job(http, accepted["id"])

    assert accepted["cluster"] == first["name"]
    assert [source["path"] for source in accepted["sources"]] == [first["notes"][0]]
    assert record["kind"] == "synthesize"
    assert record["entry"] == "paths"
    assert [source["path"] for source in record["sources"]] == [first["notes"][0]]
    assert first["notes"][1] not in [source["path"] for source in record["sources"]]
    # The topic text and the cluster name reached the prompt, so the mature note is written for
    # this topic rather than for "some material".
    prompt = streamed(fake_model.requests[-1])
    assert "把这两篇整理一下" in prompt and first["name"] in prompt
    assert record["report_is_valid"] is True


def test_confirming_two_clusters_submits_two_independent_jobs(start_serve, fake_model):
    """Several confirmed clusters are several runs: one `synthesize` each, with their own sources.

    The spec's "每个确认的簇各自提交一个 synthesize 作业" - so the assertion is on the job list
    showing one more synthesise per confirmation, and on each record's sources belonging to the
    cluster it was confirmed from.
    """
    second_report = {
        "created": [{"path": f"{FOLDER}学习笔记的整理.md", "sources": [PLAN_LOOSE]}],
        "modified": [], "deletions": [],
    }
    fake_model.script = [
        reply("规划好了。\n\n" + plan_block(PLAN_CLUSTERS)),
        reply("写第一篇。\n\n" + report_block(REPORT)),
        reply("写第二篇。\n\n" + report_block(second_report)),
    ]
    server = start_planner(start_serve, fake_model)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=120) as http:
        planned = submit_plan(http, scope="vault")
        wait_until(lambda: len(plugin_job(http, planned["id"])["clusters"]) == 2,
                   "the vault plan's two clusters to land")
        clusters = plugin_job(http, planned["id"])["clusters"]
        ids = [
            confirm(http, cluster=cluster["name"], paths=cluster["notes"])["id"]
            for cluster in clusters
        ]
        records = [wait_plugin_job(http, job_id) for job_id in ids]
        listed = http.get("/v1/plugins/gardener/jobs").json()["jobs"]

    assert [record["kind"] for record in records] == ["synthesize", "synthesize"]
    assert [[source["path"] for source in record["sources"]] for record in records] == [
        cluster["notes"] for cluster in clusters
    ]
    assert records[0]["report"]["created"][0]["path"] == MATURE
    assert records[1]["report"]["created"][0]["path"] == f"{FOLDER}学习笔记的整理.md"
    # Two confirmations, two new jobs: the plan plus these two, and nothing merged.
    assert len({record["id"] for record in records}) == 2
    assert sorted(row["id"] for row in listed) == sorted([planned["id"], *ids])


def test_a_cluster_may_only_be_confirmed_with_notes_the_ai_may_see(start_serve, fake_model):
    """The confirm route re-resolves every path, so a hand-edited request cannot smuggle one in.

    The plan's parse step already drops a hidden path from the answer; this is the other direction
    - the user (or the page) naming one directly - and the same rule has to hold, because the
    `synthesize` job's sources are read for real.
    """
    server = start_planner(start_serve, fake_model)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        for path in (PRIVATE_DIR, PRIVATE_NOTE):
            refused = http.post("/v1/plugins/gardener/confirm",
                                json={"cluster": "混进来的", "paths": [path]})
            assert refused.status_code == 400, (path, refused.text)
            assert "AI 排除" in refused.json()["error"]

    assert not job_ids(server.vault / ".ark" / "jobs")


def test_a_plan_naming_an_excluded_note_keeps_only_the_visible_candidates(
    start_serve, fake_model
):
    """`解析时再过滤一次`: the model cannot reintroduce a hidden note by writing its path.

    One cluster names both excluded notes plus a visible one. The parse keeps the cluster (the
    visible candidate is real work) but drops the two the AI may not see, so neither the record's
    `clusters` nor the stored `result` carries one. A cluster left with nothing is dropped
    entirely - which is what the second scripted answer shows: every cluster names only hidden
    notes, so the plan is unusable and the page sees raw text with no confirm path.
    """
    mixed = [
        {"name": "混进来的私密内容", "description": "点名了被排除的笔记。",
         "notes": [PRIVATE_DIR, PRIVATE_NOTE, PLAN_NOTES]},
        {"name": "另一簇", "description": "只有可见的那一篇。", "notes": [PLAN_OTHER]},
    ]
    fake_model.script = [
        reply("看完了。\n\n" + plan_block(mixed)),
        reply("只有私密内容。\n\n" + plan_block(HIDDEN_ONLY_CLUSTERS)),
    ]
    server = start_planner(start_serve, fake_model)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=120) as http:
        accepted = submit_plan(http, scope="vault")
        record = wait_plugin_job(http, accepted["id"])
        hidden_only = submit_plan(http, scope="vault")
        unusable = wait_plugin_job(http, hidden_only["id"])

    assert [cluster["notes"] for cluster in record["clusters"]] == [[PLAN_NOTES], [PLAN_OTHER]]
    # The clusters and the stored `result` exclude them; only the model's own raw answer may still
    # mention them, because the page shows that text verbatim when a plan is unusable.
    assert PRIVATE_DIR not in json.dumps(record["clusters"], ensure_ascii=False)
    assert PRIVATE_NOTE not in json.dumps(record["clusters"], ensure_ascii=False)
    stored = json.loads(
        (server.vault / ".ark" / "jobs" / f"{record['id']}.json").read_text(encoding="utf-8")
    )
    assert stored["result"] == {"clusters": record["clusters"]}
    assert PRIVATE_DIR not in json.dumps(stored["result"], ensure_ascii=False)
    # Nothing visible survived, so the whole answer is unusable: raw text, no clusters.
    assert unusable["clusters"] == []
    assert unusable["plan_is_valid"] is False
    assert "只有私密内容" in unusable["result_text"]
    # The one thing the page must not do with that raw text is act on it: no cluster, no paths.
    assert PRIVATE_DIR not in json.dumps(unusable["clusters"], ensure_ascii=False)


def test_a_malformed_plan_is_not_a_plan_and_keeps_the_raw_answer(start_serve, fake_model):
    """A fence that is not JSON, a missing `clusters` key, and a cluster with the wrong fields are
    all refused - the job still succeeds, `result` stays empty, and the page can show the text."""
    fake_model.script = [
        reply("第一版。\n\n```gardener-plan\nnot json at all\n```\n"),
        reply("第二版。\n\n```gardener-plan\n" + json.dumps({"topics": []}) + "\n```\n"),
        reply("第三版。\n\n```gardener-plan\n" + json.dumps(
            {"clusters": [{"name": "只有名字"}]}, ensure_ascii=False) + "\n```\n"),
    ]
    server = start_planner(start_serve, fake_model)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=120) as http:
        broken = wait_plugin_job(http, submit_plan(http, scope="vault")["id"])
        wrong_key = wait_plugin_job(http, submit_plan(http, scope="vault")["id"])
        wrong_fields = wait_plugin_job(http, submit_plan(http, scope="vault")["id"])

    for record in (broken, wrong_key, wrong_fields):
        assert record["status"] == "succeeded"
        assert record["clusters"] == []
        assert record["plan_is_valid"] is False
    assert broken["result_text"].startswith("第一版。")
    assert wrong_fields["result_text"].startswith("第三版。")
    # The record's own `result` is empty too, so nothing downstream can read a partial plan.
    for record in (broken, wrong_key, wrong_fields):
        assert json.loads(
            (server.vault / ".ark" / "jobs" / f"{record['id']}.json").read_text(encoding="utf-8")
        )["result"] is None


def test_a_confirmed_plan_and_a_confirmed_cluster_share_one_finish_parse(start_serve, fake_model):
    """Both job kinds are parsed by the one durable callback, and each keeps its own shape.

    The engine registers exactly one handler per plugin, so the callback has to read the record's
    `kind` and pick the fence. A plan's `result` is clusters; a synthesise's is a report - and the
    plan job's `result` must not be read as a (broken) report, nor the other way round.
    """
    fake_model.script = [
        reply("规划好了。\n\n" + plan_block(PLAN_CLUSTERS[:1])),
        reply("整理好了。\n\n" + report_block(REPORT)),
    ]
    server = start_planner(start_serve, fake_model)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=120) as http:
        planned = wait_plugin_job(http, submit_plan(http, scope="topic", text="整理")["id"])
        confirmed = wait_plugin_job(
            http, confirm(http, cluster="甲乙两篇的实证结论",
                          text="整理", paths=[PLAN_NOTES, PLAN_OTHER])["id"]
        )

    plan_stored = json.loads(
        (server.vault / ".ark" / "jobs" / f"{planned['id']}.json").read_text(encoding="utf-8")
    )
    report_stored = json.loads(
        (server.vault / ".ark" / "jobs" / f"{confirmed['id']}.json").read_text(encoding="utf-8")
    )
    assert plan_stored["result"] == {"clusters": PLAN_CLUSTERS[:1]}
    assert report_stored["result"] == REPORT


def test_the_plan_routes_refuse_what_they_cannot_do(start_serve, fake_model):
    """Every refusal is a 400 before a record exists: an unknown scope, a topic with no text, an
    empty confirmed list, and a cluster name that is blank."""
    server = start_planner(start_serve, fake_model)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        cases = {
            "unknown scope": ("/plan", {"scope": "everything"}),
            "empty topic": ("/plan", {"scope": "topic", "text": "   "}),
            "no cluster name": ("/confirm", {"paths": [PLAN_NOTES]}),
            "blank cluster name": ("/confirm", {"cluster": "  ", "paths": [PLAN_NOTES]}),
            "no paths": ("/confirm", {"cluster": "一簇"}),
            "missing path": ("/confirm", {"cluster": "一簇", "paths": ["没有/这篇.md"]}),
        }
        reasons = {}
        for name, (route, body) in cases.items():
            response = http.post(f"/v1/plugins/gardener{route}", json=body)
            assert response.status_code == 400, (name, response.status_code, response.text)
            reasons[name] = response.json()["error"]

    assert not job_ids(server.vault / ".ark" / "jobs")
    assert "没有/这篇.md" in reasons["missing path"]
    assert all(reasons.values())
