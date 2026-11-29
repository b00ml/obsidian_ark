"""Offline recovery through the real service: reconnect, restart catch-up, invalidation.

Every scenario runs a real `ark serve` with the tasks plugin and no chat model - reminder
recovery is deterministic. The scheduler uses the production clock/sleep seam with an
advanceable in-process controller, rebased across stop/start downtime; the Obsidian receiver, doubled by the test receiver that follows the public receiving
protocol (fetch pending under the existing Bearer/Host/Origin rules, deduplicate by the
stable id, confirm by id). A silent receiver is how "Obsidian offline" is expressed: the
service keeps the unconfirmed reminders pending with nobody polling, and a restart of the
service between display and confirmation is the crash boundary the contract allows to
redeliver the same identity.
"""

import subprocess
import time
from datetime import datetime, timedelta, timezone

import httpx
from test_operation_isolation_serve import mcp
from test_reminders_serve import NOTE, channel_text, note_text, served, wait_for_served
from test_restart_catchup_serve import rebase_clock
from test_tasks_create_serve import commits, touched_files
from virtual_clock import VirtualClock, settle

TASKS_DIR = "Ark 工作区/tasks"



def scan_commits(server):
    """Every tasks-plugin scan-run commit by subject, pure handled-through saves included.

    The work-only `commits` view hides a catch-up run whose snapshot is progress only -
    the startup sync may already have rebuilt the context - so the run count for "one
    merged catch-up scan" is observed on the raw run subjects instead."""
    out = subprocess.check_output(["git", "log", "--format=%H%x09%s"], cwd=server.vault, text=True, encoding="utf-8")
    return [tuple(line.split("\t", 1)) for line in out.splitlines()
            if line.endswith("ark(plugin:tasks): scheduled scan")]


def next_boundary_plus(base, minutes, seconds=0):
    return base + timedelta(minutes=minutes, seconds=seconds)


def wait_new_scans(server, baseline, timeout=40):
    """Poll git until a scheduled-scan commit lands after `baseline`. Deliveries can become
    visible (the boot's file-derived state, a receiver poll) before the run's own commit
    does, so the scan count is only read once the commit has settled."""
    deadline = time.time() + timeout
    rows = []
    while time.time() < deadline:
        rows = [row for row in scan_commits(server) if row not in baseline]
        if rows:
            return rows
        time.sleep(0.05)
    return rows


def test_offline_due_stays_pending_then_delivers_once_and_restarts_stay_deduped(
    start_serve, save_manifest
):
    base = (datetime.now(timezone.utc).replace(microsecond=0)
            + timedelta(seconds=20)).replace(second=0) + timedelta(seconds=20)
    first_due, second_due = base + timedelta(seconds=90), base + timedelta(seconds=150)
    files = {
        f"{TASKS_DIR}/p.md": note_text("p-offline", "离线到期一", "todo", first_due.isoformat()),
        f"{TASKS_DIR}/q.md": note_text("q-offline", "离线到期二", "todo", second_due.isoformat()),
    }
    clock = VirtualClock(base)
    server = start_serve(toml='\n[plugins]\nenabled = ["tasks"]\n', files=files, clock=clock)
    p_id, q_id = f"p-offline@{first_due.isoformat()}", f"q-offline@{second_due.isoformat()}"
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        # Let the scheduler register its first wake, then jump beyond both due times while
        # the receiver is offline. Wait on the Git snapshot, not an overlapping route poll.
        clock.wait_for_sleepers()
        startup_scans = scan_commits(server)
        clock.advance_to(base + timedelta(seconds=160))
        assert wait_new_scans(server, startup_scans, timeout=15)
        stored = channel_text(server)
        offline_pending = p_id in stored and q_id in stored and "state: pending" in stored

        # reconnect: the authoritative record delivers each reminder exactly once
        records = served(server, http)
        reconnect_ids = sorted(record["id"] for record in records)

        # one confirmation lands; the other is abandoned between display and confirm -
        # the crash boundary the contract allows to redeliver the same identity
        assert http.post("/v1/plugins/tasks/notifications", json={"id": p_id}).status_code == 200

        # the unconfirmed reminder is redelivered under the same stable id after a restart
        rebase_clock(server, next_boundary_plus(base, 4))
        server.restart()
        settle()  # allow startup catch-up to settle before the receiver polls
        redelivered = wait_for_served(server, http, [q_id], 60)
        redelivered_ids = sorted(record["id"] for record in redelivered)

        # confirming it retires it too: a repeated restart delivers nothing again
        assert http.post("/v1/plugins/tasks/notifications", json={"id": q_id}).status_code == 200
        rebase_clock(server, next_boundary_plus(base, 6))
        server.restart()
        settle()
        after_second_restart = served(server, http)
        channel = channel_text(server)

    assert save_manifest({
        "offline_pending_stored_while_nobody_polled": offline_pending,
        "reconnect_delivered_once": reconnect_ids,
        "confirmed_before_restart": p_id,
        "unconfirmed_redelivered_same_id_after_restart": redelivered_ids,
        "confirmed_stays_retired": p_id not in redelivered_ids,
        "repeated_restart_delivers_nothing": after_second_restart,
        "channel_state_after_both_confirmed": ["state: confirmed" in channel,
                                               "state: pending" not in channel],
    }) == {
        "offline_pending_stored_while_nobody_polled": True,
        "reconnect_delivered_once": sorted([p_id, q_id]),
        "confirmed_before_restart": p_id,
        "unconfirmed_redelivered_same_id_after_restart": [q_id],
        "confirmed_stays_retired": True,
        "repeated_restart_delivers_nothing": [],
        "channel_state_after_both_confirmed": [True, True],
    }


