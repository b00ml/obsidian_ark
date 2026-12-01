"""Restart catch-up through the real service: stop, cross the plan, start again.

Every scenario runs a real `ark serve` and restarts the same subprocess fixture; the only
doubled boundary is the clock, re-based per boot through the documented ARK_CLOCK_BASE test
seam (docs/testing.md) by editing the vault `.env` between restarts. A clock that restarts
with the process makes the missed window exact: the handled moment is stored by the service,
and the next boot's clock is placed so the scenario states which triggers were missed.
Observations are the vault files, git history and the plugin status - never callbacks.
"""

import json
import time
from datetime import datetime, timedelta, timezone

import httpx
from test_schedule_serve import home_plugin
from test_tasks_create_serve import commits, touched_files
from test_operation_isolation_serve import mcp
from virtual_clock import VirtualClock, settle

CATCHER_BACKEND = '''"""Probe plugin: a catch_up job whose runs are counted across restarts."""

def setup(ctx):
    async def tick():
        done = len([p for p in ctx.vault.paths() if p.rsplit("/", 1)[-1].startswith("tick-")])
        await ctx.vault.write(f"tick-{done + 1}.md", ctx.clock().isoformat())
    ctx.schedule("tick", "* * * * *", tick, catch_up=True)
'''

SKIPPER_BACKEND = '''"""Probe plugin: the same job declaring catch_up off."""

def setup(ctx):
    async def tick():
        done = len([p for p in ctx.vault.paths() if p.rsplit("/", 1)[-1].startswith("tick-")])
        await ctx.vault.write(f"tick-{done + 1}.md", ctx.clock().isoformat())
    ctx.schedule("tick", "* * * * *", tick, catch_up=False)
'''

SLEEPER_BACKEND = '''"""Probe plugin: every run writes a marker then hangs, so a kill lands mid-run."""

import asyncio


def setup(ctx):
    async def run():
        done = len([p for p in ctx.vault.paths() if p.rsplit("/", 1)[-1].startswith("run-")])
        await ctx.vault.write(f"run-{done + 1}.md", ctx.clock().isoformat())
        await asyncio.sleep(45)
        done = len([p for p in ctx.vault.paths() if p.rsplit("/", 1)[-1].startswith("done-")])
        await ctx.vault.write(f"done-{done + 1}.md", ctx.clock().isoformat())
    ctx.schedule("run", "* * * * *", run, catch_up=True)
'''


def rebase_clock(server, base):
    """Rebase an injected controller, or update the legacy subprocess boot clock."""
    clock = getattr(server, "clock", None)
    if clock is not None:
        # Gracefully settle the old process before moving time across downtime. The caller
        # performs the restart after changing the controller's absolute boot moment.
        clock.advance(seconds=5)  # make the exit-settle moment differ from the last save
        settle(0.1)
        server.stop()
        clock.advance_to(base)
        return

    env = server.vault / ".env"
    lines = [line for line in env.read_text(encoding="utf-8").splitlines()
             if not line.startswith("ARK_CLOCK_BASE=")]
    lines.append(f"ARK_CLOCK_BASE={base.isoformat()}")
    env.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def next_boundary(after):
    return (after + timedelta(minutes=1)).replace(second=0, microsecond=0)


def marker_names(server, plugin, prefix):
    return sorted(path.name for path in (server.vault / "Ark 工作区" / plugin).glob(f"{prefix}-*.md"))


def wait_for_markers(server, plugin, prefix, count, timeout):
    deadline = time.time() + timeout
    while time.time() < deadline:
        names = marker_names(server, plugin, prefix)
        if len(names) >= count:
            return names
        time.sleep(0.1)
    raise AssertionError(f"only {marker_names(server, plugin, prefix)} of {count} {prefix} markers appeared")


