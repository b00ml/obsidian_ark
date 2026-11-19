"""The weekly/monthly review notes through the real service: boundaries, restarts, undo.

Every scenario runs a real `ark serve` and observes what a user observes: the review
notes in `reviews/`, git snapshots attributed to `plugin:tasks`, the task queries and
the plugin status. The only doubled boundary is the clock, re-based per boot through the
documented ARK_CLOCK_BASE test seam (docs/testing.md) by editing the vault `.env`; the
completed times are hand-written fixture frontmatter, so the covered periods are exact.
"""

import json
import re
import subprocess
import time
from datetime import datetime, timezone

import httpx
import yaml
from test_operation_isolation_serve import mcp
from test_restart_catchup_serve import rebase_clock
from test_tasks_create_serve import commits, touched_files

BASE_SUNDAY = datetime(2026, 11, 29, 23, 58, tzinfo=timezone.utc)  # Sunday; the weekly fire is Monday 00:03Z
MONDAY_EARLY = datetime(2026, 11, 30, 0, 1, tzinfo=timezone.utc)   # two real minutes before the Monday 00:03 fire
MONDAY_AFTER = datetime(2026, 11, 30, 0, 5, tzinfo=timezone.utc)   # past the boundary, before the month edge
TASKS_TOML = '\n[plugins]\nenabled = ["tasks"]\n'

W48 = "Ark 工作区/tasks/reviews/2026-W48.md"
W49 = "Ark 工作区/tasks/reviews/2026-W49.md"
MONTH11 = "Ark 工作区/tasks/reviews/2026-11.md"
SCHEDULER_NOTE = "Ark 工作区/tasks/scheduler.md"


def note_text(id, title, status, due_at=None, completed_at=None):
    due = "null" if due_at is None else f"'{due_at}'"
    stamp = "null" if completed_at is None else f"'{completed_at}'"
    return (f"---\nid: {id}\ntitle: {title}\nstatus: {status}\ndue_at: {due}\n"
            f"parent: null\ncompleted_at: {stamp}\n---\n{title} 的说明。\n")


WEEK_FILES = {
    "Ark 工作区/tasks/week-one.md": note_text("week-one", "周内交付", "done",
                                             "2026-12-15T09:00:00+08:00", "2026-11-25T18:00:00+08:00"),
    # the UTC instant is Monday Nov 30 03:00Z, but the stamp's own -05:00 date is Sunday
    # Nov 29: the ended week owns it
    "Ark 工作区/tasks/carry-in.md": note_text("carry-in", "偏移归入", "done",
                                             None, "2026-11-29T22:00:00-05:00"),
    # the UTC instant is Sunday Nov 29 11:00Z, but the stamp's own +14:00 date is Monday
    # Nov 30: the new week owns it, not the ended one
    "Ark 工作区/tasks/carry-out.md": note_text("carry-out", "偏移排除", "done",
                                              None, "2026-11-30T01:00:00+14:00"),
    "Ark 工作区/tasks/earlier.md": note_text("earlier", "更早完成", "done",
                                            None, "2026-11-10T09:00:00+08:00"),
    "Ark 工作区/tasks/nostamp.md": note_text("nostamp", "手工完成无戳", "done"),
    "Ark 工作区/tasks/late-one.md": note_text("late-one", "早已逾期", "todo", "2026-11-20T18:00:00+08:00"),
    "Ark 工作区/tasks/doing-one.md": note_text("doing-one", "进行中事项", "doing", "2026-12-15T09:00:00+08:00"),
    "Ark 工作区/tasks/nodue-one.md": note_text("nodue-one", "无截止事项", "todo"),
    # a task-shaped decoy inside the reserved directory must never become a task
    "Ark 工作区/tasks/reviews/decoy.md": note_text("decoy", "混入的假任务", "todo", "2026-11-01T00:00:00+08:00"),
}

MONTH_FILES = {
    "Ark 工作区/tasks/nov-one.md": note_text("nov-one", "十一月交付", "done",
                                            None, "2026-11-20T10:00:00+08:00"),
    "Ark 工作区/tasks/dec-one.md": note_text("dec-one", "十二月交付", "done",
                                            None, "2026-12-01T09:00:00+08:00"),
    "Ark 工作区/tasks/late-two.md": note_text("late-two", "十一月逾期", "todo", "2026-11-25T18:00:00+08:00"),
    "Ark 工作区/tasks/pending-two.md": note_text("pending-two", "十二月到期", "todo", "2026-12-20T09:00:00+08:00"),
}


