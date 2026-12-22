"""The worker's own counters, served as Prometheus text on ``/metrics`` (spec-async-jobs Q3; AWS scales on them)."""

from __future__ import annotations

import threading
import time
from collections import defaultdict


class WorkerMetrics:
    def __init__(self):
        self._lock = threading.Lock()
        self.finished_total: dict[tuple[str, str], int] = defaultdict(int)
        self.started_total: dict[str, int] = defaultdict(int)
        self.held_total: dict[str, int] = defaultdict(int)
        self.running: dict[str, int] = defaultdict(int)
        self.duration_sum: dict[str, float] = defaultdict(float)
        self.duration_count: dict[str, int] = defaultdict(int)
        self.schedule_total: dict[tuple[str, str], int] = defaultdict(int)
        self.schedule_seconds: dict[str, float] = defaultdict(float)
        self.last_activity = time.monotonic()
        self.polling = False

    def touch(self) -> None:
        self.last_activity = time.monotonic()

    def started(self, kind: str) -> None:
        with self._lock:
            self.started_total[kind] += 1
            self.running[kind] += 1
        self.touch()

    def held(self, kind: str) -> None:
        with self._lock:
            self.held_total[kind] += 1

    def finished(self, kind: str, status: str, seconds: float | None = None) -> None:
        with self._lock:
            self.finished_total[(kind, status)] += 1
            if seconds is not None:
                self.duration_sum[kind] += seconds
                self.duration_count[kind] += 1
        self.touch()

    def ended(self, kind: str) -> None:
        """A handler returned (whatever the outcome): one fewer running."""
        with self._lock:
            self.running[kind] = max(0, self.running[kind] - 1)
        self.touch()

    def scheduled(self, name: str, status: str, seconds: float) -> None:
        """A schedule round ended (Q10). Not activity: the embedded worker's idle stop ignores schedules."""
        with self._lock:
            self.schedule_total[(name, status)] += 1
            self.schedule_seconds[name] += seconds

    @property
    def busy(self) -> int:
        with self._lock:
            return sum(self.running.values())

    def idle_for(self) -> float:
        return time.monotonic() - self.last_activity

    def prometheus(self, queued: dict[str, int] | None = None) -> str:
        """``queued``: jobs waiting in the shared queue by kind (all workers', read from the store; Q14), the number to
        scale workers on."""
        lines = [
            "# HELP lighthouse_worker_jobs_started_total Jobs started by this worker.",
            "# TYPE lighthouse_worker_jobs_started_total counter",
        ]
        with self._lock:
            lines += [
                f'lighthouse_worker_jobs_started_total{{kind="{k}"}} {v}' for k, v in sorted(self.started_total.items())
            ]
            lines += [
                "# HELP lighthouse_worker_jobs_finished_total Jobs that ended here, by status.",
                "# TYPE lighthouse_worker_jobs_finished_total counter",
            ]
            lines += [
                f'lighthouse_worker_jobs_finished_total{{kind="{k}",status="{s}"}} {v}'
                for (k, s), v in sorted(self.finished_total.items())
            ]
            lines += [
                "# HELP lighthouse_worker_jobs_held_total Jobs held back by fair use (offered again shortly).",
                "# TYPE lighthouse_worker_jobs_held_total counter",
            ]
            lines += [
                f'lighthouse_worker_jobs_held_total{{kind="{k}"}} {v}' for k, v in sorted(self.held_total.items())
            ]
            lines += [
                "# HELP lighthouse_worker_jobs_running Jobs running in this worker now.",
                "# TYPE lighthouse_worker_jobs_running gauge",
            ]
            lines += [f'lighthouse_worker_jobs_running{{kind="{k}"}} {v}' for k, v in sorted(self.running.items())]
            lines += [
                "# HELP lighthouse_worker_job_seconds Time from start to end of a job.",
                "# TYPE lighthouse_worker_job_seconds summary",
            ]
            for kind in sorted(self.duration_count):
                lines.append(f'lighthouse_worker_job_seconds_sum{{kind="{kind}"}} {self.duration_sum[kind]:.3f}')
                lines.append(f'lighthouse_worker_job_seconds_count{{kind="{kind}"}} {self.duration_count[kind]}')
            lines += [
                "# HELP lighthouse_worker_schedule_runs_total Schedule rounds this worker ran, by how they ended.",
                "# TYPE lighthouse_worker_schedule_runs_total counter",
            ]
            lines += [
                f'lighthouse_worker_schedule_runs_total{{schedule="{n}",status="{s}"}} {v}'
                for (n, s), v in sorted(self.schedule_total.items())
            ]
        lines += [
            "# HELP lighthouse_worker_polling Whether the worker's run loop is polling the queue (0: idle stop).",
            "# TYPE lighthouse_worker_polling gauge",
            f"lighthouse_worker_polling {1 if self.polling else 0}",
        ]
        if queued is not None:
            lines += [
                "# HELP lighthouse_worker_jobs_queued Jobs waiting in the queue, for every worker (scale on this).",
                "# TYPE lighthouse_worker_jobs_queued gauge",
            ]
            lines += [f'lighthouse_worker_jobs_queued{{kind="{k}"}} {v}' for k, v in sorted(queued.items())]
        return "\n".join(lines) + "\n"
