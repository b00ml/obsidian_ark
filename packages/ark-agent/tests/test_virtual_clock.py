"""The virtual clock controller's own failure modes, listed before the code.

The controller is the test double for the wall clock (an external boundary). Its public
protocol is the production `Scheduler(clock=..., sleep=...)` seam: calling it answers the
virtual now, `sleep(delay)` waits until virtual time reaches `now + delay`, `advance()`
moves virtual time forward and promptly wakes every waiter, and `advance_to()` re-anchors
the clock absolutely (the per-boot rebasing the `.env` ARK_CLOCK_BASE seam expressed).
Every scenario here mirrors the production geometry: the sleeper lives on a background
thread's event loop (the serving loop) and the controller is driven from the test thread.
"""

import asyncio
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest

from virtual_clock import VirtualClock


class LoopThread:
    """A background event loop, the way `ServerRuntime` serves: tasks sleep here, the
    test thread advances the clock and must wake them across the thread boundary."""

    def __init__(self):
        self.ready = threading.Event()
        self.loop = None

        def main():
            self.loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self.loop)
            self.ready.set()
            self.loop.run_forever()

        self.thread = threading.Thread(target=main, daemon=True)
        self.thread.start()
        self.ready.wait(5)

    def run(self, coroutine):
        """Start a coroutine on the loop and return its future (not awaited here)."""
        return asyncio.run_coroutine_threadsafe(coroutine, self.loop)

    def close(self):
        if self.loop.is_running():
            async def cancel_pending():
                current = asyncio.current_task()
                pending = [task for task in asyncio.all_tasks() if task is not current]
                for task in pending:
                    task.cancel()
                await asyncio.gather(*pending, return_exceptions=True)
                self.loop.call_soon(self.loop.stop)

            asyncio.run_coroutine_threadsafe(cancel_pending(), self.loop).result(5)
        self.thread.join(5)


@pytest.fixture
def loop_thread():
    thread = LoopThread()
    yield thread
    thread.close()


def wait_done(future, timeout=5):
    return future.result(timeout)


async def sleep_on(clock, delay, started, finished):
    started.set()
    await clock.sleep(delay)
    finished.set()


def test_clock_answers_aware_utc_and_starts_at_the_given_moment():
    start = datetime(2026, 11, 23, 9, tzinfo=timezone.utc)
    clock = VirtualClock(start)
    assert clock() == start
    assert clock().tzinfo is not None


def test_default_start_is_the_real_wall_clock_now():
    clock = VirtualClock()
    assert abs((datetime.now(timezone.utc) - clock()).total_seconds()) < 5


def test_sleep_with_a_nonpositive_delay_returns_at_once(loop_thread):
    clock = VirtualClock(datetime(2026, 11, 23, 9, tzinfo=timezone.utc))
    done = threading.Event()
    wait_done(loop_thread.run(sleep_on(clock, 0, threading.Event(), done)))
    assert done.is_set()


def test_a_fire_measured_before_an_advance_is_never_lost(loop_thread):
    """The Scheduler shape: the loop computes `fire` and the delay from the clock, an
    advance slips in before the sleep registers, and the loop still completes - the
    registration anchors the due under the lock (no lost wakeup) and the loop's own
    re-check runs the job once the wake lands past the fire."""
    clock = VirtualClock(datetime(2026, 11, 23, 9, tzinfo=timezone.utc))
    ran = threading.Event()
    fire = clock() + timedelta(seconds=40)

    async def loop_shape():
        delay = (fire - clock()).total_seconds()  # measured before the advance below
        if delay > 0:
            await clock.sleep(delay)
        if clock() >= fire:
            ran.set()

    future = loop_thread.run(loop_shape())
    time.sleep(0.1)  # the loop registered its waiter before the advances below
    clock.advance(seconds=30)
    clock.advance(seconds=40)
    assert ran.wait(5)
    wait_done(future)


def test_advance_moves_time_and_wakes_one_waiter(loop_thread):
    clock = VirtualClock(datetime(2026, 11, 23, 9, tzinfo=timezone.utc))
    started, finished = threading.Event(), threading.Event()
    future = loop_thread.run(sleep_on(clock, 40, started, finished))
    assert started.wait(5)
    time.sleep(0.1)  # the waiter is registered: advancing is what may wake it
    assert not finished.is_set()
    clock.advance(seconds=40)
    assert finished.wait(5)
    wait_done(future)
    assert clock() == datetime(2026, 11, 23, 9, 0, 40, tzinfo=timezone.utc)


def test_advance_wakes_every_due_waiter_and_spares_the_future_one(loop_thread):
    clock = VirtualClock(datetime(2026, 11, 23, 9, tzinfo=timezone.utc))
    early, late = threading.Event(), threading.Event()
    loop_thread.run(sleep_on(clock, 10, threading.Event(), early))
    loop_thread.run(sleep_on(clock, 90, threading.Event(), late))
    time.sleep(0.1)
    clock.advance(seconds=30)
    assert early.wait(5)
    assert not late.is_set()
    clock.advance(seconds=60)
    assert late.wait(5)


