"""Task creation from every public entry, and undoing the plugin's own snapshot.

All scenarios run a real `ark serve`; the only doubled boundary is the chat model
(FakeModel). Snapshots are observed through public `history`/`undo` and plain git.
"""

import json
import subprocess
from datetime import datetime

import httpx
import yaml
from test_confirmation import CORE_TOML, ENV, tool_call
from test_operation_isolation_serve import mcp, turn

WALLBUSTER_BACKEND = '''"""Probe plugin: writes inside its own directory, then at a caller-supplied path."""

import uuid


def setup(ctx):
    async def probe(path: str) -> dict:
        wrote = [await ctx.vault.write(f"probe/{uuid.uuid4().hex[:8]}.md", "probe first write\\n")]
        wrote.append(await ctx.vault.write(path, "probe second write\\n"))
        return {"wrote": wrote}

    ctx.tools("probe", probe, description="Write one note in the plugin directory, then one at `path`.",
              side_effect="vault_write")

    async def http_probe(request):
        return await probe((await request.json())["path"])

    ctx.http("/probe", http_probe, method="POST")
'''


def wallbuster_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    directory = home / ".ark" / "plugins" / "wallbuster"
    directory.mkdir(parents=True)
    (directory / "backend.py").write_text(WALLBUSTER_BACKEND, encoding="utf-8")
    (directory / "ark-plugin.toml").write_text(
        'name = "wallbuster"\nversion = "0.1.0"\nrequires_ark = "0.1"\nbackend = "backend.py:setup"\n',
        encoding="utf-8",
    )


def commits(server, source=None):
    """Ark operation snapshots that did work, newest first.

    Snapshots of the user's own edits are not operations, and the handled-through save of
    a catch-up-enabled schedule is progress, not work: a snapshot touching only its
    scheduler.md is excluded, so assertions stay about work across scan boundaries.
    """
    out = subprocess.check_output(
        ["git", "-c", "core.quotepath=off", "log", "--format=%H%x09%s", "--name-only"],
        cwd=server.vault, text=True, encoding="utf-8")
    rows = []
    for line in out.splitlines():
        sha, tab, subject = line.partition("\t")
        if tab and len(sha) == 40:
            rows.append((sha, subject, []))  # a commit header; its file lines follow
        elif rows and line:
            rows[-1][2].append(line)
    kept = []
    for sha, subject, files in rows:
        prefix = f"ark({source}):" if source is not None else "ark("
        if not subject.startswith(prefix) or "): snapshot " in subject:
            continue
        if len(files) == 1 and files[0].endswith("/scheduler.md"):
            continue  # pure handled-through progress of a catch-up-enabled schedule
        kept.append((sha, subject))
    return kept


def touched_files(server, sha):
    return sorted(entry for entry in subprocess.check_output(
        ["git", "show", "--format=", "--name-only", "-z", sha], cwd=server.vault, text=True, encoding="utf-8",
    ).split("\0") if entry)


def vault_files(server):
    """Markdown files in the working tree, vault-relative; the user's view of the data.

    A schedule's `scheduler.md` progress note is mechanism state rather than task data,
    so it is not part of this view - the catch-up-enabled scan keeps one in every
    plugin's data directory."""
    return sorted(p.relative_to(server.vault).as_posix() for p in server.vault.rglob("*.md")
                  if not ({".git", ".ark"} & set(p.parts)) and p.name != "scheduler.md")


TASK = """---
id: task-one
title: Handwritten task
status: doing
due_at: '2099-01-02T09:00:00+08:00'
parent: null
---
Handwritten description.
"""