def test_downtime_across_periods_and_dues_catches_up_one_scan_per_valid_task(
    start_serve, save_manifest
):
    base = (datetime.now(timezone.utc).replace(microsecond=0)
            + timedelta(seconds=20)).replace(second=0) + timedelta(seconds=20)
    c_due = base + timedelta(seconds=90)      # reminded and confirmed before the stop
    a_due = base + timedelta(minutes=3)       # passes during the downtime
    b_due = base + timedelta(minutes=4)       # passes during the downtime too
    moved_due = base + timedelta(minutes=9)
    files = {
        f"{TASKS_DIR}/c.md": note_text("c-early", "停机前确认", "todo", c_due.isoformat()),
        f"{TASKS_DIR}/a.md": note_text("a-down", "停机中到期", "todo", a_due.isoformat()),
        f"{TASKS_DIR}/b.md": note_text("b-down", "停机中到期二", "todo", b_due.isoformat()),
        f"{TASKS_DIR}/d.md": note_text("d-done", "停机中完成", "todo", a_due.isoformat()),
        f"{TASKS_DIR}/e.md": note_text("e-moved", "停机中改期", "todo", a_due.isoformat()),
    }
    clock = VirtualClock(base)
    server = start_serve(toml='\n[plugins]\nenabled = ["tasks"]\n', files=files, clock=clock)
    ids = {name: f"{name}@{due.isoformat()}" for name, due in
           (("c-early", c_due), ("a-down", a_due), ("b-down", b_due),
            ("d-done", a_due), ("e-moved", a_due))}
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        clock.wait_for_sleepers()
        baseline = scan_commits(server)
        clock.advance_to(base + timedelta(seconds=100))
        assert wait_new_scans(server, baseline, timeout=15)
        records = wait_for_served(server, http, [ids["c-early"]], 60)
        assert [record["id"] for record in records] == [ids["c-early"]]
        assert http.post("/v1/plugins/tasks/notifications",
                         json={"id": ids["c-early"]}).status_code == 200

        # stop across two cron periods and two task dues; d is completed and e is moved by
        # hand while the service is down (the current file is the authority either way)
        (server.vault / f"{TASKS_DIR}/d.md").write_text(
            note_text("d-done", "停机中完成", "done", a_due.isoformat()), encoding="utf-8")
        (server.vault / f"{TASKS_DIR}/e.md").write_text(
            note_text("e-moved", "停机中改期", "todo", moved_due.isoformat()), encoding="utf-8")
        rebase_clock(server, next_boundary_plus(base, 4, seconds=10))
        server.restart()

        # one merged catch-up: every still-valid due time reminds exactly once (the
        # fold-into-one-run structure is pinned by the pure-logic window decision, the
        # catcher probe and the throttle scenarios). The throttled contract (ticket
        # ui-04) means a quiet catch-up run saves no progress: the cursor legitimately
        # lags the window - the deliveries here are the user-visible behavior, and a
        # later restart re-runs the still-fresh window once, idempotently. The scan-run
        # count the per-run save contract made observable is gone.
        records = wait_for_served(server, http, [ids["a-down"], ids["b-down"]], 60)
        catchup_ids = sorted(record["id"] for record in records)
        schedule_note = mcp(server, "read", {"path": f"{TASKS_DIR}/scheduler.md"})
        handled = None
        if not schedule_note.is_error:
            handled = datetime.fromisoformat(schedule_note.content[0].text.split('"')[1])

    assert save_manifest({
        "confirmed_before_stop": ids["c-early"],
        "catchup_delivered_each_valid_due_once": catchup_ids,
        "confirmed_not_resent": ids["c-early"] not in catchup_ids,
        "completed_during_downtime_not_reminded": ids["d-done"] not in catchup_ids,
        "rescheduled_during_downtime_old_due_not_reminded": ids["e-moved"] not in catchup_ids,
        "cursor_note_readable": handled is not None,
    }) == {
        "confirmed_before_stop": ids["c-early"],
        "catchup_delivered_each_valid_due_once": sorted([ids["a-down"], ids["b-down"]]),
        "confirmed_not_resent": True,
        "completed_during_downtime_not_reminded": True,
        "rescheduled_during_downtime_old_due_not_reminded": True,
        "cursor_note_readable": True,
    }


