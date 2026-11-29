"""Scheduler cursor behavior through the real service: runtime bookkeeping must not enter
vault Git history. Existing `scheduler.md` cursors are imported once and left untouched.
The clock is re-based per boot through the production scheduler clock/sleep seam."""

import json
import subprocess
import time
from datetime import datetime, timedelta, timezone

from test_restart_catchup_serve import rebase_clock
from virtual_clock import VirtualClock, settle

CONTEXT = "Ark 工作区/tasks/context.md"
SCHEDULER = "Ark 工作区/tasks/scheduler.md"
NOTIFICATIONS = "Ark 工作区/tasks/notifications.md"  # the overdue fixture arms one reminder


def note_text(id, title, status, due_at):
    due = "null" if due_at is None else f"'{due_at}'"
    return (f"---\nid: {id}\ntitle: {title}\nstatus: {status}\n"
            f"due_at: {due}\nparent: null\n---\n{title} 的说明。\n")


def raw_commits(server):
    """Every Ark snapshot commit, including any accidental scheduler-only history."""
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
    return [(sha, subject.split(": ", 1)[-1], sorted(files)) for sha, subject, files in rows
            if subject.startswith("ark(")]


def since(baseline, rows):
    """The commits newer than a captured baseline (both lists are newest first); the walk
    compares commit SHAs, since identical (subject, files) projections are not unique."""
    keep = []
    for row in rows:
        if row[0] == baseline[0][0]:
            break
        keep.append(row[1:])
    return keep


def wait_for_commit(server, baseline, timeout):
    deadline = time.time() + timeout
    while time.time() < deadline:
        new = since(baseline, raw_commits(server))
        if new:
            return new
        time.sleep(0.05)
    raise AssertionError("no commit ever appeared")


def base_in_seconds():
    """A boot moment 20-40s ahead, aligned to :20 so the first fire lands mid-wait."""
    return ((datetime.now(timezone.utc).replace(microsecond=0)
             + timedelta(seconds=20)).replace(second=0) + timedelta(seconds=20))


def overdue_note(base):
    return note_text("late", "早就逾期", "todo", (base - timedelta(days=1)).isoformat())


def test_quiet_minutes_write_nothing_and_the_hour_gap_settles_exactly_once(
    start_serve, save_manifest
):
    base = base_in_seconds()
    clock = VirtualClock(base)
    server = start_serve(toml='\n[plugins]\nenabled = ["tasks"]\n',
                         files={"Ark 工作区/tasks/late.md": overdue_note(base)}, clock=clock)
    clock.wait_for_sleepers()  # let the serving loop arm the first cron sleep
    clock.advance(seconds=130)  # two scan boundaries pass over an unchanged vault
    settle()
    quiet = raw_commits(server)

    # an hour later by the clock, still nothing written: the first run after the restart
    # settles once (its cursor is an hour behind) and the quiet minutes stay silent again
    context_before = (server.vault / CONTEXT).read_text(encoding="utf-8")
    rebase_clock(server, base + timedelta(minutes=70))
    server.restart()
    settle()  # allow the hour-gap catch-up to complete
    clock.advance(seconds=130)
    settle()
    after_gap = since(quiet, raw_commits(server))
    context_after = (server.vault / CONTEXT).read_text(encoding="utf-8")

    assert save_manifest({
        "quiet_boot_commits": [row[1:] for row in quiet],
        "hour_gap_commits": after_gap,
        "context_unchanged": context_after == context_before,
    }) == {
        # only user-visible task context and notification data are Git snapshots
        "quiet_boot_commits": [["tasks context", [CONTEXT]],
                               ["tasks notifications", [NOTIFICATIONS]]],
        # runtime cursor updates never create Git commits
        "hour_gap_commits": [],
        "context_unchanged": True,
    }


def test_a_writing_minute_settles_that_minute_and_quiet_neighbours_stay_silent(
    start_serve, save_manifest
):
    base = base_in_seconds()
    clock = VirtualClock(base)
    server = start_serve(toml='\n[plugins]\nenabled = ["tasks"]\n',
                         files={"Ark 工作区/tasks/late.md": overdue_note(base)}, clock=clock)
    clock.wait_for_sleepers()
    clock.advance(seconds=100)  # one quiet boundary over an unchanged vault
    settle()
    quiet = raw_commits(server)
    assert [files for _, _, files in quiet] == [[CONTEXT], [NOTIFICATIONS]]

    # the hand edit is authoritative: the next scan adopts it and settles inside the
    # same snapshot; the boundaries after the writing minute write nothing
    note = server.vault / "Ark 工作区/tasks/late.md"
    note.write_text(note_text("late", "早就逾期", "doing", (base - timedelta(days=1)).isoformat()),
                    encoding="utf-8", newline="\n")
    clock.advance(seconds=60)  # the next scan adopts the hand edit
    adopted = wait_for_commit(server, quiet, 15)
    clock.advance(seconds=130)  # two quiet boundaries after the writing minute
    settle()
    settled = since(quiet, raw_commits(server))

    assert save_manifest({
        "adoption_commit": adopted[0],
        "commits_after_the_writing_minute": settled[1:],
        "context_shows_the_edit": "[doing] 早就逾期" in (server.vault / CONTEXT).read_text(encoding="utf-8"),
    }) == {
        "adoption_commit": ["scheduled scan", [CONTEXT]],
        "commits_after_the_writing_minute": [],
        "context_shows_the_edit": True,
    }


