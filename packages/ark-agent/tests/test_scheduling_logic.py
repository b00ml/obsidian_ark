"""Scheduling time computation and the per-job run rules, as pure logic.

These supplement the real-service scenarios (`test_schedule_serve.py`): timezone offsets,
critical moments, overlapping triggers and registration validation are choreographed here
against an injected clock, because real time cannot cross a boundary on demand.
"""

import asyncio
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from ark_agent.scheduling import Scheduler, next_fire

T0 = datetime(2026, 11, 17, 10, 0, 20, tzinfo=timezone.utc)  # 20s past a minute boundary


class FakeClock:
    """A clock the test moves by hand; the loop and the callbacks both read it."""

    def __init__(self, start):
        self.moment = start

    def now(self):
        return self.moment

    def advance(self, seconds):
        self.moment += timedelta(seconds=seconds)


class Stepper:
    """The injected wait boundary: the loop parks here until the test kicks it."""

    def __init__(self):
        self.kick = asyncio.Event()

    async def sleep(self, seconds):
        await self.kick.wait()
        self.kick.clear()


async def step(clock, stepper, seconds):
    """Advance the clock, release one loop wait and let the loop and its runs settle."""
    clock.advance(seconds)
    stepper.kick.set()
    await asyncio.sleep(0.02)
    await asyncio.sleep(0.02)


def test_next_fire_is_strictly_after_the_given_moment_and_keeps_the_schedule_timezone():
    shanghai = ZoneInfo("Asia/Shanghai")
    after = datetime(2026, 11, 17, 0, 0, tzinfo=timezone.utc)
    fired = next_fire("30 9 * * *", shanghai, after)
    assert fired == datetime(2026, 11, 17, 1, 30, tzinfo=timezone.utc)  # 09:30 in Shanghai

    boundary = datetime(2026, 11, 17, 9, 30, tzinfo=shanghai)
    assert next_fire("30 9 * * *", shanghai, boundary) == datetime(2026, 11, 18, 9, 30, tzinfo=shanghai)

    minute = next_fire("* * * * *", timezone.utc, datetime(2026, 11, 17, 12, 0, 30, tzinfo=timezone.utc))
    assert minute == datetime(2026, 11, 17, 12, 1, tzinfo=timezone.utc)
    assert next_fire("* * * * *", timezone.utc, minute) == datetime(2026, 11, 17, 12, 2, tzinfo=timezone.utc)


def test_next_fire_keeps_local_wall_time_across_a_dst_switch():
    berlin = ZoneInfo("Europe/Berlin")
    fired = next_fire("0 9 * * *", berlin, datetime(2026, 3, 28, 12, 0, tzinfo=berlin))
    assert (fired.date(), fired.hour) == (datetime(2026, 3, 29).date(), 9)  # switch day: wall clock holds
    assert fired.utcoffset() == timedelta(hours=2)  # CEST, one hour earlier in UTC than the CET day before

    fixed = timezone(timedelta(hours=8))
    assert next_fire("0 9 * * *", fixed, datetime(2026, 11, 17, 0, 0, tzinfo=timezone.utc)) == \
        datetime(2026, 11, 17, 1, 0, tzinfo=timezone.utc)  # 09:00 +08


def test_registration_refuses_bad_identity_expression_timezone_or_callback():
    async def scenario():
        scheduler = Scheduler(clock=FakeClock(T0).now)
        good = scheduler.register("good", "* * * * *", lambda: None)
        with pytest.raises(ValueError):
            scheduler.register("good", "* * * * *", lambda: None)  # duplicate stable id
        with pytest.raises(ValueError):
            scheduler.register("", "* * * * *", lambda: None)
        with pytest.raises(ValueError):
            scheduler.register("bad-expr", "0 wrong 1 * *", lambda: None)
        with pytest.raises(ValueError):
            scheduler.register("bad-type", 123, lambda: None)
        with pytest.raises(ValueError):
            scheduler.register("bad-zone", "* * * * *", lambda: None, timezone="Nowhere/Land")
        with pytest.raises(ValueError):
            scheduler.register("bad-callback", "* * * * *", "not callable")
        await good()

    asyncio.run(scenario())


def test_a_run_in_flight_skips_triggers_and_one_failure_does_not_block_the_rest():
    async def scenario():
        clock = FakeClock(T0)
        stepper = Stepper()
        scheduler = Scheduler(clock=clock.now, sleep=stepper.sleep)
        gate = asyncio.Event()
        held, broken, quick = [], [], []

        async def hold():
            held.append(clock.now())
            await gate.wait()

        async def boom():
            broken.append(clock.now())
            raise RuntimeError("boom")

        async def snap():
            quick.append(clock.now())

        disposers = [scheduler.register(name, "* * * * *", callback)
                     for name, callback in (("hold", hold), ("boom", boom), ("quick", snap))]
        await asyncio.sleep(0.02)  # the loops compute their first fire and park

        await step(clock, stepper, 40)  # 10:01:00 — all three run
        await step(clock, stepper, 60)  # 10:02:00 — hold is still in flight: trigger skipped
        await step(clock, stepper, 60)  # 10:03:00 — still skipped
        gate.set()
        await asyncio.sleep(0.02)
        await step(clock, stepper, 60)  # 10:04:00 — hold runs again, the others never stopped

        first, second = datetime(2026, 11, 17, 10, 1, tzinfo=timezone.utc), datetime(2026, 11, 17, 10, 4, tzinfo=timezone.utc)
        assert held == [first, second]  # the triggers at 10:02 and 10:03 arrived while run one flew
        assert len(broken) == 4 and len(quick) == 4  # every minute, failure or not
        for disposer in disposers:
            await disposer()

    asyncio.run(scenario())


def test_disposer_stops_the_job_and_registration_never_replays_the_past():
    async def scenario():
        clock = FakeClock(T0)
        stepper = Stepper()
        scheduler = Scheduler(clock=clock.now, sleep=stepper.sleep)
        fired = []

        async def tick():
            fired.append(clock.now())

        await asyncio.sleep(0.02)  # nothing fired between registration and the first boundary
        assert fired == []

        disposer = scheduler.register("tick", "* * * * *", tick)
        await asyncio.sleep(0.02)
        await step(clock, stepper, 40)  # 10:01:00 — the first fire, strictly after registration
        assert fired == [datetime(2026, 11, 17, 10, 1, tzinfo=timezone.utc)]

        await disposer()
        await step(clock, stepper, 60)
        assert fired == [datetime(2026, 11, 17, 10, 1, tzinfo=timezone.utc)]  # the loop is gone

    asyncio.run(scenario())