def test_advance_accepts_minutes_and_combines_with_seconds():
    clock = VirtualClock(datetime(2026, 11, 23, 9, tzinfo=timezone.utc))
    clock.advance(minutes=2, seconds=7)
    assert clock() == datetime(2026, 11, 23, 9, 2, 7, tzinfo=timezone.utc)


def test_advance_backwards_is_refused():
    clock = VirtualClock(datetime(2026, 11, 23, 9, tzinfo=timezone.utc))
    clock.advance(seconds=10)
    with pytest.raises(ValueError):
        clock.advance(seconds=-1)
    assert clock() == datetime(2026, 11, 23, 9, 0, 10, tzinfo=timezone.utc)


def test_advance_to_rebases_absolutely_in_both_directions_and_wakes_due_waiters(loop_thread):
    clock = VirtualClock(datetime(2026, 11, 23, 9, tzinfo=timezone.utc))
    waiter = threading.Event()
    loop_thread.run(sleep_on(clock, 60, threading.Event(), waiter))
    time.sleep(0.1)
    clock.advance_to(datetime(2026, 11, 23, 9, 5, tzinfo=timezone.utc))  # forward, past the due
    assert waiter.wait(5)
    clock.advance_to(datetime(2026, 11, 23, 8, tzinfo=timezone.utc))  # backward: a rebase
    assert clock() == datetime(2026, 11, 23, 8, tzinfo=timezone.utc)
    clock.advance_to(datetime(2026, 11, 23, 8, 0, 1, tzinfo=timezone.utc))  # forward again
    assert clock() == datetime(2026, 11, 23, 8, 0, 1, tzinfo=timezone.utc)


def test_a_cancelled_sleep_leaves_no_entry_behind(loop_thread):
    clock = VirtualClock(datetime(2026, 11, 23, 9, tzinfo=timezone.utc))
    started, finished = threading.Event(), threading.Event()
    future = loop_thread.run(sleep_on(clock, 3600, started, finished))
    assert started.wait(5)
    time.sleep(0.1)
    future.cancel()
    time.sleep(0.2)
    clock.advance(seconds=3600)  # must not raise on the dropped waiter
    assert not finished.is_set()


def test_advancing_past_a_waiter_on_a_dead_loop_still_moves_time(loop_thread):
    clock = VirtualClock(datetime(2026, 11, 23, 9, tzinfo=timezone.utc))
    started = threading.Event()
    loop_thread.run(sleep_on(clock, 30, started, threading.Event()))
    assert started.wait(5)
    time.sleep(0.1)
    loop_thread.close()  # the serving loop died without draining its waiter
    clock.advance(seconds=30)  # time moves on; the stale wake is dropped, not raised
    assert clock() == datetime(2026, 11, 23, 9, 0, 30, tzinfo=timezone.utc)


def test_sequential_sleeps_each_see_the_current_time(loop_thread):
    """The Scheduler loop shape: wake, run, re-sleep for the next fire - the second sleep
    registers against the advanced now, not the moment the first one started from."""
    clock = VirtualClock(datetime(2026, 11, 23, 9, tzinfo=timezone.utc))
    log = []

    async def loop_shape():
        for delay in (60, 60):
            began = clock()
            await clock.sleep(delay)
            log.append((began, clock()))

    future = loop_thread.run(loop_shape())
    time.sleep(0.1)
    clock.advance(seconds=60)
    time.sleep(0.1)
    clock.advance(seconds=60)
    wait_done(future)
    assert log == [
        (datetime(2026, 11, 23, 9, tzinfo=timezone.utc),
         datetime(2026, 11, 23, 9, 1, tzinfo=timezone.utc)),
        (datetime(2026, 11, 23, 9, 1, tzinfo=timezone.utc),
         datetime(2026, 11, 23, 9, 2, tzinfo=timezone.utc)),
    ]


def test_a_late_registered_sleep_still_wakes_on_its_intended_moment(loop_thread):
    """The serving loop can be busy (a run committing blocks it) between reading the clock
    and registering the wait: the sleep anchors at the read the delay was computed from,
    so the advance that passes the intended fire wakes it, however late the wait started."""
    clock = VirtualClock(datetime(2026, 11, 23, 9, tzinfo=timezone.utc))
    finished = threading.Event()

    async def loop_shape():
        fire = clock() + timedelta(seconds=60)
        delay = (fire - clock()).total_seconds()
        time.sleep(0.3)  # the loop is busy; an advance slips in before the wait registers
        await clock.sleep(delay)
        finished.set()

    future = loop_thread.run(loop_shape())
    time.sleep(0.1)  # the loop read the clock (anchor taken), then went busy
    clock.advance(seconds=30)  # lands before the registration; must not shift the anchor
    assert not finished.is_set()
    clock.advance(seconds=30)  # the intended fire (60s after the anchor)
    assert finished.wait(5)
    wait_done(future)