def wait_for_anchors(server, timeout=60):
    """Boot 1 is settled only once every catch_up registration has anchored its handled
    moment (three `progress` commits in git): restarting earlier would kill the setup
    mid-flight and the next boot would read a fresh registration that replays nothing."""
    wanted = ("scheduled scan progress", "scheduled reviews-weekly progress",
              "scheduled reviews-monthly progress")
    deadline = time.time() + timeout
    while time.time() < deadline:
        log = subprocess.check_output(["git", "log", "--format=%s"], cwd=server.vault, text=True)
        if all(w in log for w in wanted):
            return
        time.sleep(1)
    raise AssertionError(f"startup anchors never settled: {log}")


def wait_for_note(server, path, timeout=120):
    deadline = time.time() + timeout
    while time.time() < deadline:
        file = server.vault / path
        if file.is_file():
            return file.read_text(encoding="utf-8")
        time.sleep(2)
    raise AssertionError(f"{path} never appeared")


def review_rows(server, path):
    return [sha for sha, _ in commits(server, "plugin:tasks") if path in touched_files(server, sha)]


def wait_for_review_row(server, path, count=1, timeout=90):
    """A note seen on disk may still precede its snapshot commit; wait for the rows."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        rows = review_rows(server, path)
        if len(rows) >= count:
            return rows
        time.sleep(2)
    raise AssertionError(f"only {len(review_rows(server, path))} of {count} review snapshots for {path}")


def note_props(text):
    return yaml.safe_load(text.split("---", 2)[1])


def note_body(text):
    return text.split("---", 2)[2]


def no_scheduled_failures(server):
    return "scheduled task" not in server.log.read_text(errors="replace")


def rewind_schedule(server, schedule_id, moment):
    """The stored handled-through moment is authoritative Markdown (m2b-07): rewinding it
    below the boundary makes the next boot catch the same period up exactly once."""
    note = server.vault / SCHEDULER_NOTE
    props = yaml.safe_load(note.read_text(encoding="utf-8").split("---", 2)[1])
    props[schedule_id] = moment.isoformat()
    note.write_text("---\n" + yaml.safe_dump(props, sort_keys=False, allow_unicode=True) + "---\n",
                    encoding="utf-8", newline="\n")


def test_a_repeated_generation_over_unchanged_content_writes_nothing(start_serve, save_manifest):
    server = start_serve(toml=TASKS_TOML, env=f"ARK_CLOCK_BASE={MONDAY_EARLY.isoformat()}\n", files=WEEK_FILES)
    note = wait_for_note(server, W48, timeout=240)  # the ordinary Monday 00:03 fire (clock, real minutes)
    rows = wait_for_review_row(server, W48)
    rows_before = commits(server, "plugin:tasks")

    # the stored handled-through moment is the authority: rewound below the boundary, the
    # next boot catches the same period up once - and the unchanged body must write nothing
    rewind_schedule(server, "reviews-weekly", datetime(2026, 11, 30, 0, 2, tzinfo=timezone.utc))
    rebase_clock(server, datetime(2026, 11, 30, 0, 5, 30, tzinfo=timezone.utc))
    server.restart()
    time.sleep(25)
    note_after = (server.vault / W48).read_text(encoding="utf-8")
    rows_after = commits(server, "plugin:tasks")

    assert save_manifest({
        "ordinary_fire_snapshot_files": touched_files(server, rows[0]),
        "ordinary_fire_exactly_one": len(rows),
        "rows_unchanged_after_regen": rows_after == rows_before,
        "note_unchanged_after_regen": note_after == note,
        "review_snapshots_after_regen": len(review_rows(server, W48)),
        "no_scheduled_failures": no_scheduled_failures(server),
    }) == {
        "ordinary_fire_snapshot_files": sorted([W48, SCHEDULER_NOTE]),
        "ordinary_fire_exactly_one": 1,
        "rows_unchanged_after_regen": True,
        "note_unchanged_after_regen": True,
        "review_snapshots_after_regen": 1,
        "no_scheduled_failures": True,
    }


def test_a_hand_edited_review_body_is_regenerated_exactly_once(start_serve, save_manifest):
    server = start_serve(toml=TASKS_TOML, env=f"ARK_CLOCK_BASE={BASE_SUNDAY.isoformat()}\n", files=WEEK_FILES)
    wait_for_anchors(server)
    rebase_clock(server, MONDAY_AFTER)
    server.restart()
    note = wait_for_note(server, W48)
    (sha,) = wait_for_review_row(server, W48)

    # the stored body is authoritative Markdown read back through the public vault
    # face: a hand edit is compared against the deterministic body and corrected by
    # exactly one regeneration on the next catch-up run
    damaged = note.replace("## 本周期完成", "## 手改过的标题\n\n## 本周期完成", 1)
    (server.vault / W48).write_text(damaged, encoding="utf-8", newline="\n")
    rewind_schedule(server, "reviews-weekly", datetime(2026, 11, 30, 0, 2, tzinfo=timezone.utc))
    rebase_clock(server, datetime(2026, 11, 30, 0, 6, tzinfo=timezone.utc))
    server.restart()
    rows = wait_for_review_row(server, W48, count=2)  # the regeneration's snapshot first...
    restored = (server.vault / W48).read_text(encoding="utf-8")  # ...then the file it carries
    time.sleep(15)
    settled = (server.vault / W48).read_text(encoding="utf-8")

    assert save_manifest({
        "hand_edit_left_the_file": restored != damaged and "手改过的标题" not in restored,
        "body_restored": note_body(restored) == note_body(note),
        "stamp_is_new": note_props(restored)["generated_at"] != note_props(note)["generated_at"],
        "exactly_one_regeneration": len(rows) == 2,
        "settled_no_further_write": settled == restored,
        "no_scheduled_failures": no_scheduled_failures(server),
    }) == {
        "hand_edit_left_the_file": True,
        "body_restored": True,
        "stamp_is_new": True,
        "exactly_one_regeneration": True,
        "settled_no_further_write": True,
        "no_scheduled_failures": True,
    }


def test_monthly_catchup_across_the_month_boundary_generates_exactly_once(start_serve, save_manifest):
    base = datetime(2026, 11, 30, 23, 58, tzinfo=timezone.utc)  # Monday; the monthly fire is Dec 1 00:07Z
    server = start_serve(toml=TASKS_TOML, env=f"ARK_CLOCK_BASE={base.isoformat()}\n", files=MONTH_FILES)
    wait_for_anchors(server)
    time.sleep(10)  # the monthly boundary is nine clock-minutes away: first enable replays nothing
    first_enable_replayed_nothing = not (server.vault / MONTH11).is_file()

    rebase_clock(server, datetime(2026, 12, 1, 0, 8, tzinfo=timezone.utc))  # the downtime spans the month edge
    server.restart()
    note = wait_for_note(server, MONTH11)
    rows = wait_for_review_row(server, MONTH11)
    time.sleep(25)  # the next monthly fire is a month away (clock); the weekly one is Dec 7
    settled = (server.vault / MONTH11).read_text(encoding="utf-8")
    reviews_dir = sorted(p.name for p in (server.vault / "Ark 工作区/tasks/reviews").glob("*.md"))

    assert save_manifest({
        "first_enable_replayed_nothing": first_enable_replayed_nothing,
        "has_title": "# 2026-11 任务月报" in note,
        "has_range": "覆盖 2026-11-01 至 2026-11-30。" in note,
        "has_stats": "本周期完成 1 · 当前逾期 1 · 当前未完成 2" in note,
        "completed_line": "[[nov-one|十一月交付]]（完成于 2026-11-20）" in note,
        "december_done_excluded": "十二月交付" not in note,
        "overdue_line": "[[late-two|十一月逾期]]（截止 2026-11-25T18:00:00+08:00）" in note,
        "pending_line": "[todo] [[pending-two|十二月到期]]（截止 2026-12-20T09:00:00+08:00）" in note,
        "generation_snapshots": len(rows),
        "snapshot_files": touched_files(server, rows[0]),
        "settled_still_exactly_one": [len(review_rows(server, MONTH11)), settled == note],
        "reviews_directory": reviews_dir,
        "no_scheduled_failures": no_scheduled_failures(server),
    }) == {
        "first_enable_replayed_nothing": True,
        "has_title": True,
        "has_range": True,
        "has_stats": True,
        "completed_line": True,
        "december_done_excluded": True,
        "overdue_line": True,
        "pending_line": True,
        "generation_snapshots": 1,
        "snapshot_files": sorted([MONTH11, SCHEDULER_NOTE]),
        "settled_still_exactly_one": [1, True],
        "reviews_directory": ["2026-11.md"],
        "no_scheduled_failures": True,
    }


def test_a_disabled_plugin_stops_generating_keeps_notes_and_reenabling_catches_up(
    start_serve, save_manifest
):
    server = start_serve(toml=TASKS_TOML, env=f"ARK_CLOCK_BASE={BASE_SUNDAY.isoformat()}\n", files=WEEK_FILES)
    wait_for_anchors(server)
    rebase_clock(server, MONDAY_AFTER)  # the catch-up generates the ended week first
    server.restart()
    w48 = wait_for_note(server, W48)
    wait_for_review_row(server, W48)
    rows_before_disable = len(commits(server, "plugin:tasks"))

    config = server.vault / "ark.toml"  # disable: the registrations must go, the notes must stay
    config.write_text(config.read_text(encoding="utf-8").replace('["tasks"]', "[]"), encoding="utf-8")
    rebase_clock(server, datetime(2026, 12, 7, 0, 5, tzinfo=timezone.utc))  # two boundaries would be due
    server.restart()
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        states = {p["name"]: p["state"] for p in http.get("/v1/plugins").json()["plugins"]}
    time.sleep(15)
    w48_kept = (server.vault / W48).read_text(encoding="utf-8") == w48
    nothing_new_while_disabled = (not (server.vault / W49).is_file()
                                  and not (server.vault / MONTH11).is_file())
    rows_while_disabled = len(commits(server, "plugin:tasks")) == rows_before_disable

    config.write_text(config.read_text(encoding="utf-8").replace("[]", '["tasks"]'), encoding="utf-8")
    server.restart()  # the clock restarts at Dec 7 00:05 from .env: both periods were missed
    w49 = wait_for_note(server, W49)
    month = wait_for_note(server, MONTH11)
    w49_rows = wait_for_review_row(server, W49)
    month_rows = wait_for_review_row(server, MONTH11)
    w48_kept_after = (server.vault / W48).read_text(encoding="utf-8") == w48

    assert save_manifest({
        "disabled_state": states["tasks"],
        "w48_kept_while_disabled": w48_kept,
        "nothing_new_while_disabled": nothing_new_while_disabled,
        "rows_while_disabled_unchanged": rows_while_disabled,
        "w49_weekly_catchup": ["[[carry-out|偏移排除]]（完成于 2026-11-30）" in w49,
                               "本周期完成 1 · 当前逾期 1 · 当前未完成 3" in w49],
        "month_catchup": ["[[earlier|更早完成]]（完成于 2026-11-10）" in month,
                          "[[week-one|周内交付]]（完成于 2026-11-25）" in month,
                          "[[carry-out|偏移排除]]（完成于 2026-11-30）" in month,
                          "[[carry-in|偏移归入]]（完成于 2026-11-29）" in month,
                          "本周期完成 4 · 当前逾期 1 · 当前未完成 3" in month],
        "catchup_snapshots_exactly_one_each": [len(w49_rows), len(month_rows)],
        "w48_kept_after_reenable": w48_kept_after,
        "no_scheduled_failures": no_scheduled_failures(server),
    }) == {
        "disabled_state": "disabled",
        "w48_kept_while_disabled": True,
        "nothing_new_while_disabled": True,
        "rows_while_disabled_unchanged": True,
        "w49_weekly_catchup": [True, True],
        "month_catchup": [True, True, True, True, True],
        "catchup_snapshots_exactly_one_each": [1, 1],
        "w48_kept_after_reenable": True,
        "no_scheduled_failures": True,
    }


def test_undo_restores_the_snapshot_that_carries_the_review_file(start_serve, save_manifest):
    server = start_serve(toml=TASKS_TOML, env=f"ARK_CLOCK_BASE={BASE_SUNDAY.isoformat()}\n", files=WEEK_FILES)
    wait_for_anchors(server)
    rebase_clock(server, MONDAY_AFTER)
    server.restart()
    note = wait_for_note(server, W48)
    (sha,) = wait_for_review_row(server, W48)

    undone = mcp(server, "undo", {"commit": sha[:8]})
    file_removed = not (server.vault / W48).is_file()
    task_notes_kept = all((server.vault / f"Ark 工作区/tasks/{name}.md").is_file()
                          for name in ("week-one", "carry-in", "late-one"))

    rebase_clock(server, datetime(2026, 11, 30, 0, 6, tzinfo=timezone.utc))
    server.restart()  # the undo reverted the handled moment too: one catch-up run regenerates
    restored = wait_for_note(server, W48)
    wait_for_review_row(server, W48, count=2)

    assert save_manifest({
        "undo_accepted": not undone.is_error,
        "file_removed_by_undo": file_removed,
        "task_notes_kept": task_notes_kept,
        "restored_body_identical": note_body(restored) == note_body(note),
        "restored_stamp_is_new": note_props(restored)["generated_at"] != note_props(note)["generated_at"],
        "no_scheduled_failures": no_scheduled_failures(server),
    }) == {
        "undo_accepted": True,
        "file_removed_by_undo": True,
        "task_notes_kept": True,
        "restored_body_identical": True,
        "restored_stamp_is_new": True,
        "no_scheduled_failures": True,
    }


def test_weekly_catchup_across_the_boundary_generates_exactly_once(start_serve, save_manifest):
    server = start_serve(toml=TASKS_TOML, env=f"ARK_CLOCK_BASE={BASE_SUNDAY.isoformat()}\n", files=WEEK_FILES)
    wait_for_anchors(server)
    time.sleep(10)  # well before the Monday 00:03 fire (clock): the first enable replays nothing
    first_enable_replayed_nothing = not (server.vault / W48).is_file()

    rebase_clock(server, MONDAY_AFTER)  # the downtime spans the weekly boundary
    server.restart()
    note = wait_for_note(server, W48)
    review_rows_one = wait_for_review_row(server, W48)
    time.sleep(25)  # scan boundaries pass; the next weekly fire is a week away (clock)
    note_after_settling = (server.vault / W48).read_text(encoding="utf-8")
    review_rows_settled = review_rows(server, W48)

    listed = mcp(server, "tasks_list_tasks", {})
    tasks = json.loads(listed.content[0].text)
    ids = [t["id"] for t in tasks["tasks"]]
    today = json.loads(mcp(server, "tasks_today", {}).content[0].text)

    assert save_manifest({
        "first_enable_replayed_nothing": first_enable_replayed_nothing,
        "has_title": "# 2026-W48 任务周报" in note,
        "has_range": "覆盖 2026-11-23 至 2026-11-29。" in note,
        "has_stats": "本周期完成 2 · 当前逾期 1 · 当前未完成 3" in note,
        "completed_lines": ["[[week-one|周内交付]]（完成于 2026-11-25）" in note,
                            "[[carry-in|偏移归入]]（完成于 2026-11-29）" in note],
        "overdue_line": "[[late-one|早已逾期]]（截止 2026-11-20T18:00:00+08:00）" in note,
        "pending_lines": ["[doing] [[doing-one|进行中事项]]（截止 2026-12-15T09:00:00+08:00）" in note,
                          "[todo] [[nodue-one|无截止事项]]" in note],
        "excluded_titles_absent": all(title not in note for title in
                                      ("偏移排除", "更早完成", "手工完成无戳", "混入的假任务")),
        "caliber_note": "## 口径" in note and "缺失 `completed_at`" in note,
        "stamp_has_offset": datetime.fromisoformat(
            re.search(r"generated_at: '([^']+)'", note).group(1)).utcoffset() is not None,
        "generation_snapshots": len(review_rows_one),
        "snapshot_files": touched_files(server, review_rows_one[0]),
        "settled_still_exactly_one": [len(review_rows_settled), note_after_settling == note],
        "listed_ids": ids,
        "problems": tasks["problems"],
        "decoy_not_in_today": [t["id"] for group in today.values() for t in group],
        "no_scheduled_failures": no_scheduled_failures(server),
    }) == {
        "first_enable_replayed_nothing": True,
        "has_title": True,
        "has_range": True,
        "has_stats": True,
        "completed_lines": [True, True],
        "overdue_line": True,
        "pending_lines": [True, True],
        "excluded_titles_absent": True,
        "caliber_note": True,
        "stamp_has_offset": True,
        "generation_snapshots": 1,
        "snapshot_files": sorted([W48, SCHEDULER_NOTE]),
        "settled_still_exactly_one": [1, True],
        "listed_ids": ["carry-in", "carry-out", "doing-one", "earlier", "late-one",
                       "nodue-one", "nostamp", "week-one"],
        "problems": [],
        "decoy_not_in_today": ["late-one"],
        "no_scheduled_failures": True,
    }