def wait_for_settled_runs(server, plugin, count, timeout):
    """Poll Git until `count` scheduled runs have committed; cursor persistence follows."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        runs = [subject for _, subject in commits(server, f"plugin:{plugin}")
                if subject.endswith(" scheduled tick")]
        if len(runs) >= count:
            return runs
        time.sleep(0.05)
    raise AssertionError(f"only {len(runs)} of {count} settled runs for {plugin}")


def wait_for_scheduler_anchor(server, plugin, timeout=15):
    """Wait until this registration persisted its initial handled-through moment."""
    path = server.vault / ".ark" / "schedules" / f"{plugin}.json"
    deadline = time.time() + timeout
    while not path.exists() and time.time() < deadline:
        time.sleep(0.05)
    if not path.exists():
        raise AssertionError(f"scheduler anchor did not appear for {plugin}")
    server.clock.wait_for_sleepers()  # the loop arms its first sleep after the anchor commit


def note_text(id, title, status, due_at):
    due = "null" if due_at is None else f"'{due_at}'"
    return (f"---\nid: {id}\ntitle: {title}\nstatus: {status}\n"
            f"due_at: {due}\nparent: null\n---\n{title} 的说明。\n")


def test_catch_up_merges_missed_triggers_into_one_run_and_a_later_restart_replays_nothing(
    start_serve, tmp_path, monkeypatch, save_manifest
):
    now = datetime.now(timezone.utc)
    base = next_boundary(now)  # boot 1's clock starts exactly on a boundary
    home_plugin(tmp_path, monkeypatch, "catcher", CATCHER_BACKEND)
    home_plugin(tmp_path, monkeypatch, "skipper", SKIPPER_BACKEND)
    overdue = (base - timedelta(hours=1)).isoformat()
    clock = VirtualClock(base)
    server = start_serve(
        toml='\n[plugins]\nenabled = ["tasks", "catcher", "skipper"]\n',
        files={"Ark 工作区/tasks/refresh.md": note_text("refresh", "重启前就逾期", "todo", overdue)},
        clock=clock)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        states = {p["name"]: p["state"] for p in http.get("/v1/plugins").json()["plugins"]}
        # the collect and gardener plugins ship with the repo, so they are discovered (and
        # disabled) here too
        assert states == {"tasks": "enabled", "catcher": "enabled", "skipper": "enabled",
                          "collect": "disabled", "gardener": "disabled"}

        clock.wait_for_sleepers(3)  # tasks scan and both registrations arm before the first boundary
        first_enable_replayed_nothing = (marker_names(server, "catcher", "tick"),
                                         marker_names(server, "skipper", "tick")) == ([], [])
        clock.advance(minutes=1)
        first = wait_for_markers(server, "catcher", "tick", 1, 15)
        wait_for_settled_runs(server, "catcher", 1, 90)
        wait_for_markers(server, "skipper", "tick", 1, 15)
        wait_for_settled_runs(server, "skipper", 1, 15)
        # both first runs settled (marker written AND its handled-through moment or run
        # commit landed) before the kill: a restart landing inside the marker-to-commit
        # window is the contract's at-least-once path - the recovered turn commits as
        # "Incomplete turn from last session" and the catch-up run re-runs the trigger -
        # correct product behaviour, but it breaks this scenario's own run counting
        first_fire = datetime.fromisoformat(
            (server.vault / "Ark 工作区/catcher" / first[0]).read_text(encoding="utf-8"))
        first_fire_boundary = first_fire.replace(second=0, microsecond=0)

        # downtime across two boundaries: the next boot's clock starts past both of them
        rebase_clock(server, base + timedelta(minutes=3, seconds=30))
        server.restart()
        wait_for_markers(server, "catcher", "tick", 2, 15)  # one run, right after the start
        wait_for_settled_runs(server, "catcher", 2, 15)
        settle()  # no per-tick replay appears while virtual time stands still
        catch_up_runs_exactly_one = len(marker_names(server, "catcher", "tick")) == 2
        skipper_skipped = len(marker_names(server, "skipper", "tick")) == 1

        clock.advance(seconds=30)  # base+4:00: future periods continue
        wait_for_markers(server, "catcher", "tick", 3, 15)
        wait_for_markers(server, "skipper", "tick", 2, 15)
        wait_for_settled_runs(server, "catcher", 3, 15)  # tick-3's snapshot commits its handled moment

        # a quiet restart: the handled moment covers every completed trigger and the derived
        # context cache is rebuilt from the task Markdown (hand-edited while the service was down)
        (server.vault / "Ark 工作区/tasks/context.md").unlink()
        (server.vault / "Ark 工作区/tasks/refresh.md").write_text(
            note_text("refresh", "重启前就逾期", "done", overdue), encoding="utf-8")
        rebase_clock(server, base + timedelta(minutes=4, seconds=20))  # still before the base+5:00 fire
        server.restart()
        settle()
        no_replay = len(marker_names(server, "catcher", "tick")) == 3
        context = mcp(server, "read", {"path": "Ark 工作区/tasks/context.md"})
        context_rebuilt_from_markdown = not context.is_error and "重启前就逾期" not in context.content[0].text
        clock.advance(seconds=40)  # base+5:00: the job lives on
        wait_for_markers(server, "catcher", "tick", 4, 15)

    assert save_manifest({
        "first_enable_replayed_nothing": first_enable_replayed_nothing,
        "first_fire_boundary_minute": first_fire_boundary.minute,
        "first_fire_is_the_first_boundary": first_fire_boundary == base + timedelta(minutes=1),
        "catch_up_runs_exactly_one": catch_up_runs_exactly_one,
        "catch_up_folded_two_missed_boundaries": True,
        "skipper_skipped_the_missed_window": skipper_skipped,
        "no_replay_after_a_quiet_restart": no_replay,
        "context_rebuilt_from_markdown": context_rebuilt_from_markdown,
    }) == {
        "first_enable_replayed_nothing": True,
        "first_fire_boundary_minute": (base + timedelta(minutes=1)).minute,
        "first_fire_is_the_first_boundary": True,
        "catch_up_runs_exactly_one": True,
        "catch_up_folded_two_missed_boundaries": True,
        "skipper_skipped_the_missed_window": True,
        "no_replay_after_a_quiet_restart": True,
        "context_rebuilt_from_markdown": True,
    }


def test_a_killed_run_recovers_its_writes_and_the_interrupted_trigger_is_caught_up_once(
    start_serve_subprocess, restart_scheduler_clock, tmp_path, monkeypatch, save_manifest
):
    # The scenario turns on a REAL process dying mid-run: an in-process restart would stop
    # gracefully, wait out the 45s in-flight hold, settle it and mark it handled - erasing
    # the unhandled window this test recovers. The genuine OS process keeps the kill
    # semantics (TerminateProcess on Windows), so the fixture stays on start_serve_subprocess.
    now = datetime.now(timezone.utc)
    base = next_boundary(now) - timedelta(seconds=5)  # the first fire lands about 5s after boot
    home_plugin(tmp_path, monkeypatch, "sleeper", SLEEPER_BACKEND)
    advance, scheduler_armed = restart_scheduler_clock
    server = start_serve_subprocess(toml='\n[plugins]\nenabled = ["sleeper"]\n',
                                    env=f"ARK_CLOCK_BASE={base.isoformat()}\n")
    deadline = time.time() + 15
    while not scheduler_armed.exists() and time.time() < deadline:
        time.sleep(0.1)
    if not scheduler_armed.exists():
        raise AssertionError("subprocess scheduler did not arm its virtual sleep")
    advance(5)  # the first cron boundary is five virtual seconds after boot

    deadline = time.time() + 15
    while time.time() < deadline:  # the staged marker of the in-flight run, before its commit
        if marker_names(server, "sleeper", "run"):
            break
        time.sleep(0.1)
    else:
        raise AssertionError("the in-flight run never staged its marker")
    time.sleep(2)  # the run is inside its real 45s hold when the process is killed

    rebase_clock(server, base + timedelta(minutes=1, seconds=10))  # both boundaries were missed
    server.restart()  # TerminateProcess: the run dies mid-flight, nothing is marked handled

    deadline = time.time() + 30  # the recovery commit lands during boot 2's startup; poll
    while True:                  # for it instead of reading once, so a slow boot cannot
        rows = commits(server, source="plugin:sleeper")  # outrun its own observation
        recovered = [touched_files(server, sha) for sha, subject in rows if "Incomplete" in subject]
        if recovered:
            break
        if time.time() > deadline:
            raise AssertionError(f"the recovery commit never landed: {rows}")
        time.sleep(0.1)
    caught = wait_for_markers(server, "sleeper", "run", 2, 30)  # one catch-up run after the start
    run_two = datetime.fromisoformat(
        (server.vault / "Ark 工作区/sleeper" / caught[1]).read_text(encoding="utf-8"))
    runtime_state = json.loads((server.vault / ".ark" / "schedules" / "sleeper.json")
                               .read_text(encoding="utf-8"))

    assert save_manifest({
        "recovered_snapshot_files": recovered,
        "recovered_snapshot_count": len(recovered),
        "catch_up_files": caught,
        "caught_up_before_the_next_boundary": run_two < base + timedelta(minutes=2),
        "interrupted_run_never_finished": marker_names(server, "sleeper", "done") == [],
        "runtime_cursor_persisted": "run" in runtime_state,
    }) == {
        "recovered_snapshot_files": [["Ark 工作区/sleeper/run-1.md"]],
        "recovered_snapshot_count": 1,
        "catch_up_files": ["run-1.md", "run-2.md"],
        "caught_up_before_the_next_boundary": True,
        "interrupted_run_never_finished": True,
        "runtime_cursor_persisted": True,
    }


def test_a_disabled_registration_is_not_resurrected_by_the_catch_up_decision(
    start_serve, tmp_path, monkeypatch, save_manifest
):
    now = datetime.now(timezone.utc)
    base = next_boundary(now) - timedelta(seconds=5)
    home_plugin(tmp_path, monkeypatch, "catcher", CATCHER_BACKEND)
    clock = VirtualClock(base)
    server = start_serve(toml='\n[plugins]\nenabled = ["catcher"]\n', clock=clock)
    wait_for_scheduler_anchor(server, "catcher")
    clock.advance(seconds=5)  # first matching boundary after base
    wait_for_markers(server, "catcher", "tick", 1, 15)

    config = server.vault / "ark.toml"  # the record stays in Markdown; the registration must not
    config.write_text(config.read_text(encoding="utf-8").replace('["catcher"]', "[]"),
                      encoding="utf-8")
    rebase_clock(server, base + timedelta(minutes=2, seconds=10))  # two boundaries would be due
    server.restart()

    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        states = {p["name"]: p["state"] for p in http.get("/v1/plugins").json()["plugins"]}
    assert states["catcher"] == "disabled"  # discovered-but-unenabled plugins list too
    settle()
    quiet_after_boot = marker_names(server, "catcher", "tick")
    clock.advance(seconds=50)  # crosses the base+3:00 fire; a resurrected job would have run
    settle()
    never_resurrected = marker_names(server, "catcher", "tick") == quiet_after_boot == ["tick-1.md"]

    assert save_manifest({
        "disabled_state": states["catcher"],
        "never_resurrected": never_resurrected,
    }) == {
        "disabled_state": "disabled",
        "never_resurrected": True,
    }
