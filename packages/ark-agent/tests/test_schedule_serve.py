"""Scheduled runs through the real service: registration, firing, isolation and bounds.

The only doubled boundary is time itself where a scenario must cross one (see
`ARK_CLOCK_BASE` in docs/testing.md); these scenarios run on the production clock and wait
for real minute boundaries, because a real subprocess must verify an actual scan.
"""

import time

import httpx
from test_operation_isolation_serve import mcp

TICKER_BACKEND = '''"""Probe plugin: scheduled runs write markers, fail, and try to escape."""

import asyncio


def setup(ctx):
    state = {"tick": 0, "hold": 0}

    async def tick():
        state["tick"] += 1
        await ctx.vault.write(f"tick-{state['tick']}.md", ctx.clock().isoformat())

    async def hold():
        started = ctx.clock().isoformat()
        await asyncio.sleep(65)  # span the next minute boundary: the trigger must be skipped
        state["hold"] += 1
        await ctx.vault.write(f"hold-{state['hold']}.md", started)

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
        time.sleep(2)
    raise AssertionError(f"marker never appeared: {path}")


def test_scheduled_runs_fire_report_failures_and_stay_in_their_directory(
    start_serve, tmp_path, monkeypatch, save_manifest
):
    home_plugin(tmp_path, monkeypatch, "ticker", TICKER_BACKEND)
    home_plugin(tmp_path, monkeypatch, "brokenticker", BROKEN_SCHEDULE_BACKEND)
    server = start_serve(toml='\n[plugins]\nenabled = ["ticker", "brokenticker"]\n')
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        catalog = {p["name"]: p["state"] for p in http.get("/v1/plugins").json()["plugins"]}
        states = {name: catalog[name] for name in ("ticker", "brokenticker")}
        assert states == {"ticker": "enabled", "brokenticker": "error"}

        first = wait_for_marker(server, "Ark 工作区/ticker/tick-1.md", 90)
        second = wait_for_marker(server, "Ark 工作区/ticker/hold-2.md", 300)
        markers = {
            "tick-1": first,
            "tick-2": marker(server, "Ark 工作区/ticker/tick-2.md"),
            "hold-1": marker(server, "Ark 工作区/ticker/hold-1.md"),
            "hold-2": second,
        }
        assert markers["tick-2"] is not None and markers["hold-1"] is not None
        from datetime import datetime

        hold_starts = [datetime.fromisoformat(markers[key]) for key in ("hold-1", "hold-2")]
        skip_gap = (hold_starts[1] - hold_starts[0]).total_seconds()  # ~120s: triggers skipped, not queued
        # an overlap-allowing scheduler would have started run two at the skipped trigger,
        # 60s after run one instead of at the next unskipped boundary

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
