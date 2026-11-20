"""The manually generated review notes through the real service: week, month, year.

Ticket ui-04 removed the scheduled `reviews-weekly` / `reviews-monthly` registrations:
reviews are generated on demand via `POST /v1/plugins/tasks/reviews` with
`{"period": "week" | "month" | "year"}`, computed at the serving clock's current moment -
week and month cover the period that has just fully ended (the口径 the scheduled runs
used, so a click after the boundary reproduces exactly what the automation wrote), and
the year covers the current year as a regenerable snapshot. Every scenario runs a real
`ark serve`; the clock is re-based per boot through the documented ARK_CLOCK_BASE seam
(docs/testing.md), the completed times are hand-written fixture frontmatter, so the
covered periods are exact.
"""

import re
import subprocess
import time
from datetime import datetime, timezone

import httpx
import yaml
from test_operation_isolation_serve import mcp
from test_restart_catchup_serve import rebase_clock
from test_tasks_create_serve import commits, touched_files

BASE_SUNDAY = datetime(2026, 11, 29, 23, 58, tzinfo=timezone.utc)  # the weekly fire used to be Monday 00:03Z
MONDAY_AFTER = datetime(2026, 11, 30, 0, 5, tzinfo=timezone.utc)   # past that boundary...
MONTH_EDGE = datetime(2026, 12, 1, 0, 8, tzinfo=timezone.utc)      # ...and past the month edge
TASKS_TOML = '\n[plugins]\nenabled = ["tasks"]\n'

W48 = "Ark 工作区/tasks/reviews/2026-W48.md"
MONTH11 = "Ark 工作区/tasks/reviews/2026-11.md"
YEAR = "Ark 工作区/tasks/reviews/2026.md"
HAND_PLACED = "Ark 工作区/tasks/reviews/hand-placed.md"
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
}

MONTH_FILES = {
    "Ark 工作区/tasks/nov-one.md": note_text("nov-one", "十一月交付", "done",
                                            None, "2026-11-20T10:00:00+08:00"),
    "Ark 工作区/tasks/dec-one.md": note_text("dec-one", "十二月交付", "done",
                                            None, "2026-12-01T09:00:00+08:00"),
    "Ark 工作区/tasks/late-two.md": note_text("late-two", "十一月逾期", "todo", "2026-11-25T18:00:00+08:00"),
    "Ark 工作区/tasks/pending-two.md": note_text("pending-two", "十二月到期", "todo", "2026-12-20T09:00:00+08:00"),
}

ALL_FILES = {**WEEK_FILES, **MONTH_FILES,
             HAND_PLACED: "# 手工放置的回顾\n\n这张笔记不属于插件。\n"}


def wait_for_scan_anchor(server, timeout=60):
    """Boot is settled once the scan registration has anchored its handled moment; with
    the throttled contract that is the boot's only progress commit."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        log = subprocess.check_output(["git", "log", "--format=%s"], cwd=server.vault, text=True)
        if "scheduled scan progress" in log:
            return
        time.sleep(1)
    raise AssertionError(f"the scan anchor never settled: {log}")


def wait_for_review_row(server, path, count=1, timeout=90):
    """A note seen on disk may still precede its snapshot commit; wait for the rows."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        rows = [sha for sha, _ in commits(server, "plugin:tasks") if path in touched_files(server, sha)]
        if len(rows) >= count:
            return rows
        time.sleep(2)
    raise AssertionError(f"only {len(rows)} of {count} review snapshots for {path}")


def note_props(text):
    return yaml.safe_load(text.split("---", 2)[1])


def note_body(text):
    return text.split("---", 2)[2]


def generate(http, period):
    return http.post("/v1/plugins/tasks/reviews", json={"period": period})


