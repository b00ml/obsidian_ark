"""Board transitions, rescheduling and parent editing through the public entries.

All scenarios run a real `ark serve`; the only doubled boundary is the chat model
(FakeModel). The current Markdown file is authoritative: every observation comes
from HTTP/MCP responses, the note text itself, public `undo` and plain git.
"""

import json
from datetime import datetime

import httpx
from test_confirmation import CORE_TOML, ENV, tool_call
from test_operation_isolation_serve import mcp, turn
from test_tasks_create_serve import commits, touched_files, vault_files

PARENT_TASK = """---
id: parent-one
title: Handwritten parent
status: todo
due_at: null
parent: null
custom: keep
---
Handwritten parent body.
"""

HAND_DONE = """---
id: hand-done
title: Done by hand
status: done
due_at: null
parent: null
---
Handwritten finished task.
"""

HAND_STAMPED = """---
id: hand-stamped
title: Completed by hand
status: todo
due_at: null
parent: null
completed_at: '2030-06-01T12:00:00+08:00'
---
A hand-set completion time.
"""

HAND_BROKEN = """---
id: hand-broken
title: Broken completion stamp
status: todo
due_at: null
parent: null
completed_at: '2030-06-01T12:00:00'
---
No offset on the completion time.
"""

HAND_GIBBERISH = """---
id: hand-gibberish
title: Gibberish completion stamp
status: todo
due_at: null
parent: null
completed_at: not-a-timestamp
---
A malformed completion time.
"""

HAND_TAGGED = """---
id: hand-tagged
title: 手工标签
status: todo
due_at: null
parent: null
tags:
- 工作
- 报告
- 工作
---
手写的标签任务（重复项原样保留）。
"""

HAND_TAGS_BLANK = """---
id: hand-tags-blank
title: Blank tag element
status: todo
due_at: null
parent: null
tags: [工作, '']
---
An empty-string tag element.
"""

HAND_TAGS_SCALAR = """---
id: hand-tags-scalar
title: Scalar tags
status: todo
due_at: null
parent: null
tags: 工作
---
tags is a bare string, not a list.
"""


def patch(http, task_id, **changes):
    return http.patch("/v1/plugins/tasks/tasks", json={"id": task_id, **changes})


def task_by_id(records, task_id):
    return next(t for t in records["tasks"] if t["id"] == task_id)