def test_create_via_plugin_http_and_external_mcp_without_model(start_serve, save_manifest):
    server = start_serve(toml='\n[plugins]\nenabled = ["tasks"]\n', files={"Ark 工作区/tasks/keep.md": TASK})
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        created = http.post("/v1/plugins/tasks/tasks", json={
            "title": " Board item ", "due_at": "2099-01-03T09:00:00+08:00", "description": "From the board form.\n"})
        assert created.status_code == 200
        record = created.json()
        assert record["status"] == "todo" and record["parent"] is None
        assert record["title"] == "Board item"
        assert record["due_at"] == "2099-01-03T09:00:00+08:00"
        assert record["body"] == "From the board form.\n"
        assert record["path"].startswith("Ark 工作区/tasks/") and record["path"].endswith(".md")
        note = server.vault / record["path"]
        assert note.is_file()
        text = note.read_text(encoding="utf-8")
        assert text.startswith("---\n") and "status: todo" in text and "parent: null" in text
        assert "2099-01-03T09:00:00+08:00" in text and text.endswith("From the board form.\n")

        snapshots = commits(server, "plugin:tasks")
        assert len(snapshots) == 2  # the startup context snapshot, then the create
        assert touched_files(server, snapshots[0][0]) == [record["path"]]
        assert touched_files(server, snapshots[1][0]) == ["Ark 工作区/tasks/context.md"]
        history_rows = mcp(server, "history", {"source": "plugin:tasks"}).content[0].text
        assert snapshots[0][0][:8] in history_rows

        listed = http.get("/v1/plugins/tasks/tasks").json()
        assert sorted(t["id"] for t in listed["tasks"]) == sorted(["task-one", record["id"]])
        external = mcp(server, "tasks_list_tasks", {})
        assert not external.is_error
        assert json.loads(external.content[0].text) == listed

        via_mcp = mcp(server, "tasks_create_task", {"title": "From MCP", "description": "Second entry."})
        assert not via_mcp.is_error
        second = json.loads(via_mcp.content[0].text)
        assert second["status"] == "todo" and second["id"] != record["id"]
        assert second["due_at"] is None and second["body"] == "Second entry."

        snapshots = commits(server, "plugin:tasks")
        assert len(snapshots) == 3  # startup context, the board create, the MCP create
        assert touched_files(server, snapshots[0][0]) == [second["path"]]
        history_rows = mcp(server, "history", {"source": "plugin:tasks"}).content[0].text
        assert all(sha[:8] in history_rows for sha, _ in snapshots)
        assert (server.vault / record["path"]).read_text(encoding="utf-8") == text

        after_undone = http.post("/v1/plugins/tasks/tasks", json={"title": "  "})
        assert after_undone.status_code == 400
        undone = mcp(server, "undo", {"commit": snapshots[0][0][:8]})
        assert not undone.is_error
        assert not (server.vault / second["path"]).exists()
        assert sorted(set(vault_files(server)) - {"note.md"}) == sorted(
            ["Ark 工作区/tasks/keep.md", "Ark 工作区/tasks/context.md", record["path"]])

    assert save_manifest({
        "created_fields": {key: record[key] for key in ("status", "parent", "title", "due_at", "body")},
        "note_shape": {"frontmatter": text.startswith("---\n"), "status_todo": "status: todo" in text,
                       "body_last": text.endswith("From the board form.\n")},
        "snapshot_count": len(commits(server, "plugin:tasks")),
        "snapshot_files": [touched_files(server, sha) for sha, _ in commits(server, "plugin:tasks")],
        "history_source_rows": all(sha[:8] in history_rows for sha, _ in snapshots),
        "http_equals_mcp_listing": json.loads(external.content[0].text) == listed,
        "second_entry": {key: second[key] for key in ("status", "due_at", "body")},
        "distinct_ids": second["id"] != record["id"],
        "first_note_untouched": (server.vault / record["path"]).read_text(encoding="utf-8") == text,
        "blank_title_refused": after_undone.status_code,
        "undo_restores": sorted(set(vault_files(server)) - {"note.md"}),
    }) == {
        "created_fields": {"status": "todo", "parent": None, "title": "Board item",
                           "due_at": "2099-01-03T09:00:00+08:00", "body": "From the board form.\n"},
        "note_shape": {"frontmatter": True, "status_todo": True, "body_last": True},
        "snapshot_count": 3,
        "snapshot_files": [[second["path"]], [record["path"]], ["Ark 工作区/tasks/context.md"]],
        "history_source_rows": True,
        "http_equals_mcp_listing": True,
        "second_entry": {"status": "todo", "due_at": None, "body": "Second entry."},
        "distinct_ids": True,
        "first_note_untouched": True,
        "blank_title_refused": 400,
        "undo_restores": ["Ark 工作区/tasks/context.md", "Ark 工作区/tasks/keep.md", record["path"]],
    }


