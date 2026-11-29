"""The advanceable virtual clock: the test double for the wall clock boundary.

The production scheduler takes its time through the `Scheduler(clock=..., sleep=...)`
injection seam (`ServerRuntime(scheduler_factory=...)` threads a controller in); this
class implements that protocol deterministically. Calling the controller answers the
virtual now; `sleep(delay)` waits until virtual time reaches `now + delay`; `advance()`
moves virtual time forward and promptly wakes every waiter, so a minute-boundary scenario
costs milliseconds instead of minutes; `advance_to()` re-anchors the clock absolutely,
which is how a scenario expresses downtime (the restart lands with the clock already past
the missed boundaries).

Threads: the scheduler runs on the serving loop (a background thread) while the test
thread calls `advance`/`advance_to`. Registration of a waiter and every time move happen
under one lock, so a waiter whose moment already passed returns at once (no lost wakeup),
and wakes cross threads through `call_soon_threadsafe`.

Anchoring: the production loop computes its delay as `fire - clock()` and then waits - a
busy serving loop (a run committing blocks it) can register that sleep long after the
read, so anchoring the delay at registration time would let the wake drift past the fire.
A sleep is therefore anchored at the moment the CALLING TASK last read the clock - the
same read the delay was computed from - and the wake lands on the intended moment even
when the wait started late.
"""

import asyncio
import threading
import time
from datetime import datetime, timedelta, timezone


def _debug(message: str) -> None:
    import os
    if os.environ.get("ARK_VC_DEBUG"):
        print(message, flush=True)


def _set_if_pending(future):
    if not future.done():
        future.set_result(None)


def settle(seconds: float = 0.5) -> None:
    """Real pause after the last advance of a silence scenario: the woken runs write and
    commit within tens of milliseconds on the virtual clock, so once this grace has
    passed, an absent artifact is an assertion, not a race. Scenarios that end in a
    restart need no grace - the graceful stop drains every run before returning."""
    time.sleep(seconds)


class VirtualClock:
    def __init__(self, start: datetime | None = None):
        self._now = start or datetime.now(timezone.utc)
        if self._now.tzinfo is None:
            self._now = self._now.replace(tzinfo=timezone.utc)
        self._lock = threading.Lock()
        self._waiters: list[tuple[datetime, asyncio.AbstractEventLoop, asyncio.Future]] = []
        self._reads: dict[asyncio.Task | None, datetime] = {}

    def __call__(self) -> datetime:
        """The virtual now - the production `Scheduler` clock callable. The calling task's
        read is remembered as the anchor for its next `sleep`."""
        try:
            task = asyncio.current_task()
        except RuntimeError:
            task = None  # a plain thread reading the clock outside any loop
        with self._lock:
            self._reads[task] = self._now
            return self._now

    def advance(self, seconds: float = 0, minutes: float = 0) -> None:
        """Move virtual time forward and wake every waiter the new now has passed."""
        delta = timedelta(seconds=seconds) + timedelta(minutes=minutes)
        if delta < timedelta(0):
            raise ValueError("the virtual clock only advances forward; use advance_to() to rebase")
        with self._lock:
            self._now += delta
            _debug(f"VC advance to={self._now.isoformat()}")
            self._wake_due_locked()

    def wait_for_sleepers(self, count: int = 1, timeout: float = 5) -> None:
        """Wait until the serving scheduler has registered its next virtual wake.

        This is a test-controller synchronization aid: it prevents an advance from racing
        the scheduler's initial registration, without relying on a guessed real-time delay.
        """
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self._lock:
                active = sum(not future.done() for _, _, future in self._waiters)
            if active >= count:
                return
            time.sleep(0.005)
        raise TimeoutError(f"scheduler registered fewer than {count} virtual sleepers")

    def advance_to(self, moment: datetime) -> None:
        """Anchor virtual time absolutely (forward or backward) and wake due waiters.

        This is the in-process form of the per-boot `.env` ARK_CLOCK_BASE rebase: a
        scenario stops the dying service (which settles at its own last moment) and then
        points the clock at the moment the next boot starts from.
        """
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        with self._lock:
            self._now = moment
            _debug(f"VC advance_to to={self._now.isoformat()}")
            self._wake_due_locked()

    async def sleep(self, delay: float) -> None:
        """Wait until virtual time reaches `anchor + delay`, where the anchor is the
        moment the calling task last read the clock (the production `Scheduler` sleep
        callable). A nonpositive delay, or a moment the clock has already passed, returns
        at once."""
        loop = asyncio.get_running_loop()
        future = loop.create_future()
        task = asyncio.current_task()
        with self._lock:
            anchor = self._reads.pop(task, None)
            if anchor is None:
                anchor = self._now
            due = anchor + timedelta(seconds=delay)
            if self._now >= due:
                _debug(f"VC sleep task={id(task) % 1000} IMMEDIATE due={due.isoformat()} now={self._now.isoformat()}")
                return
            entry = (due, loop, future)
            self._waiters.append(entry)
            _debug(f"VC sleep task={id(task) % 1000} anchor={anchor.isoformat()} delay={delay} due={due.isoformat()} now={self._now.isoformat()}")
        try:
            await future
        except asyncio.CancelledError:
            with self._lock:
                if entry in self._waiters:
                    self._waiters.remove(entry)
            raise

    def _wake_due_locked(self) -> None:
        due, self._waiters = self._waiters, []
        keep = []
        for entry in due:
            if entry[0] <= self._now:
                try:
                    entry[1].call_soon_threadsafe(_set_if_pending, entry[2])
                except RuntimeError:
                    pass  # the serving loop died without draining: drop the stale waiter
            else:
                keep.append(entry)
        self._waiters = keep
