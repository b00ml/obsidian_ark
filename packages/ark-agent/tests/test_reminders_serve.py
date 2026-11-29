"""Due reminders over the real service: delivery, confirmation, invalidation, dedup.

All scenarios run a real `ark serve` with the tasks plugin and no chat model - reminders
are a deterministic feature. The only doubled boundary is time itself: the serving clock
is the injected virtual clock (`start_serve(clock=...)`, the production
`Scheduler(clock=..., sleep=...)` seam), which the scenario advances across due moments
and scan boundaries instead of waiting out real minutes. The Obsidian receiver is doubled
by the test receiver: an HTTP client that follows the public receiving protocol (fetch
pending under the existing Bearer/Host/Origin rules, deduplicate by id, confirm by id).
"""

import json
import time
from datetime import datetime, timedelta, timezone

import httpx
from test_operation_isolation_serve import mcp
from test_tasks_create_serve import commits, touched_files
from virtual_clock import VirtualClock, settle

NOTE = "Ark 工作区/tasks/notifications.md"


def note_text(id, title, status, due_at):
    due = "null" if due_at is None else f"'{due_at}'"
    return (f"---\nid: {id}\ntitle: {title}\nstatus: {status}\n"
            f"due_at: {due}\nparent: null\n---\n{title} 的说明。\n")


def served(server, http):
    response = http.get("/v1/plugins/tasks/notifications")
    assert response.status_code == 200, response.text
    return response.json()["notifications"]


def wait_for_served(server, http, wanted, timeout):
    """The test receiver polls the public API until every wanted reminder id is served."""
    deadline = time.time() + timeout
    seen = []
    while time.time() < deadline:
        seen = served(server, http)
        if set(wanted) <= {record["id"] for record in seen}:
            return seen
        time.sleep(0.05)
    raise AssertionError(f"never served {wanted}, last: {seen}")


def wait_for_task_snapshot(server, previous_count, timeout=15):
    """Wait outside MCP for the scan's durable snapshot before polling another route.

    A clock advance wakes the scheduler asynchronously. Polling the public route immediately
    can create a second in-process MCP session while the scan is writing; wait for the Git
    snapshot first so the test observes the completed scan, not an incidental overlap.
    """
    deadline = time.time() + timeout
    rows = commits(server, "plugin:tasks")
    while len(rows) <= previous_count and time.time() < deadline:
        time.sleep(0.05)
        rows = commits(server, "plugin:tasks")
    if len(rows) <= previous_count:
        raise AssertionError(f"tasks scan did not create a snapshot after {timeout}s")
    settle(0.1)
    return rows


def channel_text(server):
    result = mcp(server, "read", {"path": NOTE})
    assert not result.is_error, result.content
    return result.content[0].text


