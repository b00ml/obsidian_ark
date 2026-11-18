"""Due reminders over the real service: delivery, confirmation, invalidation, dedup.

All scenarios run a real `ark serve` with the tasks plugin and no chat model - reminders
are a deterministic feature. The only doubled boundary is time itself (`ARK_CLOCK_BASE`,
docs/testing.md): the serving clock starts at the base and advances at real speed, so a
real minute-level scan crosses the due moment on demand. The Obsidian receiver is doubled
by the test receiver: an HTTP client that follows the public receiving protocol (fetch
pending under the existing Bearer/Host/Origin rules, deduplicate by id, confirm by id).
"""

import time
from datetime import datetime, timedelta, timezone

import httpx
from test_operation_isolation_serve import mcp
from test_tasks_create_serve import commits, touched_files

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
        time.sleep(4)
    raise AssertionError(f"never served {wanted}, last: {seen}")


def channel_text(server):
    result = mcp(server, "read", {"path": NOTE})
    assert not result.is_error, result.content
    return result.content[0].text


def wait_channel_until(server, gone=None, present=None, timeout=100):
    """One scan boundary later the persisted channel state has moved (or not)."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        text = channel_text(server)
        moved = (gone or "").lower() not in text.lower() and all(marker in text for marker in (present or []))
        if moved:
            return text
        time.sleep(4)
    raise AssertionError(f"channel never settled: gone={gone!r} present={present!r}, last: {text}")


def test_a_real_due_delivers_once_and_the_confirmation_retires_it(start_serve, save_manifest):
    base = (datetime.now(timezone.utc).replace(microsecond=0)
            + timedelta(seconds=20)).replace(second=0) + timedelta(seconds=20)
    due = base + timedelta(seconds=90)
    files = {"Ark 工作区/tasks/due-task.md": note_text("due-task", "到期任务", "todo", due.isoformat())}
    server = start_serve(toml='\n[plugins]\nenabled = ["tasks"]\n',
                         env=f"ARK_CLOCK_BASE={base.isoformat()}\n", files=files)
    reminder_id = f"due-task@{due.isoformat()}"
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        # armed at startup: the route answers, and a not-yet-due task reminds nothing
        assert served(server, http) == []
        assert not (server.vault / NOTE).exists()
        startup = commits(server, "plugin:tasks")
        assert len(startup) == 1
        assert touched_files(server, startup[0][0]) == ["Ark 工作区/tasks/context.md"]

        # the scan after the real due moment delivers one reminder with the stable identity;
        # the run's snapshot also carries its scheduler.md handled-through save (catch-up)
        records = wait_for_served(server, http, [reminder_id], 260)
        assert len(records) == 1
        assert records[0]["id"] == reminder_id
        assert "到期任务" in records[0]["body"] and due.isoformat() in records[0]["body"]
        assert records[0]["path"] == "Ark 工作区/tasks/due-task.md"
        generated = commits(server, "plugin:tasks")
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
        time.sleep((base - datetime.now(timezone.utc)).total_seconds() % 60 + 80)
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
    server = start_serve(toml='\n[plugins]\nenabled = ["tasks"]\n',
                         env=f"ARK_CLOCK_BASE={base.isoformat()}\n", files=files)
    first_id, second_id = f"moved@{first_due.isoformat()}", f"moved@{second_due.isoformat()}"
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        first = wait_for_served(server, http, [first_id], 260)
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
        text = wait_channel_until(server, gone=first_id, timeout=120)
        assert second_id not in text  # nothing pending for the new due before it passes

        # when the new due time really passes, its own reminder is delivered once
        records = wait_for_served(server, http, [second_id], 260)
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
    server = start_serve(toml='\n[plugins]\nenabled = ["tasks"]\n',
                         env=f"ARK_CLOCK_BASE={base.isoformat()}\n", files=files)
    reminder_id = f"due-task@{due.isoformat()}"
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        records = wait_for_served(server, http, [reminder_id], 260)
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
        text = wait_channel_until(server, gone="到期任务", present=["改后的任务名"], timeout=120)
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
    server = start_serve(toml='\n[plugins]\nenabled = ["tasks"]\n',
                         env=f"ARK_CLOCK_BASE={base.isoformat()}\n", files=files)
    ids = [f"{name}@{due.isoformat()}" for name in ("task-a", "task-b", "task-c")]
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        # one scan, three different tasks: each due time gets exactly one reminder, sorted by id
        records = wait_for_served(server, http, ids, 260)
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

        # the next scan drops the dead pendings from the persisted state and stays silent after
        text = wait_channel_until(server, gone=ids[1], present=["state: confirmed"], timeout=120)
        assert "state: pending" not in text
        settled = commits(server, "plugin:tasks")
        time.sleep((base - datetime.now(timezone.utc)).total_seconds() % 60 + 80)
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
        assert undo_id in {record["id"] for record in wait_for_served(server, http, [undo_id], 260)}
        undone = mcp(server, "undo", {"commit": create_sha[:8]})
        assert not undone.is_error, undone.content
        refused_after_undo = all(record["id"] != undo_id for record in served(server, http))
        after_undo = wait_channel_until(server, gone=undo_id, present=["state: confirmed"], timeout=120)

        # clearing the due time of a live pending refuses it at once and drops it at the scan
        cleared = http.post("/v1/plugins/tasks/tasks",
                            json={"title": "清除任务", "due_at": due.isoformat()}).json()
        clear_id = f"{cleared['id']}@{due.isoformat()}"
        assert clear_id in {record["id"] for record in wait_for_served(server, http, [clear_id], 260)}
        assert http.patch("/v1/plugins/tasks/tasks",
                          json={"id": cleared["id"], "due_at": None}).status_code == 200
        refused_after_clear = all(record["id"] != clear_id for record in served(server, http))
        after_clear = wait_channel_until(server, gone=clear_id, present=["state: confirmed"], timeout=120)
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