def test_manual_generation_week_month_year_at_the_serving_clock(start_serve, save_manifest):
    server = start_serve(toml=TASKS_TOML, env=f"ARK_CLOCK_BASE={MONTH_EDGE.isoformat()}\n",
                         files=ALL_FILES)
    wait_for_scan_anchor(server)
    hand_before = (server.vault / HAND_PLACED).read_text(encoding="utf-8")
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        week = generate(http, "week")
        assert week.status_code == 200, week.text
        month = generate(http, "month")
        assert month.status_code == 200, month.text
        year = generate(http, "year")
        assert year.status_code == 200, year.text
        week_note = (server.vault / W48).read_text(encoding="utf-8")
        month_note = (server.vault / MONTH11).read_text(encoding="utf-8")
        year_note = (server.vault / YEAR).read_text(encoding="utf-8")
        week_row = wait_for_review_row(server, W48)

    assert save_manifest({
        "week_path": week.json()["path"],
        "week_title": "# 2026-W48 任务周报" in week_note,
        "week_range": "覆盖 2026-11-23 至 2026-11-29。" in week_note,
        "week_stats": "本周期完成 2 · 当前逾期 2 · 当前未完成 5" in week_note,
        "week_completed": ["[[week-one|周内交付]]（完成于 2026-11-25）" in week_note,
                           "[[carry-in|偏移归入]]（完成于 2026-11-29）" in week_note],
        "week_carry_out_excluded": "偏移排除" not in week_note,
        "week_overdue": ["[[late-one|早已逾期]]（截止 2026-11-20T18:00:00+08:00）" in week_note,
                         "[[late-two|十一月逾期]]（截止 2026-11-25T18:00:00+08:00）" in week_note],
        "week_pending": ["[doing] [[doing-one|进行中事项]]（截止 2026-12-15T09:00:00+08:00）" in week_note,
                         "[todo] [[pending-two|十二月到期]]（截止 2026-12-20T09:00:00+08:00）" in week_note,
                         "[todo] [[nodue-one|无截止事项]]" in week_note],
        "month_path": month.json()["path"],
        "month_title": "# 2026-11 任务月报" in month_note,
        "month_range": "覆盖 2026-11-01 至 2026-11-30。" in month_note,
        "month_stats": "本周期完成 5 · 当前逾期 2 · 当前未完成 5" in month_note,
        "month_completed": ["[[carry-out|偏移排除]]（完成于 2026-11-30）" in month_note,
                            "[[earlier|更早完成]]（完成于 2026-11-10）" in month_note,
                            "[[nov-one|十一月交付]]（完成于 2026-11-20）" in month_note],
        "month_december_excluded": "十二月交付" not in month_note,
        "year_path": year.json()["path"],
        "year_title": "# 2026 任务年报" in year_note,
        "year_range": "覆盖 2026-01-01 至 2026-12-31。" in year_note,
        "year_stats": "本周期完成 6 · 当前逾期 2 · 当前未完成 5" in year_note,
        "year_includes_december": "[[dec-one|十二月交付]]（完成于 2026-12-01）" in year_note,
        "stamps_have_offsets": all(
            datetime.fromisoformat(re.search(r"generated_at: '([^']+)'", note).group(1)).utcoffset()
            is not None for note in (week_note, month_note, year_note)),
        "generation_snapshots_one_each": [len(wait_for_review_row(server, W48)),
                                          len(wait_for_review_row(server, MONTH11)),
                                          len(wait_for_review_row(server, YEAR))],
        "generation_snapshot_files": touched_files(server, week_row[0]),
        "hand_placed_untouched": (server.vault / HAND_PLACED).read_text(encoding="utf-8") == hand_before,
    }) == {
        "week_path": W48,
        "week_title": True,
        "week_range": True,
        "week_stats": True,
        "week_completed": [True, True],
        "week_carry_out_excluded": True,
        "week_overdue": [True, True],
        "week_pending": [True, True, True],
        "month_path": MONTH11,
        "month_title": True,
        "month_range": True,
        "month_stats": True,
        "month_completed": [True, True, True],
        "month_december_excluded": True,
        "year_path": YEAR,
        "year_title": True,
        "year_range": True,
        "year_stats": True,
        "year_includes_december": True,
        "stamps_have_offsets": True,
        "generation_snapshots_one_each": [1, 1, 1],
        "generation_snapshot_files": [W48],
        "hand_placed_untouched": True,
    }


def test_repeated_generation_overwrites_and_each_generation_is_one_undoable_snapshot(
    start_serve, save_manifest
):
    server = start_serve(toml=TASKS_TOML, env=f"ARK_CLOCK_BASE={MONTH_EDGE.isoformat()}\n",
                         files=ALL_FILES)
    wait_for_scan_anchor(server)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        assert generate(http, "week").status_code == 200
        wait_for_review_row(server, W48)
        first_note = (server.vault / W48).read_text(encoding="utf-8")
        time.sleep(2)

        assert generate(http, "week").status_code == 200
        rows = wait_for_review_row(server, W48, count=2)
        second_note = (server.vault / W48).read_text(encoding="utf-8")

        undone = mcp(server, "undo", {"commit": rows[0][:8]})  # the second generation
        assert not undone.is_error
        after_undo = (server.vault / W48).read_text(encoding="utf-8")

    assert save_manifest({
        "two_generation_snapshots": len(rows) == 2,
        "body_identical": note_body(second_note) == note_body(first_note),
        "period_and_kind_identical": [note_props(second_note)["period"],
                                      note_props(second_note)["kind"]],
        "stamp_renewed": note_props(second_note)["generated_at"] != note_props(first_note)["generated_at"],
        "undo_accepted": True,
        "undo_restores_previous_generation": after_undo == first_note,
    }) == {
        "two_generation_snapshots": True,
        "body_identical": True,
        "period_and_kind_identical": ["2026-W48", "weekly"],
        "stamp_renewed": True,
        "undo_accepted": True,
        "undo_restores_previous_generation": True,
    }


