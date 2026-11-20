"""One cron scheduler inside the serving process. Plugins register through `ctx.schedule`.

croniter turns an expression and an explicit timezone into the trigger moments; everything
around it - waiting, the at-most-one-run rule, failure reporting, the restart catch-up
decision and cleanup - is this module, because the plugin contract (one run per
registration at a time, no trigger replay on registration, at most one merged catch-up run
after downtime, no second host) is Ark's, not the library's.
"""

import asyncio
import logging
import os
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from croniter import croniter

LOG = logging.getLogger("ark.schedule")

_BOOT = datetime.now(timezone.utc)


def wall_clock() -> datetime:
    """The serving process clock: real UTC now.

    ARK_CLOCK_BASE is a test-only seam (docs/testing.md): when set, the clock starts at that
    moment when the scheduler module loads and then advances at real speed, so a real-service
    scenario can wait for a boundary that is minutes ahead instead of a day. Production never
    sets it and always reads the wall clock.
    """
    now = datetime.now(timezone.utc)
    base = os.environ.get("ARK_CLOCK_BASE")
    if not base:
        return now
    started = datetime.fromisoformat(base)
    if started.tzinfo is None:
        started = started.replace(tzinfo=timezone.utc)
    return started + (now - _BOOT)


def next_fire(expression: str, zone, after: datetime) -> datetime:
    """The next trigger strictly after `after`, computed in the schedule's timezone.

    croniter reads the timezone from the start moment, so `after` is converted first; a
    moment that is itself a match yields the following match, never a replay.
    """
    return croniter(expression, after.astimezone(zone)).get_next(datetime)


def missed_a_trigger(expression: str, zone, after: datetime, before: datetime) -> bool:
    """The one catch-up decision: did a due moment fall unhandled into (after, before]?

    `after` is the handled-through moment, so a trigger exactly there is the handled run
    itself and never counts; `before` is the decision moment, so a trigger exactly there -
    a boundary landing on the restart - is caught up. Every missed moment inside folds into
    this one boolean and therefore into one run; the window is never replayed tick by tick.
    """
    return next_fire(expression, zone, after) <= before


class _Job:
    """One registered schedule: its identity, callback, loop task and the run in flight."""

    __slots__ = ("id", "callback", "loop", "running", "on_start", "progress", "failed_run")

    def __init__(self, id, callback):
        self.id = id
        self.callback = callback
        self.loop = None
        self.running = None
        self.on_start = None
        self.progress = None
        self.failed_run = False  # a failed run leaves its trigger window unrecorded


class Scheduler:
    """Drives registered cron jobs on the serving loop.

    At most one run per registration at any moment: a trigger arriving while a run is in
    flight is skipped, not queued - the startup catch-up run holds the same slot. The first
    fire of a registration is the next matching time after it - history is never replayed.
    A failed run is reported and the next trigger still runs.
    """

    def __init__(self, clock=wall_clock, sleep=asyncio.sleep):
        self.clock = clock
        self._sleep = sleep
        self._jobs: dict[str, _Job] = {}

    def register(self, id: str, expression: str, callback, *, timezone: str = "UTC", progress=None):
        """Start one cron job and return the disposer that stops it and its in-flight run.

        `progress` opts the job into restart catch-up: its load() answers the handled-through
        moment (None for a first registration) and its save(moment) records one. Before the
        loop's first fire, a fresh registration is anchored at now and a restart whose
        handled moment predates a due trigger starts exactly one catch-up run.
        """
        if not isinstance(id, str) or not id.strip():
            raise ValueError("schedule id must be nonempty text")
        if id in self._jobs:
            raise ValueError(f"schedule id already registered: {id}")
        if not isinstance(expression, str) or not croniter.is_valid(expression):
            raise ValueError(f"invalid cron expression: {expression!r}")
        if not callable(callback):
            raise ValueError("schedule callback must be callable")
        try:
            zone = ZoneInfo(timezone)
        except (ValueError, KeyError):
            raise ValueError(f"unknown schedule timezone: {timezone!r}") from None
        job = _Job(id, callback)
        if progress is not None:
            job.progress = progress
            job.on_start = self._startup(id, expression, zone, progress)
        job.loop = asyncio.get_running_loop().create_task(self._loop(job, expression, zone))
        self._jobs[id] = job
        return self._disposer(id, job)

    def _startup(self, id, expression, zone, progress):
        """The once-per-registration catch-up decision, made before the loop's first fire.

        A state failure is reported and leaves the job on its ordinary future triggers; the
        stored moment is authoritative, so the next start reads it again.
        """
        async def start():
            try:
                handled = await progress.load()
                if handled is None:
                    await progress.save(self.clock())  # a fresh registration anchors now: no replay
                    return False
                return missed_a_trigger(expression, zone, handled, self.clock())
            except Exception as e:
                LOG.warning("schedule %s startup state failed: %s", id, e)
                return False
        return start

    async def drain(self):
        """Stop every loop (no further triggers), let in-flight runs finish, then settle
        every catch-up registration's progress at the exit moment (the third condition of
        the throttled save contract): a graceful stop records the exit even over quiet
        runs, so the next start replays nothing. A registration whose run failed does not
        settle - the failure left its window unrecorded on purpose (a run settles only
        after success), so recording the exit would move the handled moment past a trigger
        that never succeeded and swallow the one idempotent re-run the catch-up contract
        promises; the stored moment stands and the window replays on the next start. The
        check reads the flag after the runs finish, so a failure that lands while the stop
        itself waits is covered too. One failing store is reported and the others still
        settle."""
        loops = []
        for job in self._jobs.values():
            job.loop.cancel()
            loops.append(job.loop)
        await asyncio.gather(*loops, return_exceptions=True)
        running = [job.running for job in self._jobs.values() if job.running is not None]
        settling = [job for job in self._jobs.values() if job.progress is not None]
        self._jobs.clear()
        await asyncio.gather(*running, return_exceptions=True)
        for job in settling:
            if job.failed_run:
                continue  # the failed window stays behind the stored cursor: it re-runs on restart
            try:
                await job.progress.save(self.clock())
            except Exception as e:
                LOG.warning("schedule progress save on stop failed: %s", e)

    def _disposer(self, id, job):
        async def dispose():
            job.loop.cancel()
            await asyncio.gather(job.loop, return_exceptions=True)
            running, job.running = job.running, None
            if running is not None:
                await asyncio.gather(running, return_exceptions=True)
            self._jobs.pop(id, None)

        return dispose

    async def _loop(self, job, expression, zone):
        try:
            if job.on_start is not None and await job.on_start():
                job.running = asyncio.create_task(self._run(job))  # the catch-up run: one, non-reentrant
            while True:
                fire = next_fire(expression, zone, self.clock())
                while (delay := (fire - self.clock()).total_seconds()) > 0:
                    await self._sleep(delay)
                if job.running is None:
                    job.running = asyncio.create_task(self._run(job))
        except asyncio.CancelledError:
            raise
        except Exception as e:
            LOG.error("scheduled task %s stopped: %s", job.id, e)

    async def _run(self, job):
        try:
            await job.callback()
        except asyncio.CancelledError:
            raise
        except Exception as e:
            job.failed_run = True  # remembered past job.running: the exit settlement reads it
            LOG.warning("scheduled task %s failed: %s", job.id, e)
        finally:
            job.running = None