def test_undoing_the_receipt_and_deleting_the_channel_note_restore_pending(
    start_serve, save_manifest
):
    base = (datetime.now(timezone.utc).replace(microsecond=0)
            + timedelta(seconds=20)).replace(second=0) + timedelta(seconds=20)
    due = base + timedelta(seconds=90)
    files = {f"{TASKS_DIR}/t.md": note_text("t-undo", "撤销待发", "todo", due.isoformat())}
    clock = VirtualClock(base)
    server = start_serve(toml='\n[plugins]\nenabled = ["tasks"]\n', files=files, clock=clock)
    t_id = f"t-undo@{due.isoformat()}"
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        clock.wait_for_sleepers()
        baseline = scan_commits(server)
        clock.advance_to(base + timedelta(seconds=100))
        assert wait_new_scans(server, baseline, timeout=15)
        records = wait_for_served(server, http, [t_id], 60)
        assert [record["id"] for record in records] == [t_id]
        assert http.post("/v1/plugins/tasks/notifications", json={"id": t_id}).status_code == 200
        # the receipt snapshot is the work commit that touches only the channel note
        receipt = next(sha for sha, _ in commits(server, "plugin:tasks")
                       if touched_files(server, sha) == [NOTE])
        receipt_files = touched_files(server, receipt)
        confirmed_before = "state: confirmed" in channel_text(server)

        # undoing the receipt makes the reminder pending again: the same identity is served
        # again, which is the observable "undo may re-pend a delivered reminder"
        undone = mcp(server, "undo", {"commit": receipt[:8]})
        assert not undone.is_error, undone.content
        pending_again = "state: pending" in channel_text(server)
        reserved = [record["id"] for record in served(server, http)]
        assert http.post("/v1/plugins/tasks/notifications", json={"id": t_id}).status_code == 200

        # deleting the channel note loses the receipts; the current task files re-derive
        # the pending state at the next scan
        (server.vault / NOTE).unlink()
        after_delete = served(server, http)
        baseline = scan_commits(server)
        clock.advance(seconds=60)
        assert wait_new_scans(server, baseline, timeout=15)
        rebuilt = wait_for_served(server, http, [t_id], 60)
        rebuilt_ids = [record["id"] for record in rebuilt]
        assert http.post("/v1/plugins/tasks/notifications", json={"id": t_id}).status_code == 200
        channel = channel_text(server)

    assert save_manifest({
        "receipt_snapshot_files": receipt_files,
        "confirmed_before_undo": confirmed_before,
        "undo_restored_pending": pending_again,
        "same_id_reserved_after_undo": reserved,
        "deleted_note_served_nothing": after_delete,
        "rebuilt_from_task_files": rebuilt_ids,
        "reconfirmed_after_rebuild": "state: confirmed" in channel and "state: pending" not in channel,
    }) == {
        "receipt_snapshot_files": [NOTE],
        "confirmed_before_undo": True,
        "undo_restored_pending": True,
        "same_id_reserved_after_undo": [t_id],
        "deleted_note_served_nothing": [],
        "rebuilt_from_task_files": [t_id],
        "reconfirmed_after_rebuild": True,
    }


