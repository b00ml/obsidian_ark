"""The gardener plugin through the real `ark serve`: three entries, one job, one report.

Ticket 04 (`04-gardener-material-entry`) is one seam: the user picks material in the workbench,
the plugin submits a `synthesize` job through `ctx.jobs`, the job's own model writes mature notes
under the configured folder, and the finish callback turns the Skill's trailing
`gardener-report` fence into the record's structured `result`.

Every observation here is public: the plugin catalog row, the plugin's own two routes, the job
record under `.ark/jobs/`, the vault files, the Git history, and the `tools` array the fake model
was actually offered. Nothing imports the gardener backend.

The gardener ships in `plugins/gardener/` with its Skill in `skills/gardener/`, so these tests
exercise the real ones - a scratch copy would prove nothing about what a user gets.
"""

import hashlib
import json
import subprocess
import time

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


def gardener_toml(api_base: str, *, daily: int = 1000000) -> str:
    """The vault config every test shares: one fake model, the gardener enabled.

    `tool_disclosure_threshold` is raised so every published group mounts on a bare surface.
    This is load-bearing for the ticket's "the job's tool table has no `delete`" assertion: a
    bare install already publishes past `DEFAULT_TOOL_DISCLOSURE_THRESHOLD` (30), so without
    this pin a group - Core included - could be absent from the model's `tools` array for a
    progressive-disclosure reason, and the test would pass while proving nothing about the job's
    own `exclude_tools` filter. The `test_toolsets_serve.py` `MOUNT_ALL` idiom, pinned here per
    `test_tasks_create_serve.py`'s same fix.
    """
    return (
        f'[model]\nchat = "openai/fake-chat"\nchat_api_base = "{api_base}"\n'
        f"\n[budget.agent]\nsession_tokens = 100000\ndaily_tokens = {daily}\n"
        "\n[agent]\ntool_disclosure_threshold = 1000\n"
        '\n[plugins]\nenabled = ["gardener"]\n'
    )


def start_gardener(start_serve, fake_model, *, daily: int = 1000000):
    return start_serve(
        toml=gardener_toml(fake_model.api_base, daily=daily),
        env=ENV,
        files=VAULT_FILES,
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
    return {path: (server.vault / path).read_bytes() for path in paths}


def streamed(request: dict) -> str:
    """Everything one model request carried, system message included (the Skill residency check)."""
    return "\n".join(str(message.get("content") or "") for message in request["messages"])


def job_ids(jobs_dir) -> list[str]:
    return sorted(path.stem for path in jobs_dir.glob("*.json"))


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