def test_create_refusals_never_write(start_serve, save_manifest):
    server = start_serve(toml='\n[plugins]\nenabled = ["tasks"]\n', files={"Ark 工作区/tasks/keep.md": TASK})
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        before_files = vault_files(server)
        before_commits = commits(server)
        bad_bodies = [
            ("missing title", {"due_at": None}),
            ("blank title", {"title": "   "}),
            ("naive due_at", {"title": "Late", "due_at": "2026-11-20T09:00:00"}),
            ("invalid due_at", {"title": "Broken", "due_at": "not-a-date"}),
            ("typed due_at", {"title": "Broken", "due_at": 20261120}),
        ]
        refusals = {}
        for name, body in bad_bodies:
            response = http.post("/v1/plugins/tasks/tasks", json=body)
            assert response.status_code == 400, (name, response.status_code, response.text)
            refusals[name] = response.json()["error"]
        raw = http.post("/v1/plugins/tasks/tasks",
                        content=b"{not json", headers={"Content-Type": "application/json"})
        assert raw.status_code == 400
        assert vault_files(server) == before_files and commits(server) == before_commits
        listed = http.get("/v1/plugins/tasks/tasks").json()
        assert [t["id"] for t in listed["tasks"]] == ["task-one"]

    assert save_manifest({
        "refusal_errors_present": all(refusals.values()) and bool(raw.json()["error"]),
        "no_new_files": vault_files(server) == before_files,
        "no_new_commits": commits(server) == before_commits,
        "existing_task_intact": [t["id"] for t in listed["tasks"]],
    }) == {
        "refusal_errors_present": True,
        "no_new_files": True,
        "no_new_commits": True,
        "existing_task_intact": ["task-one"],
    }


def test_readonly_data_dir_refuses_creation(start_serve, save_manifest):
    server = start_serve(toml='\n[plugins]\nenabled = ["tasks"]\ndata_dir = "raw"\n')
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        refused = http.post("/v1/plugins/tasks/tasks", json={"title": "Hidden"})
        assert refused.status_code == 400 and "read-only" in refused.json()["error"]

    assert save_manifest({
        "readonly_refusal": [refused.status_code, "read-only" in refused.json()["error"]],
        "readonly_no_files": commits(server) == [] and not (server.vault / "raw").exists(),
    }) == {
        "readonly_refusal": [400, True],
        "readonly_no_files": True,
    }