def test_invalid_period_refused_without_writes(start_serve, save_manifest):
    server = start_serve(toml=TASKS_TOML, env=f"ARK_CLOCK_BASE={MONTH_EDGE.isoformat()}\n",
                         files=ALL_FILES)
    wait_for_scan_anchor(server)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        assert generate(http, "week").status_code == 200  # the route is alive and works
        wait_for_review_row(server, W48)
        before_files = sorted(p.name for p in (server.vault / "Ark 工作区/tasks/reviews").glob("*.md"))
        before_commits = commits(server, "plugin:tasks")

        refusals = {}
        for name, payload in (("day", {"period": "day"}), ("missing", {}),
                              ("typed", {"period": 7}), ("daily", {"period": "daily"})):
            response = generate(http, payload.get("period"))
            assert response.status_code == 400, (name, response.status_code, response.text)
            refusals[name] = response.json()["error"]
        raw = http.post("/v1/plugins/tasks/reviews", content=b"{not json",
                        headers={"Content-Type": "application/json"})
        assert raw.status_code == 400
        after_files = sorted(p.name for p in (server.vault / "Ark 工作区/tasks/reviews").glob("*.md"))
        no_writes = [after_files == before_files, commits(server, "plugin:tasks") == before_commits]

    assert save_manifest({
        "refusals": {name: ("period" in error and "week" in error) for name, error in refusals.items()},
        "raw_body_refused": raw.status_code,
        "no_new_review_files": no_writes[0],
        "no_new_snapshots": no_writes[1],
        "no_daily_report_file": "2026-12-01.md" not in after_files and before_files == [
            "2026-W48.md", "hand-placed.md"],
    }) == {
        "refusals": {"day": True, "missing": True, "typed": True, "daily": True},
        "raw_body_refused": 400,
        "no_new_review_files": True,
        "no_new_snapshots": True,
        "no_daily_report_file": True,
    }


def test_automatic_scheduling_is_gone_and_disabling_revokes_the_route_keeps_files(
    start_serve, save_manifest
):
    server = start_serve(toml=TASKS_TOML, env=f"ARK_CLOCK_BASE={BASE_SUNDAY.isoformat()}\n",
                         files=ALL_FILES)
    wait_for_scan_anchor(server)
    boot_subjects = subprocess.check_output(["git", "log", "--format=%s"],
                                            cwd=server.vault, text=True)
    schedule_note = mcp(server, "read", {"path": SCHEDULER_NOTE})
    keys_while_enabled = list(
        yaml.safe_load(schedule_note.content[0].text.split("---", 2)[1]).keys())

    # rebased past the old weekly fire: nothing generates any more - the registrations
    # are gone, so no reviews-weekly/reviews-monthly anchor or catch-up ever runs
    rebase_clock(server, MONDAY_AFTER)
    server.restart()
    time.sleep(30)
    nothing_generated = not (server.vault / W48).is_file()
    subjects_after_restart = subprocess.check_output(["git", "log", "--format=%s"],
                                                     cwd=server.vault, text=True)

    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        manual = generate(http, "week")
        assert manual.status_code == 200, manual.text
        wait_for_review_row(server, W48)
        kept_before_disable = (server.vault / W48).read_text(encoding="utf-8")

        config = server.vault / "ark.toml"  # disable: the route goes, the files stay
        config.write_text(config.read_text(encoding="utf-8").replace('["tasks"]', "[]"),
                          encoding="utf-8")
        server.restart()
        states = {p["name"]: p["state"] for p in http.get("/v1/plugins").json()["plugins"]}
        revoked = generate(http, "week")
        kept_after_disable = (server.vault / W48).read_text(encoding="utf-8")

    assert save_manifest({
        "anchors_are_scan_only": [boot_subjects.count("scheduled scan progress"),
                                  "scheduled reviews" in boot_subjects],
        "schedule_note_keys": keys_while_enabled,
        "no_generation_after_the_old_fire_time": nothing_generated,
        "no_reviews_subjects_after_restart": "scheduled reviews" in subjects_after_restart,
        "manual_route_still_works_while_enabled": manual.json()["path"],
        "disabled_state": states.get("tasks"),
        "route_revoked": revoked.status_code,
        "review_file_kept_after_disable": kept_after_disable == kept_before_disable,
    }) == {
        "anchors_are_scan_only": [1, False],
        "schedule_note_keys": ["scan"],
        "no_generation_after_the_old_fire_time": True,
        "no_reviews_subjects_after_restart": False,
        "manual_route_still_works_while_enabled": W48,
        "disabled_state": "disabled",
        "route_revoked": 404,
        "review_file_kept_after_disable": True,
    }
