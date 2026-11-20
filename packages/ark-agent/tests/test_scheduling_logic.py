"""Scheduling time computation and the per-job run rules, as pure logic.

These supplement the real-service scenarios (`test_schedule_serve.py`,
`test_restart_catchup_serve.py`): timezone offsets, critical moments, restart windows,
folded catch-ups and registration validation are choreographed here against an injected
clock, because real time cannot cross a boundary on demand.
"""

import asyncio
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from ark_agent.plugins import should_settle
from ark_agent.scheduling import Scheduler, missed_a_trigger, next_fire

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


class FakeProgress:
    """A progress store the test answers by hand; every save call is recorded."""

    def __init__(self, handled):
        self.handled = handled
        self.saved = []

    async def load(self):
        return self.handled

    async def save(self, moment):
        self.saved.append(moment)


def test_a_trigger_missed_in_the_restart_window_and_the_moments_that_do_not_count():
    """The whole catch-up decision: one boolean - was a due moment left unhandled.

    A moment at the window's start (`after`) is the handled trigger itself and does not
    count; a moment at its end (`before`) does, so a boundary landing exactly on the
    restart decision is caught up; every missed moment inside folds into that one boolean
    and therefore into one run.
    """
    utc = timezone.utc
    handled = datetime(2026, 11, 17, 10, 0, 30, tzinfo=utc)
    assert missed_a_trigger("* * * * *", utc, handled, datetime(2026, 11, 17, 10, 1, 20, tzinfo=utc))
    assert missed_a_trigger("* * * * *", utc, handled, datetime(2026, 11, 17, 10, 1, 0, tzinfo=utc))
    assert missed_a_trigger("* * * * *", utc, handled, datetime(2026, 11, 17, 12, 0, tzinfo=utc))
    assert not missed_a_trigger("* * * * *", utc, handled, datetime(2026, 11, 17, 10, 0, 40, tzinfo=utc))
    assert not missed_a_trigger("* * * * *", utc, handled, handled)

    hourly = "0 * * * *"
    assert missed_a_trigger(hourly, utc, datetime(2026, 11, 17, 9, 30, tzinfo=utc),
                            datetime(2026, 11, 17, 11, 0, tzinfo=utc))
    assert not missed_a_trigger(hourly, utc, datetime(2026, 11, 17, 10, 0, 30, tzinfo=utc),
                                datetime(2026, 11, 17, 10, 50, tzinfo=utc))


def test_the_restart_window_is_judged_in_the_schedule_timezone_and_across_a_dst_switch():
    shanghai = ZoneInfo("Asia/Shanghai")
    daily = "30 9 * * *"  # 09:30 Shanghai = 01:30 UTC
    handled = datetime(2026, 11, 17, 0, 30, tzinfo=timezone.utc)
    assert not missed_a_trigger(daily, shanghai, handled, datetime(2026, 11, 17, 1, 0, tzinfo=timezone.utc))
    assert missed_a_trigger(daily, shanghai, handled, datetime(2026, 11, 17, 2, 0, tzinfo=timezone.utc))

    berlin = ZoneInfo("Europe/Berlin")  # 2026-03-29 switches CET to CEST at 02:00 local
    handled = datetime(2026, 3, 29, 6, 15, tzinfo=timezone.utc)  # 08:15 local, before that day's 09:00
    assert not missed_a_trigger("0 9 * * *", berlin, handled, datetime(2026, 3, 29, 6, 45, tzinfo=timezone.utc))
    assert missed_a_trigger("0 9 * * *", berlin, handled, datetime(2026, 3, 29, 7, 30, tzinfo=timezone.utc))
    # the 09:00 fire holds local wall time across the switch: 07:00 UTC on the CEST day


def test_the_window_judgment_reads_the_registration_current_expression():
    """A plan changed between restarts judges the downtime with its new expression."""
    handled = datetime(2026, 11, 17, 10, 0, tzinfo=timezone.utc)
    restart = datetime(2026, 11, 17, 10, 5, tzinfo=timezone.utc)
    assert missed_a_trigger("* * * * *", timezone.utc, handled, restart)
    assert not missed_a_trigger("0 * * * *", timezone.utc, handled, restart)