def test_update_lifecycle_reschedule_reparent_status_undo(start_serve, save_manifest):
    """Create, reschedule, reparent, move status, then undo — one snapshot per call."""
    server = start_serve(toml='\n[plugins]\nenabled = ["tasks"]\n', files={"Ark 工作区/tasks/parent.md": PARENT_TASK})
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        child = http.post("/v1/plugins/tasks/tasks", json={"title": "Child", "description": "Child body.\n"}).json()
        grandchild = http.post("/v1/plugins/tasks/tasks", json={"title": "Grandchild"}).json()
        assert len(commits(server, "plugin:tasks")) == 3  # startup context snapshot + two creates

        saved = patch(http, "parent-one", due_at="2099-01-04T18:00:00+08:00",
                      description="Edited parent body.\n")
        assert saved.status_code == 200, saved.text
        record = saved.json()
        assert record["id"] == "parent-one" and record["title"] == "Handwritten parent"
        assert record["status"] == "todo" and record["parent"] is None
        assert record["due_at"] == "2099-01-04T18:00:00+08:00" and record["body"] == "Edited parent body.\n"
        assert record["path"].startswith("Ark 工作区/tasks/")
        text = (server.vault / record["path"]).read_text(encoding="utf-8")
        assert "status: todo" in text and "2099-01-04T18:00:00+08:00" in text
        assert "custom: keep" in text  # unknown frontmatter survives the update
        assert text.endswith("Edited parent body.\n")

        moved = patch(http, child["id"], parent="parent-one", status="doing")
        assert moved.status_code == 200
        assert moved.json()["parent"] == "parent-one" and moved.json()["status"] == "doing"
        done = patch(http, child["id"], status="done")
        assert done.status_code == 200 and done.json()["status"] == "done"
        assert "status: done" in (server.vault / done.json()["path"]).read_text(encoding="utf-8")
        renamed = patch(http, grandchild["id"], title="Renamed grandchild")
        assert renamed.status_code == 200 and renamed.json()["title"] == "Renamed grandchild"

        listed = http.get("/v1/plugins/tasks/tasks").json()
        assert task_by_id(listed, child["id"])["status"] == "done"
        external = mcp(server, "tasks_list_tasks", {})
        assert not external.is_error
        assert json.loads(external.content[0].text) == listed

        via_mcp = mcp(server, "tasks_update_task", {
            "id": grandchild["id"], "changes": {"due_at": "2099-01-05T09:30:00+05:00"}})
        assert not via_mcp.is_error
        mcp_record = json.loads(via_mcp.content[0].text)
        assert mcp_record["due_at"] == "2099-01-05T09:30:00+05:00"
        assert "2099-01-05T09:30:00+05:00" in (server.vault / mcp_record["path"]).read_text(encoding="utf-8")

        noop = patch(http, child["id"], status="done")
        assert noop.status_code == 400 and "nothing to change" in noop.json()["error"]

        snapshots = commits(server, "plugin:tasks")
        assert len(snapshots) == 8  # startup context + two creates + five updates; the no-op left none
        chronological = [touched_files(server, sha) for sha, _ in reversed(snapshots[:5])]
        assert chronological == [
            [record["path"]], [child["path"]], [child["path"]], [grandchild["path"]], [grandchild["path"]]]
        history_rows = mcp(server, "history", {"source": "plugin:tasks"}).content[0].text
        assert all(sha[:8] in history_rows for sha, _ in snapshots)

        undone = mcp(server, "undo", {"commit": snapshots[0][0][:8]})  # the newest snapshot: the MCP reschedule
        assert not undone.is_error
        assert "2099-01-05T09:30:00+05:00" not in (server.vault / mcp_record["path"]).read_text(encoding="utf-8")

        note = server.vault / child["path"]
        note.write_text(note.read_text(encoding="utf-8").replace("status: done", "status: doing"), encoding="utf-8")
        after_hand_edit = http.get("/v1/plugins/tasks/tasks").json()
        assert task_by_id(after_hand_edit, child["id"])["status"] == "doing"

    assert save_manifest({
        "reschedule_kept_body": {"status": record["status"], "parent": record["parent"],
                                 "due_at": record["due_at"], "body": record["body"]},
        "unknown_frontmatter_kept": "custom: keep" in text,
        "snapshot_files_per_update": chronological,
        "reparent_and_status": [moved.json()["parent"], moved.json()["status"], done.json()["status"]],
        "renamed": renamed.json()["title"],
        "http_equals_mcp_listing": json.loads(external.content[0].text) == listed,
        "mcp_reschedule": mcp_record["due_at"],
        "noop_refused": [noop.status_code, "nothing to change" in noop.json()["error"]],
        "snapshot_count": len(snapshots),
        "history_source_rows": all(sha[:8] in history_rows for sha, _ in snapshots),
        "undo_restores_due": "2099-01-05T09:30:00+05:00" not in
                             (server.vault / mcp_record["path"]).read_text(encoding="utf-8"),
        "hand_edit_authoritative": task_by_id(after_hand_edit, child["id"])["status"],
    }) == {
        "reschedule_kept_body": {"status": "todo", "parent": None,
                                 "due_at": "2099-01-04T18:00:00+08:00", "body": "Edited parent body.\n"},
        "unknown_frontmatter_kept": True,
        "snapshot_files_per_update": [[record["path"]], [child["path"]], [child["path"]],
                                      [grandchild["path"]], [grandchild["path"]]],
        "reparent_and_status": ["parent-one", "doing", "done"],
        "renamed": "Renamed grandchild",
        "http_equals_mcp_listing": True,
        "mcp_reschedule": "2099-01-05T09:30:00+05:00",
        "noop_refused": [400, True],
        "snapshot_count": 8,
        "history_source_rows": True,
        "undo_restores_due": True,
        "hand_edit_authoritative": "doing",
    }


