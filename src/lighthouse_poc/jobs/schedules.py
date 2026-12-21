"""Worker schedules (spec-async-jobs Q10): regular platform work that used to run on API threads.

A ``Schedule`` names its work and how often it runs, read from the profile (0 or less: off in this profile). The
module that owns the work registers it on import, like a job kind (``platform/ops_jobs.py``); the worker runs every
registered schedule on its own timer (``lighthouse_worker/scheduler.py``), so no API process runs daemon threads.

Rounds are claimed in a ``ScheduleStore`` before they run. On Postgres (``jobs/store.py``) one ``UPDATE`` on the
``schedule_run`` row (ops revision ops_0002) lets exactly one worker run each round, however many run, and never
while the last round still runs (unless it started ``STUCK`` intervals ago: its worker is lost); in memory
(one process, no operational store) every due round runs. The store also keeps when each schedule last ran and how it
ended (``ok`` or the error's type, never its text) for the Doctor.

Where the worker is embedded in the API (QD-8), schedules run only while it is awake: after a request or a job, until
``worker.idle_stop`` (decided 2026-12-21, so Lakebase can still scale to zero).
"""

from __future__ import annotations

import logging
import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from .errors import JobKindConflict

SLACK = 0.9  # a round is due again after 90 % of the interval: timers of several workers drift a little
STUCK = 3  # a round still running is claimed again only after this many intervals (its worker is taken as lost)


@dataclass(frozen=True)
class Schedule:
    name: str
    every: Callable[[Any], float]  # seconds between rounds for a profile; 0 or less: off
    run: Callable[[Any, logging.Logger], Any]  # (profile, logger) -> anything; raise on failure
    description: str = ""


class ScheduleRegistry:
    def __init__(self, schedules: tuple[Schedule, ...] = ()):
        self._by_name: dict[str, Schedule] = {}
        for schedule in schedules:
            self.register(schedule)

    def register(self, schedule: Schedule) -> Schedule:
        known = self._by_name.get(schedule.name)
        if known is not None and known != schedule:
            raise JobKindConflict(f"schedule {schedule.name} is registered twice with different settings")
        self._by_name[schedule.name] = schedule
        return schedule

    def all(self) -> list[Schedule]:
        return [self._by_name[n] for n in sorted(self._by_name)]

    def names(self) -> list[str]:
        return sorted(self._by_name)


SCHEDULES = ScheduleRegistry()


class ScheduleStore(ABC):
    @abstractmethod
    def claim(self, name: str, every: float) -> bool:
        """True when this caller runs the round now: none started within ``every`` seconds (with ``SLACK``), and the
        last one has finished; a round still running after ``STUCK`` intervals is taken as lost (its worker died), so
        a round slower than its interval never runs twice at once (the gateway check repairs the gateway)."""

    @abstractmethod
    def finish(self, name: str, status: str) -> None:
        """Record how the round ended: ``ok`` or the error's type."""

    @abstractmethod
    def last(self) -> list[dict[str, Any]]:
        """Every schedule's last run: name, last_started, last_finished, last_status, runs."""


class InMemoryScheduleStore(ScheduleStore):
    def __init__(self, clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)):
        self.clock = clock
        self._lock = threading.Lock()
        self._rows: dict[str, dict[str, Any]] = {}

    def claim(self, name, every):
        with self._lock:
            row = self._rows.setdefault(
                name, {"name": name, "last_started": None, "last_finished": None, "last_status": None, "runs": 0}
            )
            now = self.clock()
            started, finished = row["last_started"], row["last_finished"]
            if started is not None:
                if started > now - timedelta(seconds=every * SLACK):
                    return False
                running = finished is None or finished < started
                if running and started > now - timedelta(seconds=every * STUCK):
                    return False
            row["last_started"], row["runs"] = now, row["runs"] + 1
            return True

    def finish(self, name, status):
        with self._lock:
            row = self._rows.get(name)
            if row is not None:
                row["last_finished"], row["last_status"] = self.clock(), status[:100]

    def last(self):
        with self._lock:
            return [dict(r) for _, r in sorted(self._rows.items())]
