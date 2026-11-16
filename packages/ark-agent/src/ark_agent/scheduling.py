"""One cron scheduler inside the serving process. Plugins register through `ctx.schedule`.

croniter turns an expression and an explicit timezone into the trigger moments; everything
around it - waiting, the at-most-one-run rule, failure reporting and cleanup - is this
module, because the plugin contract (one run per registration at a time, no trigger replay
on registration, no second host) is Ark's, not the library's.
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


class _Job:
    """One registered schedule: its identity, callback, loop task and the run in flight."""

    __slots__ = ("id", "callback", "loop", "running")

    def __init__(self, id, callback):
        self.id = id
        self.callback = callback
        self.loop = None
        self.running = None


class Scheduler:
    """Drives registered cron jobs on the serving loop.

    At most one run per registration at any moment: a trigger arriving while a run is in
    flight is skipped, not queued. The first fire of a registration is the next matching
    time after it - history is never replayed. A failed run is reported and the next
    trigger still runs.
    """

    def __init__(self, clock=wall_clock, sleep=asyncio.sleep):
        self.clock = clock
        self._sleep = sleep
        self._jobs: dict[str, _Job] = {}

    def register(self, id: str, expression: str, callback, *, timezone: str = "UTC"):
        """Start one cron job and return the disposer that stops it and its in-flight run."""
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
        job.loop = asyncio.get_running_loop().create_task(self._loop(job, expression, zone))
        self._jobs[id] = job
        return self._disposer(id, job)

    async def drain(self):
        """Stop every loop (no further triggers), then let in-flight runs finish."""
        loops = []
        for job in self._jobs.values():
            job.loop.cancel()
            loops.append(job.loop)
        await asyncio.gather(*loops, return_exceptions=True)
        running = [job.running for job in self._jobs.values() if job.running is not None]
        self._jobs.clear()
        await asyncio.gather(*running, return_exceptions=True)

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
            LOG.warning("scheduled task %s failed: %s", job.id, e)
        finally:
            job.running = None
