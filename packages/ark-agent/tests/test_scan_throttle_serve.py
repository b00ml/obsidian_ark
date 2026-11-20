"""The throttled scan progress through the real service: quiet minutes cost nothing.

The m2b-07 save contract (every completed run records its handled-through moment) is
revised by ticket ui-04 to three conditions: a run records when it actually wrote, when
nothing was ever recorded, and when the last record is an hour or more behind - and a
graceful stop settles the exit moment (pinned as pure logic, since the fixture's
terminate is a hard kill on Windows). Every scenario here runs a real `ark serve` and
counts commits in the vault git history, deliberately INCLUDING the pure
`scheduler.md` progress commits that the shared `commits` helper filters out: those
commits are exactly the noise the throttle removes. The clock is re-based per boot
through the documented ARK_CLOCK_BASE seam (docs/testing.md). The tasks startup sync
runs before the scan is registered, so boot-time adoptions are the startup sync's own
snapshot; the catch-up run over an already-current vault stays quiet like any run.
"""

import subprocess
import time
from datetime import datetime, timedelta, timezone

from test_restart_catchup_serve import rebase_clock

CONTEXT = "Ark 工作区/tasks/context.md"
SCHEDULER = "Ark 工作区/tasks/scheduler.md"
NOTIFICATIONS = "Ark 工作区/tasks/notifications.md"  # the overdue fixture arms one reminder


def note_text(id, title, status, due_at):
    due = "null" if due_at is None else f"'{due_at}'"
    return (f"---\nid: {id}\ntitle: {title}\nstatus: {status}\n"
            f"due_at: {due}\nparent: null\n---\n{title} 的说明。\n")


def raw_commits(server):
    """Every ark snapshot commit, newest first, INCLUDING pure scheduler.md progress
    commits - the shared helper filters exactly those, and they are the measured noise."""
    out = subprocess.check_output(
        ["git", "-c", "core.quotepath=off", "log", "--format=%H%x09%s", "--name-only"],
        cwd=server.vault, text=True)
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
        time.sleep(2)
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
    server = start_serve(toml='\n[plugins]\nenabled = ["tasks"]\n',
                         env=f"ARK_CLOCK_BASE={base.isoformat()}\n",
                         files={"Ark 工作区/tasks/late.md": overdue_note(base)})
    time.sleep(130)  # two scan boundaries pass over an unchanged vault
    quiet = raw_commits(server)

    # an hour later by the clock, still nothing written: the first run after the restart
    # settles once (its cursor is an hour behind) and the quiet minutes stay silent again
    context_before = (server.vault / CONTEXT).read_text(encoding="utf-8")
    rebase_clock(server, base + timedelta(minutes=70))
    server.restart()
    time.sleep(130)
    after_gap = since(quiet, raw_commits(server))
    context_after = (server.vault / CONTEXT).read_text(encoding="utf-8")

    assert save_manifest({
        "quiet_boot_commits": [row[1:] for row in quiet],
        "hour_gap_commits": after_gap,
        "context_unchanged": context_after == context_before,
    }) == {
        # the arming round, the startup context sync, the registration anchor - then
        # silence across two scan boundaries over an unchanged vault
        "quiet_boot_commits": [["scheduled scan progress", [SCHEDULER]],
                               ["tasks context", [CONTEXT]],
                               ["tasks notifications", [NOTIFICATIONS]]],
        # the catch-up run settles once inside its own operation (the run's summary is
        # the commit subject); the next boundaries add none
        "hour_gap_commits": [["scheduled scan", [SCHEDULER]]],
        "context_unchanged": True,
    }


def test_a_writing_minute_settles_that_minute_and_quiet_neighbours_stay_silent(
    start_serve, save_manifest
):
    base = base_in_seconds()
    server = start_serve(toml='\n[plugins]\nenabled = ["tasks"]\n',
                         env=f"ARK_CLOCK_BASE={base.isoformat()}\n",
                         files={"Ark 工作区/tasks/late.md": overdue_note(base)})
    time.sleep(100)  # one quiet boundary over an unchanged vault
    quiet = raw_commits(server)
    assert [files for _, _, files in quiet] == [[SCHEDULER], [CONTEXT], [NOTIFICATIONS]]

    # the hand edit is authoritative: the next scan adopts it and settles inside the
    # same snapshot; the boundaries after the writing minute write nothing
    note = server.vault / "Ark 工作区/tasks/late.md"
    note.write_text(note_text("late", "早就逾期", "doing", (base - timedelta(days=1)).isoformat()),
                    encoding="utf-8", newline="\n")
    adopted = wait_for_commit(server, quiet, 90)
    time.sleep(130)  # two quiet boundaries after the writing minute
    settled = since(quiet, raw_commits(server))

    assert save_manifest({
        "adoption_commit": adopted[0],
        "commits_after_the_writing_minute": settled[1:],
        "context_shows_the_edit": "[doing] 早就逾期" in (server.vault / CONTEXT).read_text(encoding="utf-8"),
    }) == {
        "adoption_commit": ["scheduled scan", [CONTEXT, SCHEDULER]],
        "commits_after_the_writing_minute": [],
        "context_shows_the_edit": True,
    }


def test_losing_the_window_restarts_into_one_merged_adoption_and_idempotent_restarts_write_none(
    start_serve, save_manifest
):
    base = base_in_seconds()
    server = start_serve(toml='\n[plugins]\nenabled = ["tasks"]\n',
                         env=f"ARK_CLOCK_BASE={base.isoformat()}\n",
                         files={"Ark 工作区/tasks/late.md": overdue_note(base)})
    time.sleep(100)
    quiet = raw_commits(server)

    # the downtime spans three scan boundaries and carries a hand edit: the next boot
    # merges the whole window into ONE adoption (the startup sync that precedes the
    # registered scan), never one run per missed boundary, and settles nothing more
    note = server.vault / "Ark 工作区/tasks/late.md"
    note.write_text(note_text("late", "早就逾期", "doing", (base - timedelta(days=1)).isoformat()),
                    encoding="utf-8", newline="\n")
    rebase_clock(server, base + timedelta(minutes=3, seconds=30))
    server.restart()
    caught = wait_for_commit(server, quiet, 90)
    time.sleep(130)  # quiet boundaries after the merged adoption must add nothing
    settled = since(quiet, raw_commits(server))

    # one more restart across one boundary, nothing written: the catch-up run re-runs
    # the still-fresh window idempotently and leaves no trace at all (measured from the
    # pre-restart head, so boot 2's merged adoption is not counted against it)
    head_before_restart = raw_commits(server)[0]
    rebase_clock(server, base + timedelta(minutes=4, seconds=30))
    server.restart()
    time.sleep(100)
    after_restart = since([head_before_restart], raw_commits(server))

    assert save_manifest({
        "merged_adoption_commit": caught[0],
        "quiet_after_the_adoption": settled[1:],
        "restart_after_writes_nothing": after_restart,
        "context_shows_the_edit": "[doing] 早就逾期" in (server.vault / CONTEXT).read_text(encoding="utf-8"),
    }) == {
        "merged_adoption_commit": ["tasks context", [CONTEXT]],
        "quiet_after_the_adoption": [],
        "restart_after_writes_nothing": [],
        "context_shows_the_edit": True,
    }