def test_update_refusals_parent_rules_and_no_cascade(start_serve, save_manifest):
    """Invalid fields and parents are refused with zero writes; completion never cascades."""
    server = start_serve(toml='\n[plugins]\nenabled = ["tasks"]\n', files={"Ark 工作区/tasks/parent.md": PARENT_TASK})
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        child = http.post("/v1/plugins/tasks/tasks", json={"title": "Child"}).json()
        grandchild = http.post("/v1/plugins/tasks/tasks", json={"title": "Grandchild"}).json()
        assert patch(http, child["id"], parent="parent-one").status_code == 200
        assert patch(http, grandchild["id"], parent=child["id"]).status_code == 200
        before_files, before_commits = vault_files(server), commits(server)

        refusals = {}
        bad_updates = [
            ("invalid status", child["id"], {"status": "waiting"}),
            ("null status", child["id"], {"status": None}),
            ("naive due_at", child["id"], {"due_at": "2026-11-25T18:00:00"}),
            ("invalid due_at", child["id"], {"due_at": "soon"}),
            ("typed due_at", child["id"], {"due_at": 20261125}),
            ("blank title", child["id"], {"title": "   "}),
            ("typed title", child["id"], {"title": 7}),
            ("typed description", child["id"], {"description": 5}),
            ("unknown field", child["id"], {"priority": "high"}),
            ("empty changes", child["id"], {}),
            ("missing task", "missing", {"title": "Ghost"}),
            ("self parent", child["id"], {"parent": child["id"]}),
            ("missing parent", child["id"], {"parent": "ghost"}),
            ("cycle parent", child["id"], {"parent": grandchild["id"]}),
        ]
        for name, task_id, changes in bad_updates:
            response = patch(http, task_id, **changes)
            assert response.status_code == 400, (name, response.status_code, response.text)
            refusals[name] = response.json()["error"]
        raw = http.patch("/v1/plugins/tasks/tasks", content=b"{not json",
                         headers={"Content-Type": "application/json"})
        assert raw.status_code == 400
        no_writes = [vault_files(server) == before_files, commits(server) == before_commits]
        assert all(no_writes)

        cleared = patch(http, grandchild["id"], parent=None, due_at=None)
        assert cleared.status_code == 200
        record = cleared.json()
        assert record["parent"] is None and record["due_at"] is None
        assert "parent: null" in (server.vault / record["path"]).read_text(encoding="utf-8")

        done_child = patch(http, child["id"], status="done")
        assert done_child.status_code == 200
        listed = http.get("/v1/plugins/tasks/tasks").json()
        assert task_by_id(listed, "parent-one")["status"] == "todo"  # no cascade up
        assert task_by_id(listed, grandchild["id"])["status"] == "todo"
        parent_note = (server.vault / "Ark 工作区/tasks/parent.md").read_text(encoding="utf-8")
        assert "status: todo" in parent_note

        (server.vault / "Ark 工作区/tasks/broken.md").write_text(
            "---\nid: broken\ntitle: Invalid\nstatus: waiting\n---\n", encoding="utf-8")
        invalid = patch(http, "broken", status="done")
        assert invalid.status_code == 400
        listed = http.get("/v1/plugins/tasks/tasks").json()
        assert [p["path"] for p in listed["problems"]] == ["Ark 工作区/tasks/broken.md"]
        assert all(t["id"] != "broken" for t in listed["tasks"])

        (server.vault / task_by_id(listed, child["id"])["path"]).unlink()
        after_delete = http.get("/v1/plugins/tasks/tasks").json()
        assert all(t["id"] != child["id"] for t in after_delete["tasks"])

    assert save_manifest({
        "refusals_reported": {name: bool(error) for name, error in refusals.items()},
        "raw_body_refused": raw.status_code,
        "no_writes_from_refusals": no_writes,
        "nullable_clear": {"parent": record["parent"], "due_at": record["due_at"]},
        "no_cascade": {"child_done": done_child.json()["status"],
                       "parent_status": task_by_id(listed, "parent-one")["status"],
                       "parent_file_todo": "status: todo" in parent_note,
                       "grandchild_status": task_by_id(listed, grandchild["id"])["status"]},
        "invalid_hand_edit": {"update": invalid.status_code,
                              "problem_paths": [p["path"] for p in listed["problems"]]},
        "deleted_task_hidden": all(t["id"] != child["id"] for t in after_delete["tasks"]),
    }) == {
        "refusals_reported": {name: True for name, _, _ in bad_updates},
        "raw_body_refused": 400,
        "no_writes_from_refusals": [True, True],
        "nullable_clear": {"parent": None, "due_at": None},
        "no_cascade": {"child_done": "done", "parent_status": "todo", "parent_file_todo": True,
                       "grandchild_status": "todo"},
        "invalid_hand_edit": {"update": 400, "problem_paths": ["Ark 工作区/tasks/broken.md"]},
        "deleted_task_hidden": True,
    }