def test_handwritten_invalid_tags_keep_parent_and_child_due(start_serve, save_manifest):
    parent_path = "Ark 工作区/tasks/parent.md"
    child_path = "Ark 工作区/tasks/child.md"
    parent_due = "2026-11-20T10:00:00+00:00"
    child_due = "2026-11-20T11:00:00+00:00"
    files = {
        parent_path: note_text("parent", "Overdue parent", "todo", parent_due).replace(
            "parent: null\n", "parent: null\ntags: [work, 42]\n"),
        child_path: note_text("child", "Overdue child", "doing", child_due).replace(
            "parent: null\n", "parent: parent\ntags: [work]\n"),
    }
    server = start_serve(toml='\n[plugins]\nenabled = ["tasks"]\n',
                         env="ARK_CLOCK_BASE=2026-11-21T12:00:05+00:00\n", files=files)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        listed = http.get("/v1/plugins/tasks/tasks")
        assert listed.status_code == 200, listed.text
        listed = listed.json()
        mcp_listed = mcp(server, "tasks_list_tasks", {})
        assert not mcp_listed.is_error, mcp_listed.content
        assert json.loads(mcp_listed.content[0].text) == listed
        today = mcp(server, "tasks_today", {})
        assert not today.is_error, today.content
        today = json.loads(today.content[0].text)
        context_path = "Ark 工作区/tasks/context.md"
        context = (server.vault / context_path).read_text(encoding="utf-8")
        reminders = served(server, http)

        unfiltered = http.post("/v1/plugins/tasks/reviews", json={"period": "year"})
        assert unfiltered.status_code == 200, unfiltered.text
        unfiltered_note = (server.vault / unfiltered.json()["path"]).read_text(encoding="utf-8")
        filtered = http.post("/v1/plugins/tasks/reviews", json={"period": "year", "tags": ["work"]})
        assert filtered.status_code == 200, filtered.text
        filtered_note = (server.vault / filtered.json()["path"]).read_text(encoding="utf-8")

    assert save_manifest({
        "tasks": {t["id"]: {"parent": t["parent"], "tags": t["tags"]} for t in listed["tasks"]},
        "problems": [[p["path"], "tags" in p["error"]] for p in listed["problems"]],
        "today": [t["id"] for t in today["today"]],
        "overdue": [t["id"] for t in today["overdue"]],
        "overdue_context": "## 已逾期" in context and all(
            title in context for title in ("Overdue parent", "Overdue child")),
        "reminders": {r["id"]: r["path"] for r in reminders},
        "task_files_unchanged": all(
            (server.vault / path).read_bytes() == text.encode("utf-8") for path, text in files.items()),
        "unfiltered_review_counts_both": "当前逾期 2 · 当前未完成 2" in unfiltered_note,
        "filtered_review_counts_only_child": (
            "当前逾期 1 · 当前未完成 1" in filtered_note
            and "[[child|Overdue child]]" in filtered_note
            and "[[parent|Overdue parent]]" not in filtered_note),
    }) == {
        "tasks": {"parent": {"parent": None, "tags": None},
                  "child": {"parent": "parent", "tags": ["work"]}},
        "problems": [[parent_path, True]],
        "today": [],
        "overdue": ["parent", "child"],
        "overdue_context": True,
        "reminders": {f"parent@{parent_due}": parent_path, f"child@{child_due}": child_path},
        "task_files_unchanged": True,
        "unfiltered_review_counts_both": True,
        "filtered_review_counts_only_child": True,
    }