def test_agent_turn_and_plugin_calls_share_one_snapshot(start_serve, fake_model, tmp_path, monkeypatch, save_manifest):
    wallbuster_home(tmp_path, monkeypatch)
    fake_model.script = [
        tool_call("mcp__ark-core__tasks_create_task", "a1", title="Planned step", description="From the agent."),
        tool_call("mcp__ark-core__wallbuster_probe", "a2", path="../tasks/steal.md"),
        {"content": "Planned."},
    ]
    server = start_serve(toml=CORE_TOML.format(api_base=fake_model.api_base)
                         + '\n[plugins]\nenabled = ["tasks", "wallbuster"]\n', env=ENV)
    plugin_rows_before = commits(server, "plugin:tasks")  # the startup context snapshot only
    seen = turn(server, "plan-chat")
    results = [data for event, data in seen if event == "ark.tool_result"]
    created = json.loads(results[0]["result"])
    assert created["status"] == "todo" and created["body"] == "From the agent."
    probe_error = results[1]["result"]
    assert "own data directory" in probe_error
    snapshot = next(data for event, data in seen if event == "ark.snapshot" and "commit" in data)
    agent_rows = commits(server, "ark-agent")
    assert len(agent_rows) == 1
    files = touched_files(server, agent_rows[0][0])
    assert len(files) == 2 and sum(path.startswith("Ark 工作区/tasks/") for path in files) == 1
    assert sum(path.startswith("Ark 工作区/wallbuster/probe/") for path in files) == 1
    assert not (server.vault / "Ark 工作区/tasks/steal.md").exists()
    assert commits(server, "plugin:tasks") == plugin_rows_before  # the turn made no plugin snapshot
    assert save_manifest({
        "create_result": {key: created[key] for key in ("status", "body")},
        "probe_refused": "own data directory" in probe_error,
        "one_turn_snapshot": len(agent_rows),
        "snapshot_files": files,
        "steal_absent": not (server.vault / "Ark 工作区/tasks/steal.md").exists(),
        "no_plugin_snapshot_in_chat": commits(server, "plugin:tasks") == plugin_rows_before,
        "snapshot_event": {"files": snapshot["files"], "has_commit": bool(snapshot["commit"])},
    }) == {
        "create_result": {"status": "todo", "body": "From the agent."},
        "probe_refused": True,
        "one_turn_snapshot": 1,
        "snapshot_files": files,
        "steal_absent": True,
        "no_plugin_snapshot_in_chat": True,
        "snapshot_event": {"files": 2, "has_commit": True},
    }


def test_created_at_stamped_on_create_hand_notes_left_alone(start_serve, save_manifest):
    """Every API-created task carries an offset created_at; hand-written notes are never backfilled."""
    server = start_serve(toml='\n[plugins]\nenabled = ["tasks"]\n', files={"Ark 工作区/tasks/keep.md": TASK})
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        keep_path = server.vault / "Ark 工作区/tasks/keep.md"
        keep_before = keep_path.read_text(encoding="utf-8")

        created = http.post("/v1/plugins/tasks/tasks", json={"title": "Stamped"})
        assert created.status_code == 200
        record = created.json()
        stamp = datetime.fromisoformat(record["created_at"])
        assert stamp.tzinfo is not None and stamp.utcoffset() is not None
        text = (server.vault / record["path"]).read_text(encoding="utf-8")
        assert record["created_at"] in text

        listed = http.get("/v1/plugins/tasks/tasks").json()
        manual = next(t for t in listed["tasks"] if t["id"] == "task-one")
        assert manual["created_at"] is None and not listed["problems"]
        assert keep_path.read_text(encoding="utf-8") == keep_before

        snapshots = commits(server, "plugin:tasks")
        assert touched_files(server, snapshots[0][0]) == [record["path"]]
        undone = mcp(server, "undo", {"commit": snapshots[0][0][:8]})
        assert not undone.is_error
        assert not (server.vault / record["path"]).exists()
        assert keep_path.read_text(encoding="utf-8") == keep_before

    assert save_manifest({
        "created_at_has_offset": stamp.tzinfo is not None and stamp.utcoffset() is not None,
        "frontmatter_carries_stamp": record["created_at"] in text,
        "manual_created_at": manual["created_at"],
        "manual_problems": listed["problems"],
        "manual_note_untouched": keep_path.read_text(encoding="utf-8") == keep_before,
        "create_snapshot_files": touched_files(server, snapshots[0][0]),
        "undo_removes_note": not (server.vault / record["path"]).exists(),
    }) == {
        "created_at_has_offset": True,
        "frontmatter_carries_stamp": True,
        "manual_created_at": None,
        "manual_problems": [],
        "manual_note_untouched": True,
        "create_snapshot_files": [record["path"]],
        "undo_removes_note": True,
    }