def test_a_vault_left_by_an_unthrottled_service_is_adopted_and_stays_quiet(
    start_serve, save_manifest
):
    """Import the previous service's cursor without rewriting its tracked note."""
    base = base_in_seconds()
    scheduler = ('---\n'
                 f'scan: "{(base - timedelta(seconds=5)).isoformat()}"\n'
                 'reviews-monthly: "2026-11-19T19:14:38.843529+00:00"\n'
                 'reviews-weekly: "2026-11-19T19:14:38.845129+00:00"\n'
                 '---\n')
    clock = VirtualClock(base)
    server = start_serve(toml='\n[plugins]\nenabled = ["tasks"]\n',
                         files={"Ark 工作区/tasks/undated.md": note_text("undated", "无截止", "todo", None),
                                "Ark 工作区/tasks/context.md": "今日无到期或逾期的任务。",
                                "Ark 工作区/tasks/scheduler.md": scheduler}, clock=clock, seed_commit=True)
    clock.wait_for_sleepers()
    migrated_cursor = json.loads((server.vault / ".ark" / "schedules" / "tasks.json")
                                 .read_text(encoding="utf-8"))["scan"]
    clock.advance(seconds=130)  # the first fire plus one more boundary over the adopted moment
    settle()
    quiet = raw_commits(server)
    scheduler_on_disk = (server.vault / SCHEDULER).read_text(encoding="utf-8")

    rebase_clock(server, base + timedelta(minutes=70))
    server.restart()
    settle()  # allow the hour-gap catch-up to settle once
    clock.advance(seconds=130)
    settle()
    # the seed commit above is not an ark commit; strip the shas like `since` does
    after_gap = [row[1:] for row in raw_commits(server)]
    scheduler_after = (server.vault / SCHEDULER).read_text(encoding="utf-8")

    assert save_manifest({
        "adoption_commits": quiet,
        "hour_gap_commits": after_gap,
        "scheduler_untouched_by_the_quiet_boot": scheduler_on_disk == scheduler,
        "legacy_cursor_imported": migrated_cursor == (base - timedelta(seconds=5)).isoformat(),
        "legacy_note_never_rewritten": scheduler_after == scheduler,
    }) == {
        # no content writes and no runtime-state snapshots; the legacy cursor is imported
        # under .ark, then the later catch-up remains outside Git history
        "adoption_commits": [],
        "hour_gap_commits": [],
        "scheduler_untouched_by_the_quiet_boot": True,
        "legacy_cursor_imported": True,
        "legacy_note_never_rewritten": True,
    }


def test_losing_the_window_restarts_into_one_merged_adoption_and_idempotent_restarts_write_none(
    start_serve, save_manifest
):
    base = base_in_seconds()
    clock = VirtualClock(base)
    server = start_serve(toml='\n[plugins]\nenabled = ["tasks"]\n',
                         files={"Ark 工作区/tasks/late.md": overdue_note(base)}, clock=clock)
    clock.wait_for_sleepers()
    clock.advance(seconds=100)
    settle()
    quiet = raw_commits(server)

    # the downtime spans three scan boundaries and carries a hand edit: the next boot
    # merges the whole window into ONE adoption (the startup sync that precedes the
    # registered scan), never one run per missed boundary, and settles nothing more
    note = server.vault / "Ark 工作区/tasks/late.md"
    note.write_text(note_text("late", "早就逾期", "doing", (base - timedelta(days=1)).isoformat()),
                    encoding="utf-8", newline="\n")
    rebase_clock(server, base + timedelta(minutes=3, seconds=30))
    server.restart()
    caught = wait_for_commit(server, quiet, 15)
    clock.advance(seconds=130)  # quiet boundaries after the merged adoption must add nothing
    settle()
    settled = since(quiet, raw_commits(server))

    # one more restart across one boundary, nothing written: the catch-up run re-runs
    # the still-fresh window idempotently and leaves no trace at all (measured from the
    # pre-restart head, so boot 2's merged adoption is not counted against it)
    head_before_restart = raw_commits(server)[0]
    rebase_clock(server, base + timedelta(minutes=4, seconds=30))
    server.restart()
    settle()
    after_restart = since([head_before_restart], raw_commits(server))

    assert save_manifest({
        "merged_adoption_commit": caught[0],
        "quiet_after_the_adoption": settled[1:],
        "restart_after_writes_nothing": after_restart,
        "context_shows_the_edit": "[doing] 早就逾期" in (server.vault / CONTEXT).read_text(encoding="utf-8"),
    }) == {
        # only the content adoption is committed; runtime cursor changes are invisible to Git
        "merged_adoption_commit": ["tasks context", [CONTEXT]],
        "quiet_after_the_adoption": [],
        "restart_after_writes_nothing": [],
        "context_shows_the_edit": True,
    }


def test_schedule_progress_stays_out_of_vault_git_history(start_serve):
    base = base_in_seconds()
    clock = VirtualClock(base)
    server = start_serve(toml='\n[plugins]\nenabled = ["tasks"]\n', clock=clock)
    clock.wait_for_sleepers()
    clock.advance(seconds=130)
    settle()

    progress_commits = [row for row in raw_commits(server)
                        if row[1] == "scheduled scan progress" or row[2] == [SCHEDULER]]
    assert progress_commits == []
    assert not (server.vault / SCHEDULER).exists()