def test_a_real_due_delivers_once_and_the_confirmation_retires_it(start_serve, save_manifest):
    base = (datetime.now(timezone.utc).replace(microsecond=0)
            + timedelta(seconds=20)).replace(second=0) + timedelta(seconds=20)
    due = base + timedelta(seconds=90)
    files = {"Ark 工作区/tasks/due-task.md": note_text("due-task", "到期任务", "todo", due.isoformat())}
    clock = VirtualClock(base)
    server = start_serve(toml='\n[plugins]\nenabled = ["tasks"]\n', files=files, clock=clock)
    reminder_id = f"due-task@{due.isoformat()}"
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        # armed at startup: the route answers, and a not-yet-due task reminds nothing
        assert served(server, http) == []
        assert not (server.vault / NOTE).exists()
        startup = commits(server, "plugin:tasks")
        assert len(startup) == 1
        assert touched_files(server, startup[0][0]) == ["Ark 工作区/tasks/context.md"]

        # the scan after the due moment delivers one reminder with the stable identity;
        # the run's snapshot also carries its scheduler.md handled-through save (catch-up)
        clock.wait_for_sleepers()  # let the serving loop arm its first cron sleep before advancing
        before_scan = len(commits(server, "plugin:tasks"))
        clock.advance(seconds=100)  # the first scan boundary past the due moment
        generated = wait_for_task_snapshot(server, before_scan)
        records = wait_for_served(server, http, [reminder_id], 60)
        assert len(records) == 1
        assert records[0]["id"] == reminder_id
        assert "到期任务" in records[0]["body"] and due.isoformat() in records[0]["body"]
        assert records[0]["path"] == "Ark 工作区/tasks/due-task.md"
        assert touched_files(server, generated[0][0]) == [
            "Ark 工作区/tasks/context.md", NOTE, "Ark 工作区/tasks/scheduler.md"]

        # without a confirm nothing is recorded as delivered: pending again on the next poll
        assert served(server, http)[0]["id"] == reminder_id
        was_pending = "state: pending" in channel_text(server)
        assert was_pending

        # the receiving protocol is the existing authenticated plugin API
        assert httpx.get(server.base + "/v1/plugins/tasks/notifications").status_code == 401
        assert httpx.post(server.base + "/v1/plugins/tasks/notifications").status_code == 401
        assert http.post("/v1/plugins/tasks/notifications",
                         json={"id": "no-such-reminder@x"}).status_code == 400
        assert http.post("/v1/plugins/tasks/notifications", content=b"{not json").status_code == 400

        # confirming persists the receipt as plugin Markdown; confirming again writes nothing
        confirmed = http.post("/v1/plugins/tasks/notifications", json={"id": reminder_id})
        assert confirmed.status_code == 200 and confirmed.json() == {
            "id": reminder_id, "state": "confirmed"}
        confirm_commits = commits(server, "plugin:tasks")
        assert touched_files(server, confirm_commits[0][0]) == [NOTE]
        assert "state: confirmed" in channel_text(server)

        before = commits(server, "plugin:tasks")
        assert http.post("/v1/plugins/tasks/notifications", json={"id": reminder_id}).json() == {
            "id": reminder_id, "state": "confirmed"}
        assert commits(server, "plugin:tasks") == before  # an equal confirm leaves no snapshot

        # the next scan does not regenerate or re-serve the confirmed reminder
        clock.advance(seconds=70)  # at least one more scan boundary passes
        settle()  # the quiet scans write nothing; give a rogue write its chance to show
        rescan_silent = [served(server, http) == [], commits(server, "plugin:tasks") == confirm_commits]
        assert rescan_silent == [True, True]
        startup_files = [touched_files(server, row[0]) for row in startup]
        unauthenticated = [httpx.get(server.base + "/v1/plugins/tasks/notifications").status_code,
                           httpx.post(server.base + "/v1/plugins/tasks/notifications").status_code]

        assert save_manifest({
            "startup_wrote_nothing": [len(startup) == 1, startup_files],
            "served_fields": {key: records[0][key] for key in ("id", "body", "path")},
            "body_has_title_and_offset": ["到期任务" in records[0]["body"], due.isoformat() in records[0]["body"]],
            "generation_snapshot_files": touched_files(server, generated[0][0]),
            "unconfirmed_stays_pending": was_pending,
        "unauthenticated": unauthenticated,
        "unknown_and_malformed_refused": [400, 400],
        "confirm_snapshot_files": touched_files(server, confirm_commits[0][0]),
        "confirm_idempotent": commits(server, "plugin:tasks") == before,
        "rescans_stay_silent": rescan_silent,
    }) == {
        "startup_wrote_nothing": [True, [["Ark 工作区/tasks/context.md"]]],
        "served_fields": {"id": reminder_id, "path": "Ark 工作区/tasks/due-task.md",
                          "body": f"任务「到期任务」已到截止时间（{due.isoformat()}）"},
        "body_has_title_and_offset": [True, True],
        "generation_snapshot_files": ["Ark 工作区/tasks/context.md", NOTE,
                                      "Ark 工作区/tasks/scheduler.md"],
        "unconfirmed_stays_pending": True,
        "unauthenticated": [401, 401],
        "unknown_and_malformed_refused": [400, 400],
        "confirm_snapshot_files": [NOTE],
        "confirm_idempotent": True,
        "rescans_stay_silent": [True, True],
    }