def test_startup_anchors_a_fresh_registration_and_catches_up_a_missed_window_once():
    async def scenario():
        clock = FakeClock(T0)
        stepper = Stepper()
        scheduler = Scheduler(clock=clock.now, sleep=stepper.sleep)
        runs = []

        def recorder(name):
            async def tick():
                runs.append((name, clock.now()))
            return tick

        fresh = FakeProgress(None)  # a first registration: no stored moment
        stale = FakeProgress(datetime(2026, 11, 17, 9, 58, tzinfo=timezone.utc))  # 09:59 and 10:00 missed
        current = FakeProgress(datetime(2026, 11, 17, 10, 0, 30, tzinfo=timezone.utc))  # nothing missed yet
        disposers = [scheduler.register(name, "* * * * *", recorder(name), progress=store)
                     for name, store in (("fresh", fresh), ("stale", stale), ("current", current))]
        await asyncio.sleep(0.02)

        assert fresh.saved == [T0]  # the anchor is the registration moment: no history replay
        assert stale.saved == [] and current.saved == []
        assert runs == [("stale", T0)]  # one catch-up run started at once, before any boundary

        await step(clock, stepper, 40)  # 10:01:00 — every job fires its regular trigger
        boundary = datetime(2026, 11, 17, 10, 1, tzinfo=timezone.utc)
        assert runs == [("stale", T0), ("fresh", boundary), ("stale", boundary), ("current", boundary)]
        for disposer in disposers:
            await disposer()

    asyncio.run(scenario())


def test_the_catch_up_run_blocks_triggers_and_a_stop_lets_it_finish():
    async def scenario():
        clock = FakeClock(T0)
        stepper = Stepper()
        scheduler = Scheduler(clock=clock.now, sleep=stepper.sleep)
        gate = asyncio.Event()
        held = []

        async def hold():
            held.append(clock.now())
            await gate.wait()

        stale = FakeProgress(datetime(2026, 11, 17, 9, 58, tzinfo=timezone.utc))
        scheduler.register("hold", "* * * * *", hold, progress=stale)
        await asyncio.sleep(0.02)  # the catch-up run is in flight and holds the only slot
        assert held == [T0] and stale.saved == []

        draining = asyncio.create_task(scheduler.drain())  # no further triggers, then the run
        await asyncio.sleep(0.02)
        await step(clock, stepper, 40)  # 10:01:00 arrives mid-run: skipped, the loop is already gone
        gate.set()  # the run finishes and settles its writes before the stop returns
        await draining
        assert held == [T0]  # completed, not cancelled

    asyncio.run(scenario())


def test_a_broken_progress_store_is_survived_and_the_job_still_fires():
    async def scenario():
        clock = FakeClock(T0)
        stepper = Stepper()
        scheduler = Scheduler(clock=clock.now, sleep=stepper.sleep)
        fired = []

        async def tick():
            fired.append(clock.now())

        class Broken:
            async def load(self):
                raise RuntimeError("unreadable")

            async def save(self, moment):
                raise RuntimeError("unwritable")

        disposer = scheduler.register("tick", "* * * * *", tick, progress=Broken())
        await asyncio.sleep(0.02)
        assert fired == []  # no catch-up: the decision failed and was reported, not fatal

        await step(clock, stepper, 40)  # 10:01:00 — the loop lives on
        assert fired == [datetime(2026, 11, 17, 10, 1, tzinfo=timezone.utc)]
        await disposer()

    asyncio.run(scenario())


# --- the throttled progress contract (ticket ui-04): the handled-through moment is
# --- recorded only when a run wrote, when the last record is an hour behind, at the
# --- first record, and at a graceful stop ---


def test_the_throttled_settle_decision_answers_the_three_contract_cases():
    utc = timezone.utc
    saved = datetime(2026, 11, 17, 10, 0, tzinfo=utc)

    # a run that wrote settles inside its own snapshot, however fresh the last record is
    assert should_settle(saved + timedelta(seconds=10), saved, True)
    # an unknown cursor settles at the first chance: nothing recorded yet
    assert should_settle(saved, None, False)
    # the hour gap settles a quiet run exactly at the threshold, not a second before
    assert should_settle(saved + timedelta(minutes=60), saved, False)
    assert not should_settle(saved + timedelta(minutes=59, seconds=59), saved, False)
    assert not should_settle(saved + timedelta(seconds=30), saved, False)
    # the clock never judges backwards: a rebased-earlier clock simply does not settle
    assert not should_settle(saved - timedelta(minutes=90), saved, False)