def test_disabling_cleans_schedule_and_notifications_and_reenabling_rechecks_files(
    start_serve, save_manifest
):
    base = (datetime.now(timezone.utc).replace(microsecond=0)
            + timedelta(seconds=20)).replace(second=0) + timedelta(seconds=20)
    r_due = base + timedelta(seconds=90)
    s_due = base + timedelta(minutes=4)
    files = {f"{TASKS_DIR}/r.md": note_text("r-keep", "停用保留", "todo", r_due.isoformat())}
    clock = VirtualClock(base)
    server = start_serve(toml='\n[plugins]\nenabled = ["tasks"]\n', files=files, clock=clock)
    r_id, s_id = f"r-keep@{r_due.isoformat()}", f"s-new@{s_due.isoformat()}"
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        clock.wait_for_sleepers()
        baseline = scan_commits(server)
        clock.advance_to(base + timedelta(seconds=100))
        assert wait_new_scans(server, baseline, timeout=15)
        records = wait_for_served(server, http, [r_id], 60)
        assert [record["id"] for record in records] == [r_id]
        assert http.post("/v1/plugins/tasks/notifications", json={"id": r_id}).status_code == 200

        # a second task becomes due while the plugin is disabled: nobody may remind it then
        (server.vault / f"{TASKS_DIR}/s.md").write_text(
            note_text("s-new", "停用期间到期", "todo", s_due.isoformat()), encoding="utf-8")
        config = server.vault / "ark.toml"
        enabled = config.read_text(encoding="utf-8")
        config.write_text(enabled.replace('enabled = ["tasks"]', "enabled = []"),
                          encoding="utf-8")
        before_disable = commits(server, "plugin:tasks")
        rebase_clock(server, next_boundary_plus(base, 3))
        server.restart()

        states = {p["name"]: p["state"] for p in http.get("/v1/plugins").json()["plugins"]}
        route_gone = [http.get("/v1/plugins/tasks/notifications").status_code,
                      http.post("/v1/plugins/tasks/notifications", json={"id": r_id}).status_code]
        clock.advance(seconds=130)  # two scan boundaries pass while disabled; the second due lands
        settle(0.5)
        new_rows = [row for row in commits(server, "plugin:tasks") if row not in before_disable]
        disabled_scans = [subject for _, subject in new_rows if subject.endswith("scheduled scan")]
        kept = mcp(server, "read", {"path": f"{TASKS_DIR}/r.md"})
        notes_kept = sorted(path.name for path in (server.vault / TASKS_DIR).glob("*.md"))

        # re-enable: the current files are rechecked and the due-during-downtime task
        # reminds once; the confirmation from before the disable stays retired
        config.write_text(enabled, encoding="utf-8")
        rebase_clock(server, next_boundary_plus(base, 5, seconds=30))
        server.restart()
        records = wait_for_served(server, http, [s_id], 60)
        reenabled_ids = sorted(record["id"] for record in records)
        assert http.post("/v1/plugins/tasks/notifications", json={"id": s_id}).status_code == 200

    assert save_manifest({
        "confirmed_before_disable": r_id,
        "disabled_state": states["tasks"],
        "notification_routes_gone_while_disabled": route_gone,
        "no_scan_ran_while_disabled": disabled_scans,
        "task_notes_readable_while_disabled": not kept.is_error and "停用保留" in kept.content[0].text,
        "notes_kept": ["r.md" in notes_kept, "s.md" in notes_kept],
        "reenable_rechecked_files": reenabled_ids,
        "old_confirmation_stays_retired": r_id not in reenabled_ids,
    }) == {
        "confirmed_before_disable": r_id,
        "disabled_state": "disabled",
        "notification_routes_gone_while_disabled": [404, 404],
        "no_scan_ran_while_disabled": [],
        "task_notes_readable_while_disabled": True,
        "notes_kept": [True, True],
        "reenable_rechecked_files": [s_id],
        "old_confirmation_stays_retired": True,
    }