def test_direct_plugin_calls_own_snapshot_collapse_and_undo(start_serve, tmp_path, monkeypatch, save_manifest):
    wallbuster_home(tmp_path, monkeypatch)
    server = start_serve(toml='\n[plugins]\nenabled = ["wallbuster"]\n')
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        via_http = http.post("/v1/plugins/wallbuster/probe", json={"path": "probe/second.md"})
        assert via_http.status_code == 200
        wrote = via_http.json()["wrote"]
        assert len(wrote) == 2 and all(path.startswith("Ark 工作区/wallbuster/") for path in wrote)
        snapshots = commits(server, "plugin:wallbuster")
        assert len(snapshots) == 1
        assert touched_files(server, snapshots[0][0]) == sorted(wrote)

        escaped = mcp(server, "wallbuster_probe", {"path": "../tasks/steal.md"})
        assert escaped.is_error
        message = escaped.content[0].text
        assert "own data directory" in message
        assert "committed as snapshot" in message and "undo" in message
        partial = commits(server, "plugin:wallbuster")
        assert len(partial) == 2
        assert len(touched_files(server, partial[0][0])) == 1
        assert not (server.vault / "Ark 工作区/tasks/steal.md").exists()

        undone = mcp(server, "undo", {"commit": partial[0][0][:8]})
        assert not undone.is_error
        remaining = [path for path in vault_files(server) if path != "note.md"]
        assert len(remaining) == 2 and all(path.startswith("Ark 工作区/wallbuster/probe/") for path in remaining)

    assert save_manifest({
        "http_multi_write_one_snapshot": {"count": len(snapshots), "files": len(touched_files(server, snapshots[0][0]))},
        "paths_in_own_directory": all(path.startswith("Ark 工作区/wallbuster/") for path in wrote),
        "midway_failure_message": {"refusal": "own data directory" in message,
                                   "committed_report": "committed as snapshot" in message,
                                   "undo_hint": "undo" in message},
        "partial_snapshot_files": len(touched_files(server, partial[0][0])),
        "steal_absent": not (server.vault / "Ark 工作区/tasks/steal.md").exists(),
        "undo_leaves_probe_files": len(remaining),
    }) == {
        "http_multi_write_one_snapshot": {"count": 1, "files": 2},
        "paths_in_own_directory": True,
        "midway_failure_message": {"refusal": True, "committed_report": True, "undo_hint": True},
        "partial_snapshot_files": 1,
        "steal_absent": True,
        "undo_leaves_probe_files": 2,
    }


TAGGED_TASK = """---
id: tagged-one
title: Handwritten tagged task
status: todo
due_at: null
parent: null
tags: [工作, 报告, 工作]
---
Handwritten tagged description.
"""

TAGGED_OVERDUE = """---
id: tagged-overdue
title: Handwritten tagged overdue
status: todo
due_at: '2020-01-01T09:00:00+08:00'
parent: null
tags: [工作]
---
A tagged task whose deadline passed long ago.
"""


def task_frontmatter(server, record):
    text = (server.vault / record["path"]).read_text(encoding="utf-8")
    assert text.startswith("---\n")
    return yaml.safe_load(text[4:].split("\n---\n", 1)[0])


