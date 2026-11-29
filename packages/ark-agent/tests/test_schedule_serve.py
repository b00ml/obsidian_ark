"""Scheduled runs through the real service: registration, firing, isolation and bounds.

The only doubled boundary is time itself: the scenario injects the advanceable virtual
clock through the production `Scheduler(clock=..., sleep=...)` seam (`start_serve(clock=...)`
threads it through the same `ServerRuntime` the `ark serve` CLI builds), so the minute-boundary
choreography - fire, skip-while-in-flight, the next unskipped boundary - is staged
deterministically instead of waiting out real minutes. The probe's in-flight hold still
spans a trigger the production way: it holds until the serving clock (the injected one)
reaches its target, which the test drives with `advance()` while the run is in flight.
"""

import subprocess
import time
from datetime import datetime, timezone

import httpx
from test_operation_isolation_serve import mcp
from virtual_clock import VirtualClock

TICKER_BACKEND = '''"""Probe plugin: scheduled runs write markers, fail, and try to escape."""

import asyncio
from datetime import timedelta


def setup(ctx):
    state = {"tick": 0, "hold": 0}

    async def tick():
        state["tick"] += 1
        await ctx.vault.write(f"tick-{state['tick']}.md", ctx.clock().isoformat())

    async def hold():
        state["hold"] += 1
        run = state["hold"]
        started = ctx.clock()
        await ctx.vault.write(f"hold-start-{run}.md", started.isoformat())
        target = started + timedelta(seconds=65)
        while ctx.clock() < target:  # the in-flight run spans the next trigger
            await asyncio.sleep(0.02)
        await ctx.vault.write(f"hold-{run}.md", started.isoformat())

    async def boom():
        raise RuntimeError("boom")

    async def escape():
        await ctx.vault.write("../escape.md", "nope")

    ctx.schedule("tick", "* * * * *", tick)
    ctx.schedule("hold", "* * * * *", hold)
    ctx.schedule("boom", "* * * * *", boom)
    ctx.schedule("escape", "* * * * *", escape)
'''

BROKEN_SCHEDULE_BACKEND = '''def setup(ctx):
    async def tick():
        raise RuntimeError("should never run: setup rolls this registration back")

    ctx.schedule("tick", "* * * * *", tick)
    raise RuntimeError("setup fails after registering")
'''


def home_plugin(tmp_path, monkeypatch, name, backend):
    home = tmp_path / "home"
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("HOME", str(home))
    directory = home / ".ark" / "plugins" / name
    directory.mkdir(parents=True)
    (directory / "backend.py").write_text(backend, encoding="utf-8")
    (directory / "ark-plugin.toml").write_text(
        f'name = "{name}"\nversion = "0.1.0"\nrequires_ark = "0.1"\nbackend = "backend.py:setup"\n',
        encoding="utf-8",
    )


def marker(server, path):
    result = mcp(server, "read", {"path": path})
    return None if result.is_error else result.content[0].text


def wait_for_marker(server, path, timeout):
    deadline = time.time() + timeout
    while time.time() < deadline:
        text = marker(server, path)
        if text is not None:
            return text
        time.sleep(0.1)
    raise AssertionError(f"marker never appeared: {path}")