def test_rescheduling_replaces_the_pending_reminder(start_serve, save_manifest):
    base = (datetime.now(timezone.utc).replace(microsecond=0)
            + timedelta(seconds=20)).replace(second=0) + timedelta(seconds=20)
    first_due, second_due = base + timedelta(seconds=90), base + timedelta(seconds=240)
    files = {"Ark 工作区/tasks/moved.md": note_text("moved", "改期任务", "todo", first_due.isoformat())}
    clock = VirtualClock(base)
    server = start_serve(toml='\n[plugins]\nenabled = ["tasks"]\n', files=files, clock=clock)
    first_id, second_id = f"moved@{first_due.isoformat()}", f"moved@{second_due.isoformat()}"
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        clock.wait_for_sleepers()  # let the serving loop arm its first cron sleep before advancing
        before_scan = len(commits(server, "plugin:tasks"))
        clock.advance(seconds=100)  # the first scan boundary past the first due
        wait_for_task_snapshot(server, before_scan)
        first = wait_for_served(server, http, [first_id], 60)
        assert "改期任务" in first[0]["body"] and first_due.isoformat() in first[0]["body"]
        assert "state: pending" in channel_text(server)  # the reminder is stored, not delivered

        # rescheduling through the public API: the old pending is not served at once even
        # though the next scan has not cleaned the stored record yet
        moved = http.patch("/v1/plugins/tasks/tasks",
                           json={"id": "moved", "due_at": second_due.isoformat()})
        assert moved.status_code == 200, moved.text
        stale = served(server, http)
        assert all(record["id"] != first_id for record in stale)

        # the next scan invalidates the stored reminder for the abandoned due time
        before_scan = len(commits(server, "plugin:tasks"))
        clock.advance(seconds=60)  # one scan boundary
        wait_for_task_snapshot(server, before_scan)
        text = channel_text(server)
        assert second_id not in text  # nothing pending for the new due before it passes

        # when the new due time really passes, its own reminder is delivered once
        before_scan = len(commits(server, "plugin:tasks"))
        clock.advance(seconds=120)  # the first scan boundary past the new due
        wait_for_task_snapshot(server, before_scan)
        records = wait_for_served(server, http, [second_id], 60)
        assert [record["id"] for record in records] == [second_id]
        assert "改期任务" in records[0]["body"] and second_due.isoformat() in records[0]["body"]
        assert http.post("/v1/plugins/tasks/notifications", json={"id": second_id}).status_code == 200

    assert save_manifest({
        "first_delivered": {key: first[0][key] for key in ("id", "path")},
        "stored_pending_before_reschedule": True,
        "old_pending_not_served_immediately": all(r["id"] != first_id for r in stale),
        "invalidated_after_the_scan": first_id not in text and second_id not in text,
        "new_due_delivered": [record["id"] for record in records],
        "new_body_has_offset": second_due.isoformat() in records[0]["body"],
        "confirmed": True,
    }) == {
        "first_delivered": {"id": first_id, "path": "Ark 工作区/tasks/moved.md"},
        "stored_pending_before_reschedule": True,
        "old_pending_not_served_immediately": True,
        "invalidated_after_the_scan": True,
        "new_due_delivered": [second_id],
        "new_body_has_offset": True,
        "confirmed": True,
    }


