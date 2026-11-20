"""Reminder generation and the notification channel's one state rule, as pure logic.

The producer side (tasks plugin) decides which unfinished tasks are due and what their
reminders look like; the channel (host) decides how pending and confirmed records merge
and what shape a notification record has. These supplement the real-service scenarios in
`test_reminders_serve.py`; every rule below was listed as a failure mode before the code.
"""

import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from ark_agent.plugins import channel_records, merge_notifications, notification_records

SPEC = importlib.util.spec_from_file_location(
    "tasks_backend", Path(__file__).resolve().parents[3] / "plugins" / "tasks" / "backend.py")
backend = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(backend)

NOW = datetime(2026, 11, 17, 14, 30, tzinfo=timezone.utc)  # 22:30 in +08:00


def task(id, status, due_at, title=None):
    return {"id": id, "title": title or f"任务 {id}", "status": status,
            "due_at": due_at, "parent": None, "path": f"Ark 工作区/tasks/{id}.md", "body": ""}


def reminder(id, body="正文", path=None, state="pending"):
    return {"id": id, "body": body, "path": path, "state": state}


# --- producer side: which tasks are due, and what the reminder looks like ---

def test_done_undated_and_future_tasks_never_remind():
    records = [
        task("a-done", "done", "2026-11-10T09:00:00+08:00"),
        task("b-nodue", "todo", None),
        task("c-future", "todo", "2026-12-01T09:00:00+08:00"),
        task("d-due", "doing", "2026-11-10T09:00:00+08:00"),
    ]
    assert [t["id"] for t in backend.due_tasks(records, NOW)] == ["d-due"]


def test_the_due_moment_itself_reminds_one_instant_before_does_not():
    due = datetime(2026, 11, 17, 23, 0, tzinfo=timezone(+timedelta(hours=8)))  # 15:00Z
    records = [task("edge", "todo", due.isoformat())]
    assert backend.due_tasks(records, due - timedelta(microseconds=1)) == []
    assert [t["id"] for t in backend.due_tasks(records, due)] == ["edge"]


def test_due_tasks_sort_by_absolute_due_time_then_stable_id_across_offsets():
    records = [
        task("bbb-late", "todo", "2026-11-10T09:00:00+08:00"),    # 01:00Z
        task("aaa-early", "todo", "2026-11-10T01:00:00+00:00"),   # 01:00Z, same absolute moment
        task("mmm-sooner", "todo", "2026-11-09T09:00:00-05:00"),  # 14:00Z the day before
    ]
    assert [t["id"] for t in backend.due_tasks(records, NOW)] == \
        ["mmm-sooner", "aaa-early", "bbb-late"]


def test_reminder_identity_is_the_task_and_its_due_time_and_nothing_else():
    first = task("one", "todo", "2026-11-17T09:00:00+08:00")
    same_again = task("one", "todo", "2026-11-17T09:00:00+08:00")
    moved = task("one", "todo", "2026-11-18T09:00:00+08:00")
    other = task("two", "todo", "2026-11-17T09:00:00+08:00")
    assert backend.reminder_id(first) == backend.reminder_id(same_again)  # stable across scans
    assert backend.reminder_id(first) == "one@2026-11-17T09:00:00+08:00"
    assert backend.reminder_id(first) != backend.reminder_id(moved)      # reschedule = new reminder
    assert backend.reminder_id(first) != backend.reminder_id(other)      # one reminder per task


def test_reminder_body_carries_title_and_due_time_with_its_offset():
    body = backend.render_reminder(task("one", "todo", "2026-11-17T09:00:00+08:00", title="交付评审"))
    assert "交付评审" in body and "2026-11-17T09:00:00+08:00" in body


def test_current_reminders_callback_answers_well_shaped_records():
    """The producer callback runs the real listing path over a fake vault's files."""
    import asyncio

    class FakeVault:
        def paths(self):
            return ["Ark 工作区/tasks/one.md", "Ark 工作区/tasks/context.md"]

        def relative(self, path):
            return path  # the fake already answers vault-relative paths

        async def read(self, path):
            return ("---\nid: one\ntitle: 交付评审\nstatus: todo\n"
                    "due_at: '2026-11-10T09:00:00+08:00'\nparent: null\n---\n说明。\n")

    class FakeCtx:
        vault = FakeVault()

        def clock(self):
            return NOW

    records = asyncio.run(backend.current_reminders(FakeCtx())())
    assert records == [{"id": "one@2026-11-10T09:00:00+08:00",
                        "body": "任务「交付评审」已到截止时间（2026-11-10T09:00:00+08:00）",
                        "path": "Ark 工作区/tasks/one.md"}]
    assert notification_records(records) == records