def test_chat_turn_updates_inherit_agent_operation(start_serve, fake_model, save_manifest):
    """Updates inside a chat turn join the turn's single ark-agent snapshot."""
    fake_model.script = [
        tool_call("mcp__ark-core__tasks_update_task", "a1", id="parent-one",
                  changes={"due_at": "2099-01-06T10:00:00+08:00"}),
        tool_call("mcp__ark-core__tasks_update_task", "a2", id="parent-one", changes={"status": "waiting"}),
        {"content": "Rescheduled."},
    ]
    server = start_serve(toml=CORE_TOML.format(api_base=fake_model.api_base) + '\n[plugins]\nenabled = ["tasks"]\n',
                         env=ENV, files={"Ark 工作区/tasks/parent.md": PARENT_TASK})
    plugin_rows_before = commits(server, "plugin:tasks")  # the startup context snapshot only
    seen = turn(server, "update-chat")
    results = [data for event, data in seen if event == "ark.tool_result"]
    updated = json.loads(results[0]["result"])
    assert updated["due_at"] == "2099-01-06T10:00:00+08:00"
    assert "status must be todo, doing or done" in results[1]["result"]
    agent_rows = commits(server, "ark-agent")
    assert len(agent_rows) == 1
    assert touched_files(server, agent_rows[0][0]) == [updated["path"]]
    assert commits(server, "plugin:tasks") == plugin_rows_before  # the turn made no plugin snapshot
    note = (server.vault / updated["path"]).read_text(encoding="utf-8")
    assert "2099-01-06T10:00:00+08:00" in note and "status: todo" in note
    assert save_manifest({
        "update_result": {"due_at": updated["due_at"], "status": updated["status"]},
        "refusal_visible": "status must be todo, doing or done" in results[1]["result"],
        "one_turn_snapshot": len(agent_rows),
        "snapshot_files": touched_files(server, agent_rows[0][0]),
        "no_plugin_snapshot_in_chat": commits(server, "plugin:tasks") == plugin_rows_before,
        "file_matches": "2099-01-06T10:00:00+08:00" in note,
    }) == {
        "update_result": {"due_at": "2099-01-06T10:00:00+08:00", "status": "todo"},
        "refusal_visible": True,
        "one_turn_snapshot": 1,
        "snapshot_files": [updated["path"]],
        "no_plugin_snapshot_in_chat": True,
        "file_matches": True,
    }


def test_completed_at_written_cleared_and_restored(start_serve, save_manifest):
    """A done transition stamps completed_at, leaving done removes the key, undo restores the file."""
    server = start_serve(toml='\n[plugins]\nenabled = ["tasks"]\n')
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        child = http.post("/v1/plugins/tasks/tasks", json={"title": "Child"}).json()
        created_at = child["created_at"]
        assert datetime.fromisoformat(created_at).utcoffset() is not None

        done = patch(http, child["id"], status="done")
        assert done.status_code == 200, done.text
        record = done.json()
        completed_first = record["completed_at"]
        assert datetime.fromisoformat(completed_first).utcoffset() is not None
        assert record["created_at"] == created_at  # the creation stamp survives the transition
        done_text = (server.vault / record["path"]).read_text(encoding="utf-8")
        assert completed_first in done_text and created_at in done_text

        reopened = patch(http, child["id"], status="todo")
        assert reopened.status_code == 200
        reopened_record = reopened.json()
        assert reopened_record["completed_at"] is None and reopened_record["created_at"] == created_at
        reopened_text = (server.vault / reopened_record["path"]).read_text(encoding="utf-8")
        assert "completed_at" not in reopened_text  # the key is removed, not nulled

        again = patch(http, child["id"], status="done")
        assert again.status_code == 200
        completed_second = again.json()["completed_at"]
        assert completed_second != completed_first

        snapshots = commits(server, "plugin:tasks")
        undone = mcp(server, "undo", {"commit": snapshots[0][0][:8]})  # the second done transition
        assert not undone.is_error
        after_undo = (server.vault / record["path"]).read_text(encoding="utf-8")
        assert after_undo == reopened_text  # the file is back to the reopened state

    assert save_manifest({
        "created_at_offset": datetime.fromisoformat(created_at).utcoffset() is not None,
        "done_writes_completed_at": datetime.fromisoformat(completed_first).utcoffset() is not None,
        "created_at_survives": record["created_at"] == created_at,
        "both_stamps_in_file": [completed_first in done_text, created_at in done_text],
        "reopen_clears_key": [reopened_record["completed_at"], "completed_at" not in reopened_text],
        "second_stamp_differs": completed_second != completed_first,
        "undo_restores_file": after_undo == reopened_text,
    }) == {
        "created_at_offset": True,
        "done_writes_completed_at": True,
        "created_at_survives": True,
        "both_stamps_in_file": [True, True],
        "reopen_clears_key": [None, True],
        "second_stamp_differs": True,
        "undo_restores_file": True,
    }