def test_a_hand_edited_title_refreshes_the_pending_reminder_body(start_serve, save_manifest):
    """Delivery, fetch and reconnect all answer from the current task file: after a pending
    reminder exists, a hand edit of the title (through the Core write tool) changes the
    body the receiver is served - the stored body is a fallback for dead tasks, never the
    authority. Invalidation rules (done, deleted, rescheduled) are unchanged: the identity
    is the task ID and its due time, so a title edit stays the same reminder."""
    base = (datetime.now(timezone.utc).replace(microsecond=0)
            + timedelta(seconds=20)).replace(second=0) + timedelta(seconds=20)
    due = base + timedelta(seconds=90)
    files = {"Ark 工作区/tasks/due-task.md": note_text("due-task", "到期任务", "todo", due.isoformat())}
    clock = VirtualClock(base)
    server = start_serve(toml='\n[plugins]\nenabled = ["tasks"]\n', files=files, clock=clock)
    reminder_id = f"due-task@{due.isoformat()}"
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        clock.wait_for_sleepers()  # let the serving loop arm its first cron sleep before advancing
        before_scan = len(commits(server, "plugin:tasks"))
        clock.advance(seconds=100)  # the first scan boundary past the due
        wait_for_task_snapshot(server, before_scan)
        records = wait_for_served(server, http, [reminder_id], 60)
        assert "到期任务" in records[0]["body"]

        # the user renames the task through the Core write tool while the reminder is pending
        edited = mcp(server, "write", {
            "path": "Ark 工作区/tasks/due-task.md",
            "content": note_text("due-task", "改后的任务名", "todo", due.isoformat()),
            "mode": "overwrite"})
        assert not edited.is_error, edited.content

        # the fetch re-asks the producer, so the served body follows the current file at once
        fresh = served(server, http)
        assert [record["id"] for record in fresh] == [reminder_id]
        assert "改后的任务名" in fresh[0]["body"]
        assert "到期任务" not in fresh[0]["body"]

        # the next scan writes the refreshed body into the persisted channel state
        before_scan = len(commits(server, "plugin:tasks"))
        clock.advance(seconds=60)  # one scan boundary
        wait_for_task_snapshot(server, before_scan)
        text = channel_text(server)
        assert reminder_id in text  # same identity: still pending, never re-generated as new

        assert save_manifest({
            "identity_stable_across_title_edit": [record["id"] for record in fresh],
            "fetch_body_follows_current_file": "改后的任务名" in fresh[0]["body"],
            "stored_body_refreshed_by_scan": "改后的任务名" in text and "到期任务" not in text,
        }) == {
            "identity_stable_across_title_edit": [reminder_id],
            "fetch_body_follows_current_file": True,
            "stored_body_refreshed_by_scan": True,
        }


