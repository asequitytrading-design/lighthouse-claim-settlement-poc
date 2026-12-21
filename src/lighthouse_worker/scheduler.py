"""Runs the registered schedules (spec-async-jobs Q10) beside the engine, in every worker mode.

One timer per schedule. When a round is due, the worker claims it in the ``ScheduleStore`` (on Postgres one worker of
many wins; ``jobs/store.py``), runs it in a thread (the work is synchronous and must not block the loop that sends
PgQueuer's heartbeats), and records ``ok`` or the error's type. A failed round is logged once per error type and
tried again at the next round, as the old API threads did.

Schedule rounds do not count as activity: the embedded worker still stops after ``worker.idle_stop`` quiet seconds, so
in the API's process the schedules run only while people or jobs keep it awake (decided 2026-12-21).
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from lighthouse_poc.jobs.schedules import Schedule, ScheduleRegistry, ScheduleStore

from .metrics import WorkerMetrics

RECHECK = 30.0  # seconds before a schedule that is off in the profile is asked again (the setting may change)


class Scheduler:
    def __init__(
        self,
        profile: Any,
        schedules: ScheduleRegistry,
        store: ScheduleStore,
        *,
        logger: logging.Logger,
        metrics: WorkerMetrics,
    ):
        self.profile = profile
        self.schedules = schedules
        self.store = store
        self.logger = logger
        self.metrics = metrics

    def active(self) -> list[str]:
        return [s.name for s in self.schedules.all() if self._every(s) > 0]

    def _every(self, schedule: Schedule) -> float:
        try:
            return float(schedule.every(self.profile))
        except Exception as exc:  # noqa: BLE001 - a broken setting switches the schedule off, logged
            self.logger.warning(
                "schedule setting unreadable", extra={"schedule": schedule.name, "error_type": type(exc).__name__}
            )
            return 0.0

    async def run(self, stop: asyncio.Event) -> None:
        """Until ``stop`` is set; every schedule on its own timer."""
        tasks = [asyncio.create_task(self._loop(s, stop)) for s in self.schedules.all()]
        try:
            await stop.wait()
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _loop(self, schedule: Schedule, stop: asyncio.Event) -> None:
        failing: str | None = None
        while not stop.is_set():
            every = self._every(schedule)
            if every <= 0:
                await _sleep(stop, RECHECK)
                continue
            started = time.monotonic()
            status = await self.round(schedule, every, failing)
            if status is not None:
                failing = None if status == "ok" else status
            await _sleep(stop, max(0.0, every - (time.monotonic() - started)))

    async def round(self, schedule: Schedule, every: float, failing: str | None = None) -> str | None:
        """One round if this worker wins the claim: ``ok``, the error's type, or None (another worker has it)."""
        log = {"schedule": schedule.name}
        try:
            claimed = await asyncio.to_thread(self.store.claim, schedule.name, every)
        except Exception as exc:  # noqa: BLE001 - the store is unreachable: skip this round, try the next
            self.logger.warning("schedule claim failed", extra={**log, "error_type": type(exc).__name__})
            return None
        if not claimed:
            return None
        started = time.monotonic()
        try:
            await asyncio.to_thread(schedule.run, self.profile, self.logger)
            status = "ok"
        except Exception as exc:  # noqa: BLE001 - logged by type (never the text), tried again next round
            status = type(exc).__name__
            if status != failing:
                self.logger.warning("schedule round failed", extra={**log, "error_type": status}, exc_info=True)
        seconds = time.monotonic() - started
        self.metrics.scheduled(schedule.name, status, seconds)
        try:
            await asyncio.to_thread(self.store.finish, schedule.name, status)
        except Exception as exc:  # noqa: BLE001 - the round ran; only its record is missing
            self.logger.warning("schedule record failed", extra={**log, "error_type": type(exc).__name__})
        return status


async def _sleep(stop: asyncio.Event, seconds: float) -> None:
    try:
        await asyncio.wait_for(stop.wait(), timeout=seconds)
    except asyncio.TimeoutError:
        pass