def test_hand_completed_at_boundaries(start_serve, save_manifest):
    """Hand-written completion times are kept, never invented, and refused when malformed."""
    server = start_serve(toml='\n[plugins]\nenabled = ["tasks"]\n',
                         files={"Ark 工作区/tasks/hand-done.md": HAND_DONE,
                                "Ark 工作区/tasks/hand-stamped.md": HAND_STAMPED,
                                "Ark 工作区/tasks/hand-broken.md": HAND_BROKEN,
                                "Ark 工作区/tasks/hand-gibberish.md": HAND_GIBBERISH})
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        done_path = server.vault / "Ark 工作区/tasks/hand-done.md"
        stamped_path = server.vault / "Ark 工作区/tasks/hand-stamped.md"
        done_before, stamped_before = done_path.read_text(encoding="utf-8"), stamped_path.read_text(encoding="utf-8")

        listed = http.get("/v1/plugins/tasks/tasks").json()
        assert sorted(t["id"] for t in listed["tasks"]) == ["hand-done", "hand-stamped"]
        assert [p["path"] for p in listed["problems"]] == [
            "Ark 工作区/tasks/hand-broken.md", "Ark 工作区/tasks/hand-gibberish.md"]
        assert "must include a UTC offset" in listed["problems"][0]["error"]
        assert "must be an offset ISO timestamp" in listed["problems"][1]["error"]
        assert task_by_id(listed, "hand-done")["status"] == "done"
        assert task_by_id(listed, "hand-done")["completed_at"] is None
        assert task_by_id(listed, "hand-stamped")["completed_at"] == "2030-06-01T12:00:00+08:00"
        assert done_path.read_text(encoding="utf-8") == done_before  # nothing rewritten, nothing invented
        hand_files_untouched = [done_path.read_text(encoding="utf-8") == done_before,
                                stamped_path.read_text(encoding="utf-8") == stamped_before]

        retitled = patch(http, "hand-done", title="Renamed by API")
        assert retitled.status_code == 200, retitled.text
        retitled_record = retitled.json()
        assert retitled_record["completed_at"] is None  # a plain update never invents a completion time
        assert "completed_at" not in (server.vault / retitled_record["path"]).read_text(encoding="utf-8")

        stamped = patch(http, "hand-stamped", status="done")
        assert stamped.status_code == 200, stamped.text
        stamped_record = stamped.json()
        assert stamped_record["status"] == "done"
        assert stamped_record["completed_at"] == "2030-06-01T12:00:00+08:00"  # the hand value is kept
        assert stamped_path.read_text(encoding="utf-8") == stamped_before.replace(
            "status: todo", "status: done")  # byte-wise: only the status moved

        completed = patch(http, "hand-done", status="done")
        assert completed.status_code == 200, completed.text
        completed_record = completed.json()
        assert datetime.fromisoformat(completed_record["completed_at"]).utcoffset() is not None
        assert "completed_at" in (server.vault / completed_record["path"]).read_text(encoding="utf-8")

    assert save_manifest({
        "hand_tasks": sorted(t["id"] for t in listed["tasks"]),
        "problem_paths": [p["path"] for p in listed["problems"]],
        "problem_reasons": ["must include a UTC offset" in listed["problems"][0]["error"],
                            "must be an offset ISO timestamp" in listed["problems"][1]["error"]],
        "hand_done_completed_at": task_by_id(listed, "hand-done")["completed_at"],
        "hand_stamped_completed_at": task_by_id(listed, "hand-stamped")["completed_at"],
        "hand_files_untouched": hand_files_untouched,
        "retitle_no_invention": retitled_record["completed_at"],
        "stamp_kept_on_done": stamped_record["completed_at"],
        "stamp_file_only_status_moved": stamped_path.read_text(encoding="utf-8") == stamped_before.replace(
            "status: todo", "status: done"),
        "api_done_stamps": datetime.fromisoformat(completed_record["completed_at"]).utcoffset() is not None,
    }) == {
        "hand_tasks": ["hand-done", "hand-stamped"],
        "problem_paths": ["Ark 工作区/tasks/hand-broken.md", "Ark 工作区/tasks/hand-gibberish.md"],
        "problem_reasons": [True, True],
        "hand_done_completed_at": None,
        "hand_stamped_completed_at": "2030-06-01T12:00:00+08:00",
        "hand_files_untouched": [True, True],
        "retitle_no_invention": None,
        "stamp_kept_on_done": "2030-06-01T12:00:00+08:00",
        "stamp_file_only_status_moved": True,
        "api_done_stamps": True,
    }