# --- channel side: the one state rule for pending and confirmed records ---

def test_never_stored_ids_become_pending():
    stored = []
    merged = merge_notifications(stored, notification_records(
        [{"id": "one@due", "body": "正文", "path": "Ark 工作区/tasks/one.md"}]))
    assert merged == [reminder("one@due", "正文", "Ark 工作区/tasks/one.md", state="pending")]


def test_pending_records_survive_while_asserted_and_drop_when_not():
    stored = [reminder("kept@due", state="pending"), reminder("stale@due", state="pending")]
    merged = merge_notifications(stored, notification_records([{"id": "kept@due", "body": "正文", "path": None}]))
    assert merged == [reminder("kept@due", "正文", None, state="pending")]  # stale@due invalidated

    # asserted exactly as stored: the state did not move, so nothing would be written
    same = merge_notifications(stored, notification_records(
        [{"id": "kept@due", "body": "正文", "path": None},
         {"id": "stale@due", "body": "正文", "path": None}]))
    assert same == stored


def test_confirmed_records_stay_retired_whatever_is_asserted_again():
    stored = [reminder("done@due", state="confirmed")]
    merged = merge_notifications(stored, notification_records([{"id": "done@due", "body": "正文", "path": None}]))
    assert merged == stored  # confirmed once: never re-sent for the same task and due

    merged = merge_notifications(stored, notification_records([]))
    assert merged == stored  # and they are not dropped when the task leaves the due set


def test_channel_records_drop_hand_damage_and_duplicate_ids():
    raw = [
        reminder("b@due", state="pending"),
        {"id": "a@due", "body": "缺 path 和 state"},
        reminder("a@due", body="", state="pending"),
        {"id": "a@due", "body": "正文", "path": None, "state": "pending", "extra": 1},
        reminder("a@due", state="pending"),
        "junk",
    ]
    assert channel_records(raw) == [reminder("b@due", state="pending"),
                                    reminder("a@due", state="pending")]
    assert channel_records("not a list") == []


def test_merged_state_is_sorted_by_id():
    stored = [reminder("b@due", state="pending"), reminder("a@due", state="pending")]
    merged = merge_notifications(stored, notification_records(
        [{"id": "a@due", "body": "正文", "path": None}, {"id": "b@due", "body": "正文", "path": None}]))
    assert merged == [reminder("a@due", "正文", None, state="pending"),
                      reminder("b@due", "正文", None, state="pending")]


def test_producer_records_are_refused_unless_exactly_id_body_and_path():
    good = {"id": "one@due", "body": "正文", "path": None}
    for broken in (
        ["not a dict"],
        [{"id": "one@due", "body": "正文"}],                            # missing path
        [{"id": "one@due", "body": "正文", "path": None, "extra": 1}],  # extra key
        [{"id": "", "body": "正文", "path": None}],                     # empty id
        [{"id": 7, "body": "正文", "path": None}],                      # typed id
        [{"id": "one@due", "body": "", "path": None}],                  # empty body
        [{"id": "one@due", "body": "正文", "path": 5}],                 # typed path
        [good, dict(good)],                                             # duplicate id
        "not a list",                                                   # non-list answer
    ):
        with pytest.raises(ValueError):
            notification_records(broken)


def test_start_at_is_neither_a_reminder_nor_a_today_signal():
    """The start window is board metadata only: due_at stays the single reminder time and
    the today/overdue split never reads it (ticket ui-04 keeps the reminder contract)."""
    stamped = {**task("cross-day", "todo", None), "start_at": "2026-11-01T09:00:00+08:00"}
    due = {**task("cross-day", "todo", "2026-11-17T14:31:00+08:00"), "start_at": "2026-11-01T09:00:00+08:00"}
    assert backend.due_tasks([stamped], NOW) == []  # no due time, no reminder - start_at is not one
    assert [r["id"] for r in backend.due_tasks([due], NOW)] == ["cross-day"]
    assert backend.today_lists([stamped, due], NOW) == {"today": [], "overdue": [due]}