def test_tags_set_only_when_explicit_dedup_in_order_and_signals_nothing(start_serve, save_manifest):
    """tags is a stored organization field: written only when explicitly passed,
    deduplicated in order, refused when malformed (never guessed or rewritten) -
    and it never becomes a reminder or a today/overdue signal (due_at stays the
    only judgment: the tagged overdue task still reminds, tagged undated tasks
    never appear in today)."""
    server = start_serve(toml='\n[plugins]\nenabled = ["tasks"]\n',
                         files={"Ark 工作区/tasks/tagged-one.md": TAGGED_TASK,
                                "Ark 工作区/tasks/tagged-overdue.md": TAGGED_OVERDUE})
    hand_path = server.vault / "Ark 工作区/tasks/tagged-one.md"
    hand_before = hand_path.read_text(encoding="utf-8")
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        listed = http.get("/v1/plugins/tasks/tasks").json()
        hand = next(t for t in listed["tasks"] if t["id"] == "tagged-one")
        assert hand["tags"] == ["工作", "报告"]  # deduplicated, order kept, file untouched
        hand_untouched = hand_path.read_text(encoding="utf-8") == hand_before

        tagged = http.post("/v1/plugins/tasks/tasks", json={
            "title": "打标签任务", "tags": ["工作", "报告", "工作"]})
        assert tagged.status_code == 200, tagged.text
        record = tagged.json()
        assert record["tags"] == ["工作", "报告"]  # deduplicated, order kept
        omitted_http = http.post("/v1/plugins/tasks/tasks", json={"title": "HTTP omitted"})
        explicit_http = http.post("/v1/plugins/tasks/tasks", json={"title": "HTTP null", "tags": None})
        assert omitted_http.status_code == explicit_http.status_code == 200

        before_files, before_commits = vault_files(server), commits(server)
        refusals = {}
        bad_bodies = [
            ("blank element", {"title": "空元素", "tags": ["工作", ""]}),
            ("blank-ish element", {"title": "空白元素", "tags": ["  "]}),
            ("typed element", {"title": "类型错", "tags": ["工作", 3]}),
            ("not a list", {"title": "非列表", "tags": "工作"}),
        ]
        for name, body in bad_bodies:
            response = http.post("/v1/plugins/tasks/tasks", json=body)
            assert response.status_code == 400, (name, response.status_code, response.text)
            refusals[name] = response.json()["error"]
        no_writes = [vault_files(server) == before_files, commits(server) == before_commits]

        via_mcp = mcp(server, "tasks_create_task", {
            "title": "MCP 标签", "tags": ["阅读", "长线", "阅读"]})
        assert not via_mcp.is_error, via_mcp.content
        mcp_record = json.loads(via_mcp.content[0].text)
        assert mcp_record["tags"] == ["阅读", "长线"]
        omitted_mcp = mcp(server, "tasks_create_task", {"title": "MCP omitted"})
        explicit_mcp = mcp(server, "tasks_create_task", {"title": "MCP null", "tags": None})
        assert not omitted_mcp.is_error and not explicit_mcp.is_error

        # tags are pure organization: the tagged overdue task still lands in today/overdue
        # and its startup reminder round still serves it, while tagged tasks without a
        # due time never appear in either
        today = json.loads(mcp(server, "tasks_today", {}).content[0].text)
        served = http.get("/v1/plugins/tasks/notifications").json()["notifications"]
        today_ids = [t["id"] for group in today.values() for t in group]

    omitted_mcp_record = json.loads(omitted_mcp.content[0].text)
    explicit_mcp_record = json.loads(explicit_mcp.content[0].text)
    assert save_manifest({
        "hand_tags_deduped_in_response": hand["tags"],
        "hand_file_untouched": hand_untouched,
        "explicit_tags_set": record["tags"],
        "http_tags_in_file": task_frontmatter(server, record)["tags"],
        "mcp_tags_in_file": task_frontmatter(server, mcp_record)["tags"],
        "omitted_tags_in_response": [omitted_http.json()["tags"], omitted_mcp_record["tags"]],
        "omitted_tags_key_in_file": ["tags" in task_frontmatter(server, item)
                                     for item in (omitted_http.json(), omitted_mcp_record)],
        "explicit_null_tags_in_response": [explicit_http.json()["tags"], explicit_mcp_record["tags"]],
        "explicit_null_tags_in_file": [task_frontmatter(server, item)["tags"]
                                       for item in (explicit_http.json(), explicit_mcp_record)],
        "refusals_reported": {name: bool(error) for name, error in refusals.items()},
        "no_writes_from_refusals": no_writes,
        "mcp_create_sets_tags": mcp_record["tags"],
        "tagged_overdue_still_reminded": [today_ids, [n["id"] for n in served]],
    }) == {
        "hand_tags_deduped_in_response": ["工作", "报告"],
        "hand_file_untouched": True,
        "explicit_tags_set": ["工作", "报告"],
        "http_tags_in_file": ["工作", "报告"],
        "mcp_tags_in_file": ["阅读", "长线"],
        "omitted_tags_in_response": [None, None],
        "omitted_tags_key_in_file": [False, False],
        "explicit_null_tags_in_response": [None, None],
        "explicit_null_tags_in_file": [None, None],
        "refusals_reported": {"blank element": True, "blank-ish element": True,
                              "typed element": True, "not a list": True},
        "no_writes_from_refusals": [True, True],
        "mcp_create_sets_tags": ["阅读", "长线"],
        "tagged_overdue_still_reminded": [["tagged-overdue"],
                                          ["tagged-overdue@2020-01-01T09:00:00+08:00"]],
    }