HAND_STARTED = """---
id: hand-started
title: 手工起点
status: todo
due_at: null
parent: null
start_at: '2030-06-05T09:00:00+08:00'
---
手工起点说明。
"""

HAND_STARTED_NAIVE = """---
id: hand-start-naive
title: 无偏移起点
status: todo
due_at: null
parent: null
start_at: '2030-06-05T09:00:00'
---
No offset on the start window.
"""

HAND_STARTED_GIBBERISH = """---
id: hand-start-gibberish
title: 非法起点
status: todo
due_at: null
parent: null
start_at: not-a-timestamp
---
A malformed start window.
"""


def test_tags_matrix_update_clear_keep_and_hand_boundaries(start_serve, save_manifest):
    """tags follows the stored-field rules exactly: an explicit list writes it deduplicated
    in order, null clears it, an absent key leaves the hand list alone byte-wise, a
    malformed hand value is reported without hiding the task, and undo restores."""
    server = start_serve(toml='\n[plugins]\nenabled = ["tasks"]\n',
                         files={"Ark 工作区/tasks/hand-tagged.md": HAND_TAGGED,
                                "Ark 工作区/tasks/hand-tags-blank.md": HAND_TAGS_BLANK,
                                "Ark 工作区/tasks/hand-tags-scalar.md": HAND_TAGS_SCALAR})
    hand_path = server.vault / "Ark 工作区/tasks/hand-tagged.md"
    hand_before = hand_path.read_text(encoding="utf-8")
    blank_path = server.vault / "Ark 工作区/tasks/hand-tags-blank.md"
    scalar_path = server.vault / "Ark 工作区/tasks/hand-tags-scalar.md"
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        listed = http.get("/v1/plugins/tasks/tasks").json()
        assert sorted(t["id"] for t in listed["tasks"]) == [
            "hand-tagged", "hand-tags-blank", "hand-tags-scalar"]
        assert [p["path"] for p in listed["problems"]] == [
            "Ark 工作区/tasks/hand-tags-blank.md", "Ark 工作区/tasks/hand-tags-scalar.md"]
        assert all("must be a list of nonempty strings" in p["error"] for p in listed["problems"])
        assert task_by_id(listed, "hand-tagged")["tags"] == ["工作", "报告"]  # deduped, order kept
        assert task_by_id(listed, "hand-tags-blank")["tags"] is None
        assert task_by_id(listed, "hand-tags-scalar")["tags"] is None
        assert hand_path.read_text(encoding="utf-8") == hand_before  # nothing rewritten
        assert blank_path.read_bytes() == HAND_TAGS_BLANK.encode("utf-8")
        assert scalar_path.read_bytes() == HAND_TAGS_SCALAR.encode("utf-8")
        untouched_before_updates = hand_path.read_text(encoding="utf-8") == hand_before

        created = http.post("/v1/plugins/tasks/tasks", json={"title": "Board"}).json()

        moved = patch(http, created["id"], tags=["出差", "报告", "出差"])
        assert moved.status_code == 200, moved.text
        moved_record = moved.json()
        moved_text = (server.vault / moved_record["path"]).read_text(encoding="utf-8")
        assert moved_record["tags"] == ["出差", "报告"]
        assert "tags:\n- 出差\n- 报告" in moved_text

        before_refusal = commits(server, "plugin:tasks")
        refused = patch(http, "hand-tags-scalar", title="Not written", tags=["ok", ""])
        assert refused.status_code == 400 and "must be a list of nonempty strings" in refused.json()["error"]
        assert scalar_path.read_bytes() == HAND_TAGS_SCALAR.encode("utf-8")
        assert commits(server, "plugin:tasks") == before_refusal

        retitled_bad_tags = patch(http, "hand-tags-scalar", title="Renamed scalar tags")
        assert retitled_bad_tags.status_code == 200, retitled_bad_tags.text
        assert retitled_bad_tags.json()["tags"] is None
        assert scalar_path.read_bytes() == HAND_TAGS_SCALAR.replace(
            "title: Scalar tags", "title: Renamed scalar tags").encode("utf-8")

        cleared = patch(http, created["id"], tags=None)
        assert cleared.status_code == 200
        cleared_record = cleared.json()
        cleared_text = (server.vault / cleared_record["path"]).read_text(encoding="utf-8")
        assert cleared_record["tags"] is None and "tags: null" in cleared_text

        retitled = patch(http, "hand-tagged", title="改名")
        assert retitled.status_code == 200, retitled.text
        retitled_record = retitled.json()
        retitled_text = hand_path.read_text(encoding="utf-8")
        assert retitled_record["tags"] == ["工作", "报告"]  # the hand list survives (deduped in the view)
        # byte-wise: the hand list - duplicate included - survives an unrelated update
        # (the fixture spells the list in the same block style yaml re-dumps, so only
        # the title moved; a flow-style hand list would be re-flowed, value intact)
        assert retitled_text == hand_before.replace("title: 手工标签", "title: 改名")

        via_mcp = mcp(server, "tasks_update_task", {
            "id": created["id"], "changes": {"tags": ["阅读"]}})
        assert not via_mcp.is_error
        mcp_record = json.loads(via_mcp.content[0].text)
        assert mcp_record["tags"] == ["阅读"]

        snapshots = commits(server, "plugin:tasks")
        undone = mcp(server, "undo", {"commit": snapshots[0][0][:8]})  # the MCP tags change
        assert not undone.is_error
        after_undo = (server.vault / mcp_record["path"]).read_text(encoding="utf-8")
        assert "阅读" not in after_undo and cleared_text == after_undo

    assert save_manifest({
        "hand_tasks": sorted(t["id"] for t in listed["tasks"]),
        "problem_paths": [p["path"] for p in listed["problems"]],
        "problem_reasons": ["must be a list of nonempty strings" in p["error"]
                            for p in listed["problems"]],
        "hand_tags_deduped": task_by_id(listed, "hand-tagged")["tags"],
        "hand_file_untouched_before_updates": untouched_before_updates,
        "explicit_update_sets": [moved_record["tags"], "tags:\n- 出差\n- 报告" in moved_text],
        "invalid_update_refused": [refused.status_code,
                                   "must be a list of nonempty strings" in refused.json()["error"]],
        "absent_key_keeps_malformed_value": retitled_bad_tags.json()["tags"] is None,
        "null_clears_keeps_key": [cleared_record["tags"], "tags: null" in cleared_text],
        "absent_key_keeps_hand_list_byte_wise": [
            retitled_record["tags"],
            retitled_text == hand_before.replace("title: 手工标签", "title: 改名")],
        "mcp_update_sets": mcp_record["tags"],
        "undo_restores": [cleared_text == after_undo],
    }) == {
        "hand_tasks": ["hand-tagged", "hand-tags-blank", "hand-tags-scalar"],
        "problem_paths": ["Ark 工作区/tasks/hand-tags-blank.md",
                          "Ark 工作区/tasks/hand-tags-scalar.md"],
        "problem_reasons": [True, True],
        "hand_tags_deduped": ["工作", "报告"],
        "hand_file_untouched_before_updates": True,
        "explicit_update_sets": [["出差", "报告"], True],
        "invalid_update_refused": [400, True],
        "absent_key_keeps_malformed_value": True,
        "null_clears_keeps_key": [None, True],
        "absent_key_keeps_hand_list_byte_wise": [["工作", "报告"], True],
        "mcp_update_sets": ["阅读"],
        "undo_restores": [True],
    }