def test_a_graceful_stop_settles_every_catch_up_progress_at_the_exit_moment():
    """Condition three of the throttled contract: the shutdown path records the exit
    moment once per catch-up registration, however quiet the runs were - so a graceful
    exit loses no window, and a hard kill leaves it to one merged catch-up run."""

    class Recording:
        """A progress store the test answers by hand; every save call is recorded."""

        def __init__(self, handled):
            self.handled = handled
            self.saved = []

        async def load(self):
            return self.handled

        async def save(self, moment):
            self.saved.append(moment)

    class Broken:
        async def load(self):
            raise RuntimeError("unreadable")

        async def save(self, moment):
            raise RuntimeError("unwritable")

    async def scenario():
        clock = FakeClock(T0)
        stepper = Stepper()
        scheduler = Scheduler(clock=clock.now, sleep=stepper.sleep)
        ran = []

        async def quiet():
            ran.append(clock.now())  # writes nothing: no run settles on its own

        anchored = Recording(T0)  # anchored at registration, quiet since
        hour_behind = Recording(T0 - timedelta(minutes=90))  # cursor stale, nothing written
        scheduler.register("plain", "* * * * *", quiet)  # no catch_up: no progress anywhere
        scheduler.register("anchored", "* * * * *", quiet, progress=anchored)
        scheduler.register("stale", "* * * * *", quiet, progress=hour_behind)
        scheduler.register("broken", "* * * * *", quiet, progress=Broken())
        await asyncio.sleep(0.02)
        await step(clock, stepper, 40)  # 10:01:00 — one quiet boundary, no saves
        assert anchored.saved == [] and hour_behind.saved == []

        exit_moment = T0 + timedelta(seconds=140)  # 10:02:40, the moment drain is called
        clock.advance(100)
        await scheduler.drain()  # a broken store must not block the others' settlement
        assert ran and anchored.saved == [exit_moment] and hour_behind.saved == [exit_moment]

    asyncio.run(scenario())


def test_a_graceful_stop_never_sets_the_cursor_past_a_failed_run_s_window():
    """The failure half of the exit settlement: a failed run settles nothing (a run
    settles only after success), so the graceful stop must not jump the cursor over the
    window that run was responsible for either - the stored moment stands and the failed
    window replays once, idempotently, on the next start, which is exactly the cost the
    catch-up contract already accepts. This holds for a failure that happened earlier in
    the process and for one that lands while the stop itself waits on the in-flight run;
    a registration without a failed run still settles at the exit moment as before."""

    async def scenario():
        clock = FakeClock(T0)
        stepper = Stepper()
        scheduler = Scheduler(clock=clock.now, sleep=stepper.sleep)
        ran = []
        gate = asyncio.Event()

        async def boom():
            ran.append(clock.now())
            raise RuntimeError("scan exploded")

        async def hold_then_boom():
            ran.append(clock.now())
            await gate.wait()
            raise RuntimeError("late explosion")

        async def quiet():
            ran.append(clock.now())

        stale = datetime(2026, 11, 17, 9, 58, tzinfo=timezone.utc)  # 09:59 and 10:00 missed
        early, late, calm = FakeProgress(stale), FakeProgress(stale), FakeProgress(T0)
        scheduler.register("early", "* * * * *", boom, progress=early)
        scheduler.register("late", "* * * * *", hold_then_boom, progress=late)
        scheduler.register("calm", "* * * * *", quiet, progress=calm)
        await asyncio.sleep(0.02)  # both catch-up runs start: early fails at once, late holds
        assert ran == [T0, T0] and early.saved == [] and late.saved == []

        draining = asyncio.create_task(scheduler.drain())  # no further triggers, then the runs
        await asyncio.sleep(0.02)
        gate.set()  # late's run now fails while the stop waits on it
        await draining

        assert early.saved == [] and late.saved == []  # neither failed window is jumped over
        assert calm.saved == [T0]  # an unfailed registration settles at the exit moment

    asyncio.run(scenario())