def test_start_at_is_set_only_when_explicit_and_signals_nothing(start_serve, save_manifest):
    """The start window is a stored contract field: set only when passed, carried in
    responses and files, refused when malformed - and it never becomes a reminder or a
    today/overdue signal, because due_at stays the only reminder time."""
    server = start_serve(toml='\n[plugins]\nenabled = ["tasks"]\n')
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        started = http.post("/v1/plugins/tasks/tasks", json={
            "title": "跨日任务", "start_at": "2099-01-04T09:00:00+08:00",
            "due_at": "2099-01-10T18:00:00+08:00"})
        assert started.status_code == 200, started.text
        record = started.json()
        assert record["start_at"] == "2099-01-04T09:00:00+08:00"
        text = (server.vault / record["path"]).read_text(encoding="utf-8")
        assert "start_at: '2099-01-04T09:00:00+08:00'" in text

        plain = http.post("/v1/plugins/tasks/tasks", json={"title": "无起点"}).json()
        assert plain["start_at"] is None
        assert "start_at: null" in (server.vault / plain["path"]).read_text(encoding="utf-8")

        before_files, before_commits = vault_files(server), commits(server)
        refusals = {}
        bad_bodies = [
            ("naive start_at", {"title": "无偏移", "start_at": "2099-01-04T09:00:00"}),
            ("invalid start_at", {"title": "非法", "start_at": "next monday"}),
            ("typed start_at", {"title": "类型错", "start_at": 20990104}),
        ]
        for name, body in bad_bodies:
            response = http.post("/v1/plugins/tasks/tasks", json=body)
            assert response.status_code == 400, (name, response.status_code, response.text)
            refusals[name] = response.json()["error"]
        no_writes = [vault_files(server) == before_files, commits(server) == before_commits]

        via_mcp = mcp(server, "tasks_create_task", {
            "title": "MCP 起点", "start_at": "2099-01-05T09:30:00+05:00"})
        assert not via_mcp.is_error, via_mcp.content
        mcp_record = json.loads(via_mcp.content[0].text)
        assert mcp_record["start_at"] == "2099-01-05T09:30:00+05:00"

        # a start_at without a due_at is neither a reminder nor a today/overdue signal
        http.post("/v1/plugins/tasks/tasks", json={
            "title": "仅起点", "start_at": "2020-01-01T09:00:00+08:00"})
        today = json.loads(mcp(server, "tasks_today", {}).content[0].text)
        served = http.get("/v1/plugins/tasks/notifications").json()["notifications"]

    assert save_manifest({
        "explicit_start_set": record["start_at"],
        "file_carries_the_field": "start_at: '2099-01-04T09:00:00+08:00'" in text,
        "default_is_null": [plain["start_at"], "start_at: null" in
                            (server.vault / plain["path"]).read_text(encoding="utf-8")],
        "refusals_reported": {name: bool(error) for name, error in refusals.items()},
        "no_writes_from_refusals": no_writes,
        "mcp_create_sets_start_at": mcp_record["start_at"],
        "start_only_signals_nothing": [[t["id"] for group in today.values() for t in group],
                                       served],
    }) == {
        "explicit_start_set": "2099-01-04T09:00:00+08:00",
        "file_carries_the_field": True,
        "default_is_null": [None, True],
        "refusals_reported": {"naive start_at": True, "invalid start_at": True,
                              "typed start_at": True},
        "no_writes_from_refusals": [True, True],
        "mcp_create_sets_start_at": "2099-01-05T09:30:00+05:00",
        "start_only_signals_nothing": [[], []],
    }