def wait_for_settled_runs(server, subject, count, timeout=30):
    """Poll git until `count` probe runs have committed their snapshots. A marker on disk
    can still sit inside an in-flight operation, and the next boundary's trigger must find
    the run slot free - the commit is the observable "the run is done"."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        rows = subprocess.check_output(
            ["git", "-c", "core.quotepath=off", "log", "--format=%s"],
            cwd=server.vault, text=True, encoding="utf-8")
        if sum(1 for line in rows.splitlines()
               if line.endswith(f"ark(plugin:ticker): {subject}")) >= count:
            return
        time.sleep(0.1)
    raise AssertionError(f"only reached {count - 1} settled {subject} runs")


def test_scheduled_runs_fire_report_failures_and_stay_in_their_directory(
    start_serve, tmp_path, monkeypatch, save_manifest
):
    home_plugin(tmp_path, monkeypatch, "ticker", TICKER_BACKEND)
    home_plugin(tmp_path, monkeypatch, "brokenticker", BROKEN_SCHEDULE_BACKEND)
    # Cron fires on absolute minute boundaries; align the controller so each staged
    # 60-second advance corresponds to exactly one boundary, independent of wall time.
    base = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    clock = VirtualClock(base)
    server = start_serve(toml='\n[plugins]\nenabled = ["ticker", "brokenticker"]\n', clock=clock)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        catalog = {p["name"]: p["state"] for p in http.get("/v1/plugins").json()["plugins"]}
        states = {name: catalog[name] for name in ("ticker", "brokenticker")}
        assert states == {"ticker": "enabled", "brokenticker": "error"}

        # nothing fires while the clock stands still: a fresh registration replays nothing
        clock.wait_for_sleepers(4)  # all four schedule loops have anchored before advancing
        assert marker(server, "Ark 工作区/ticker/tick-1.md") is None

        # boundary one: every registration fires; hold-1 starts its in-flight span
        clock.advance(seconds=60)
        first = wait_for_marker(server, "Ark 工作区/ticker/tick-1.md", 30)
        wait_for_marker(server, "Ark 工作区/ticker/hold-start-1.md", 30)
        wait_for_settled_runs(server, "scheduled tick", 1)

        # boundary two arrives while hold-1 is in flight: skipped, not queued
        clock.advance(seconds=60)
        assert wait_for_marker(server, "Ark 工作区/ticker/tick-2.md", 30) is not None
        assert marker(server, "Ark 工作区/ticker/hold-1.md") is None  # hold-1 spans this boundary
        assert marker(server, "Ark 工作区/ticker/hold-2.md") is None
        wait_for_settled_runs(server, "scheduled tick", 2)  # tick-2's slot is free again

        # the hold completes when the serving clock passes its target (still before the
        # next boundary); once both runs' snapshots have committed their slots are free,
        # so boundary three starts hold-2 exactly one skipped trigger after hold-1
        clock.advance(seconds=10)
        wait_for_marker(server, "Ark 工作区/ticker/hold-1.md", 30)
        wait_for_settled_runs(server, "scheduled hold", 1)
        time.sleep(0.1)  # let the scheduler release hold-1's run slot after its commit
        clock.advance(seconds=50)
        # boundary three was processed (tick-3 is its artifact) - hold-2 started there
        wait_for_marker(server, "Ark 工作区/ticker/tick-3.md", 30)
        # Wait until hold-2 has actually entered its in-flight span before advancing again;
        # a marker from the sibling tick job alone does not prove this job has started.
        wait_for_marker(server, "Ark 工作区/ticker/hold-start-2.md", 30)
        # hold-2 runs only once its own hold target passes the serving clock (boundary
        # four lands inside its hold and is skipped the same way)
        clock.advance(seconds=70)
        second = wait_for_marker(server, "Ark 工作区/ticker/hold-2.md", 30)
        markers = {
            "tick-1": first,
            "tick-2": marker(server, "Ark 工作区/ticker/tick-2.md"),
            "hold-1": marker(server, "Ark 工作区/ticker/hold-1.md"),
            "hold-2": second,
        }
        assert markers["tick-2"] is not None and markers["hold-1"] is not None
        hold_starts = [datetime.fromisoformat(markers[key]) for key in ("hold-1", "hold-2")]
        skip_gap = (hold_starts[1] - hold_starts[0]).total_seconds()  # 120s: the skipped
        # boundary is the difference; an overlap-allowing scheduler would have started
        # run two 60s after run one instead of at the next unskipped boundary

        log = server.log.read_text(encoding="utf-8", errors="replace")
        broken_tick = marker(server, "Ark 工作区/brokenticker/tick-1.md")
        rows = mcp(server, "history", {"source": "plugin:ticker"}).content[0].text

    assert save_manifest({
        "states": states,
        "marker_starts": {"tick-2_seen": markers["tick-2"] is not None, "hold_runs": 2},
        "overlap_gap_seconds_over_100": skip_gap > 100,
        "failure_reported_in_log": "scheduled task ticker:boom failed: boom" in log,
        "escape_refused_in_log": "scheduled task ticker:escape failed" in log
                                 and "own data directory" in log,
        "escape_absent": not (server.vault / "Ark 工作区/escape.md").exists(),
        "broken_registration_rolled_back": states["brokenticker"] == "error" and broken_tick is None,
        "marker_snapshots_attributed": "plugin:ticker" in rows,
    }) == {
        "states": {"ticker": "enabled", "brokenticker": "error"},
        "marker_starts": {"tick-2_seen": True, "hold_runs": 2},
        "overlap_gap_seconds_over_100": True,
        "failure_reported_in_log": True,
        "escape_refused_in_log": True,
        "escape_absent": True,
        "broken_registration_rolled_back": True,
        "marker_snapshots_attributed": True,
    }