def test_one_scan_covers_many_tasks_and_each_due_confirms_alone(start_serve, save_manifest):
    base = (datetime.now(timezone.utc).replace(microsecond=0)
            + timedelta(seconds=20)).replace(second=0) + timedelta(seconds=20)
    due = base + timedelta(seconds=90)
    files = {f"Ark 工作区/tasks/{name}.md": note_text(name, title, "todo", due.isoformat())
             for name, title in (("task-a", "确认任务"), ("task-b", "完成任务"), ("task-c", "删除任务"))}
    clock = VirtualClock(base)
    server = start_serve(toml='\n[plugins]\nenabled = ["tasks"]\n', files=files, clock=clock)
    ids = [f"{name}@{due.isoformat()}" for name in ("task-a", "task-b", "task-c")]
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        # one scan, three different tasks: each due time gets exactly one reminder, sorted by id
        clock.wait_for_sleepers()  # let the serving loop arm its first cron sleep before advancing
        before_scan = len(commits(server, "plugin:tasks"))
        clock.advance(seconds=100)  # the first scan boundary past the due
        wait_for_task_snapshot(server, before_scan)
        records = wait_for_served(server, http, ids, 60)
        assert [record["id"] for record in records] == sorted(ids)
        assert {record["path"] for record in records} == {
            f"Ark 工作区/tasks/{name}.md" for name in ("task-a", "task-b", "task-c")}

        # confirming one due time retires only that one
        assert http.post("/v1/plugins/tasks/notifications", json={"id": ids[0]}).status_code == 200
        after_one = {record["id"] for record in served(server, http)}
        assert after_one == {ids[1], ids[2]}

        # completing a task and deleting another invalidates their pending reminders at once
        assert http.patch("/v1/plugins/tasks/tasks", json={"id": "task-b", "status": "done"}).status_code == 200
        (server.vault / "Ark 工作区/tasks/task-c.md").unlink()
        assert served(server, http) == []

        # The next scan drops the dead pendings from the persisted state and stays silent after.
        before_scan = len(commits(server, "plugin:tasks"))
        clock.advance(seconds=60)  # one scan boundary
        wait_for_task_snapshot(server, before_scan)
        text = channel_text(server)
        assert "state: pending" not in text
        settled = commits(server, "plugin:tasks")
        clock.advance(seconds=70)  # further scan boundaries over the settled state
        settle()  # the quiet scans write nothing; give a rogue write its chance to show
        later_silent = commits(server, "plugin:tasks") == settled
        assert later_silent
        invalidated_immediately = served(server, http) == []

        # a task created already due reminds at the next scan; undoing the create deletes the
        # file, so the stored pending is refused at once and dropped by the next scan - the
        # current file decides, and the fetch rechecks before anything is served
        created = http.post("/v1/plugins/tasks/tasks",
                            json={"title": "撤销任务", "due_at": due.isoformat()}).json()
        undo_id = f"{created['id']}@{due.isoformat()}"
        # the create snapshot, found by its files (a scan boundary may commit in between)
        create_sha = next(sha for sha, _ in commits(server, "plugin:tasks")
                          if created["path"] in touched_files(server, sha))
        before_scan = len(commits(server, "plugin:tasks"))
        clock.advance(seconds=60)  # the next scan boundary delivers the already-due create
        wait_for_task_snapshot(server, before_scan)
        assert undo_id in {record["id"] for record in wait_for_served(server, http, [undo_id], 60)}
        undone = mcp(server, "undo", {"commit": create_sha[:8]})
        assert not undone.is_error, undone.content
        refused_after_undo = all(record["id"] != undo_id for record in served(server, http))
        before_scan = len(commits(server, "plugin:tasks"))
        clock.advance(seconds=60)  # the next scan drops the dead pending
        wait_for_task_snapshot(server, before_scan)
        after_undo = channel_text(server)

        # clearing the due time of a live pending refuses it at once and drops it at the scan
        cleared = http.post("/v1/plugins/tasks/tasks",
                            json={"title": "清除任务", "due_at": due.isoformat()}).json()
        clear_id = f"{cleared['id']}@{due.isoformat()}"
        clock.advance(seconds=60)  # the next scan delivers the already-due create
        assert clear_id in {record["id"] for record in wait_for_served(server, http, [clear_id], 60)}
        assert http.patch("/v1/plugins/tasks/tasks",
                          json={"id": cleared["id"], "due_at": None}).status_code == 200
        refused_after_clear = all(record["id"] != clear_id for record in served(server, http))
        before_scan = len(commits(server, "plugin:tasks"))
        clock.advance(seconds=60)  # the next scan drops the dead pending
        wait_for_task_snapshot(server, before_scan)
        after_clear = channel_text(server)
        assert "state: pending" not in after_clear

    assert save_manifest({
        "one_reminder_per_task": [record["id"] for record in records],
        "sorted_by_id": [record["id"] for record in records] == sorted(ids),
        "distinct_paths": len({record["path"] for record in records}) == 3,
        "confirm_isolates": sorted(after_one),
        "invalidated_immediately": invalidated_immediately,
        "scan_drops_dead_pendings": "state: pending" not in text and "state: confirmed" in text,
        "later_scans_silent": later_silent,
        "undo_refuses_stored_pending": [refused_after_undo, undo_id not in after_undo],
        "clear_due_invalidates": [refused_after_clear, clear_id not in after_clear],
    }) == {
        "one_reminder_per_task": sorted(ids),
        "sorted_by_id": True,
        "distinct_paths": True,
        "confirm_isolates": [f"task-b@{due.isoformat()}", f"task-c@{due.isoformat()}"],
        "invalidated_immediately": True,
        "scan_drops_dead_pendings": True,
        "later_scans_silent": True,
        "undo_refuses_stored_pending": [True, True],
        "clear_due_invalidates": [True, True],
    }