def test_start_at_matrix_update_clear_keep_and_hand_boundaries(start_serve, save_manifest):
    """start_at follows the due_at rules exactly: explicit update sets it, null clears it,
    an absent key leaves it alone, a hand value is kept byte-wise and a malformed one is
    reported as a problem without guessing."""
    server = start_serve(toml='\n[plugins]\nenabled = ["tasks"]\n',
                         files={"Ark 工作区/tasks/hand-started.md": HAND_STARTED,
                                "Ark 工作区/tasks/hand-start-naive.md": HAND_STARTED_NAIVE,
                                "Ark 工作区/tasks/hand-start-gibberish.md": HAND_STARTED_GIBBERISH})
    hand_path = server.vault / "Ark 工作区/tasks/hand-started.md"
    hand_before = hand_path.read_text(encoding="utf-8")
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        listed = http.get("/v1/plugins/tasks/tasks").json()
        assert sorted(t["id"] for t in listed["tasks"]) == ["hand-started"]
        assert [p["path"] for p in listed["problems"]] == [
            "Ark 工作区/tasks/hand-start-gibberish.md", "Ark 工作区/tasks/hand-start-naive.md"]
        assert "must be an offset ISO timestamp" in listed["problems"][0]["error"]
        assert "must include a UTC offset" in listed["problems"][1]["error"]
        assert task_by_id(listed, "hand-started")["start_at"] == "2030-06-05T09:00:00+08:00"
        assert hand_path.read_text(encoding="utf-8") == hand_before  # nothing rewritten
        untouched_before_updates = hand_path.read_text(encoding="utf-8") == hand_before

        created = http.post("/v1/plugins/tasks/tasks", json={
            "title": "Board", "start_at": "2099-01-04T09:00:00+08:00"}).json()
        assert created["start_at"] == "2099-01-04T09:00:00+08:00"

        moved = patch(http, created["id"], start_at="2099-01-06T10:00:00+05:00")
        assert moved.status_code == 200, moved.text
        moved_record = moved.json()
        moved_text = (server.vault / moved_record["path"]).read_text(encoding="utf-8")
        assert moved_record["start_at"] == "2099-01-06T10:00:00+05:00"
        assert "start_at: '2099-01-06T10:00:00+05:00'" in moved_text

        cleared = patch(http, created["id"], start_at=None)
        assert cleared.status_code == 200
        cleared_record = cleared.json()
        cleared_text = (server.vault / cleared_record["path"]).read_text(encoding="utf-8")
        assert cleared_record["start_at"] is None and "start_at: null" in cleared_text

        retitled = patch(http, "hand-started", title="改名")
        assert retitled.status_code == 200, retitled.text
        retitled_record = retitled.json()
        retitled_text = hand_path.read_text(encoding="utf-8")
        assert retitled_record["start_at"] == "2030-06-05T09:00:00+08:00"  # the hand value survives
        assert retitled_text == hand_before.replace("title: 手工起点", "title: 改名")

        via_mcp = mcp(server, "tasks_update_task", {
            "id": created["id"], "changes": {"start_at": "2099-01-07T09:00:00+08:00"}})
        assert not via_mcp.is_error
        mcp_record = json.loads(via_mcp.content[0].text)
        assert mcp_record["start_at"] == "2099-01-07T09:00:00+08:00"

        snapshots = commits(server, "plugin:tasks")
        undone = mcp(server, "undo", {"commit": snapshots[0][0][:8]})  # the MCP start_at change
        assert not undone.is_error
        after_undo = (server.vault / mcp_record["path"]).read_text(encoding="utf-8")
        assert "2099-01-07T09:00:00+08:00" not in after_undo and cleared_text == after_undo

    assert save_manifest({
        "hand_tasks": sorted(t["id"] for t in listed["tasks"]),
        "problem_paths": [p["path"] for p in listed["problems"]],
        "problem_reasons": ["must be an offset ISO timestamp" in listed["problems"][0]["error"],
                            "must include a UTC offset" in listed["problems"][1]["error"]],
        "hand_start_kept": task_by_id(listed, "hand-started")["start_at"],
        "hand_file_untouched_before_updates": untouched_before_updates,
        "explicit_update_sets": [moved_record["start_at"],
                                 "start_at: '2099-01-06T10:00:00+05:00'" in moved_text],
        "null_clears_keeps_key": [cleared_record["start_at"], "start_at: null" in cleared_text],
        "absent_key_keeps_hand_value_byte_wise": [
            retitled_record["start_at"],
            retitled_text == hand_before.replace("title: 手工起点", "title: 改名")],
        "mcp_update_sets": mcp_record["start_at"],
        "undo_restores": [cleared_text == after_undo],
    }) == {
        "hand_tasks": ["hand-started"],
        "problem_paths": ["Ark 工作区/tasks/hand-start-gibberish.md",
                          "Ark 工作区/tasks/hand-start-naive.md"],
        "problem_reasons": [True, True],
        "hand_start_kept": "2030-06-05T09:00:00+08:00",
        "hand_file_untouched_before_updates": True,
        "explicit_update_sets": ["2099-01-06T10:00:00+05:00", True],
        "null_clears_keeps_key": [None, True],
        "absent_key_keeps_hand_value_byte_wise": ["2030-06-05T09:00:00+08:00", True],
        "mcp_update_sets": "2099-01-07T09:00:00+08:00",
        "undo_restores": [True],
    }
