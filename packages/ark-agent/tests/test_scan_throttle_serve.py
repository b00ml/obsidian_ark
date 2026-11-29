"""The throttled scan progress through the real service: quiet minutes cost nothing.

The m2b-07 save contract (every completed run records its handled-through moment) is
revised by ticket ui-04 to three conditions: a run records when it actually wrote, when
nothing was ever recorded, and when the last record is an hour or more behind - and a
graceful stop settles the exit moment. The default fixture's restart is the real
graceful stop path (in-process `ServerRuntime`), so every restart in these scenarios
contributes exactly one pure `scheduler.md` progress commit: the unconditional exit
settle of the dying service, taken with the clock it ran on. Every scenario here runs a
real `ark serve` and counts commits in the vault git history, deliberately INCLUDING the
pure `scheduler.md` progress commits that the shared `commits` helper filters out: those
commits are exactly the noise the throttle removes. The clock is re-based per boot
through the production scheduler clock/sleep seam (`start_serve(clock=...)`). The tasks startup sync
runs before the scan is registered, so boot-time adoptions are the startup sync's own
snapshot; the catch-up run over an already-current vault stays quiet like any run.
"""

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
    """Every ark snapshot commit, newest first, INCLUDING pure scheduler.md progress
    commits - the shared helper filters exactly those, and they are the measured noise."""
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
        # the arming round, the startup context sync, the registration anchor - then
        # silence across two scan boundaries over an unchanged vault
        "quiet_boot_commits": [["scheduled scan progress", [SCHEDULER]],
                               ["tasks context", [CONTEXT]],
                               ["tasks notifications", [NOTIFICATIONS]]],
        # the restart's graceful exit settles its own exit moment first (an unconditional
        # pure-progress commit, taken with the dying process's clock); the catch-up run then
        # settles once inside its own operation (the run's summary is the commit subject);
        # the next boundaries add none
        "hour_gap_commits": [["scheduled scan", [SCHEDULER]],
                             ["scheduled scan progress", [SCHEDULER]]],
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
    assert [files for _, _, files in quiet] == [[SCHEDULER], [CONTEXT], [NOTIFICATIONS]]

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
        "adoption_commit": ["scheduled scan", [CONTEXT, SCHEDULER]],
        "commits_after_the_writing_minute": [],
        "context_shows_the_edit": True,
    }


def test_a_vault_left_by_an_unthrottled_service_is_adopted_and_stays_quiet(
    start_serve, save_manifest
):
    """The production incident's vault shape (2026-11-21): the running service predates the
    throttle and saves every run, so it leaves a `scheduler.md` whose handled-through moment
    is only a minute old next to keys of registrations that no longer exist (the on-demand
    reviews), a context note that already matches what a quiet scan would publish, one task
    without a due time and no notifications note. The throttled boot must adopt that stored
    moment as its own `last_saved` - no anchor commit, no adoption write - and the quiet
    boundaries over it must cost nothing; only when the adopted moment is an hour behind
    does the next boot settle exactly once inside the catch-up run's own operation."""
    base = base_in_seconds()
    scheduler = ('---\n'
                 f'scan: "{(base - timedelta(seconds=40)).isoformat()}"\n'
                 'reviews-monthly: "2026-11-19T19:14:38.843529+00:00"\n'
                 'reviews-weekly: "2026-11-19T19:14:38.845129+00:00"\n'
                 '---\n')
    clock = VirtualClock(base)
    server = start_serve(toml='\n[plugins]\nenabled = ["tasks"]\n',
                         files={"Ark 工作区/tasks/undated.md": note_text("undated", "无截止", "todo", None),
                                "Ark 工作区/tasks/context.md": "今日无到期或逾期的任务。",
                                "Ark 工作区/tasks/scheduler.md": scheduler}, clock=clock)
    clock.wait_for_sleepers()
    clock.advance(seconds=130)  # the first fire plus one more boundary over the adopted moment
    settle()
    quiet = raw_commits(server)
    scheduler_on_disk = (server.vault / SCHEDULER).read_text(encoding="utf-8")

    # the predecessor's vault carries these notes in its git history (the fixture writes
    # them after its initial commit, so track them here); the throttled boot itself added
    # no commit, so this is purely the shape the old service left behind. Tolerated empty:
    # a mutation that already tracked the note during the quiet phase still fails below,
    # on the per-minute commits it added.
    git = ["git", "-c", "user.name=test", "-c", "user.email=test@example.com"]
    subprocess.run([*git, "add", "-A"], cwd=server.vault, check=True, capture_output=True)
    subprocess.run([*git, "commit", "-q", "-m", "the predecessor's tracked vault"],
                   cwd=server.vault, check=False, capture_output=True)

    # an hour later by the clock, still nothing written: the restart re-adopts the stored
    # moment, the catch-up run settles once (its cursor is an hour behind), and the quiet
    # boundaries after it stay silent again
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
        "scheduler_moves_only_at_the_hour_gap": scheduler_after != scheduler,
    }) == {
        # no anchor (the stored moment is adopted, not re-anchored), no adoption write for
        # the already-current context, no reminder arming write, no per-minute progress;
        # the restart adds its graceful exit settle ahead of the catch-up run's own settle
        "adoption_commits": [],
        "hour_gap_commits": [["scheduled scan", [SCHEDULER]],
                             ["scheduled scan progress", [SCHEDULER]]],
        "scheduler_untouched_by_the_quiet_boot": True,
        "scheduler_moves_only_at_the_hour_gap": True,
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
        # each restart lands its graceful exit settle (one pure progress commit, taken with
        # the dying process's clock) behind the merged adoption; the catch-up runs over the
        # still-fresh windows stay quiet, so no per-minute noise appears around them
        "merged_adoption_commit": ["tasks context", [CONTEXT]],
        "quiet_after_the_adoption": [["scheduled scan progress", [SCHEDULER]]],
        "restart_after_writes_nothing": [["scheduled scan progress", [SCHEDULER]]],
        "context_shows_the_edit": True,
    }
