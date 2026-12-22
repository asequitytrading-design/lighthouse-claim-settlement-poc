"""A worker for API tests (not a test module itself): ``with Worker(services) as worker:`` runs the in-memory engine
in a background thread on the app's own job service, so a test starts jobs through the API and waits for them."""

from __future__ import annotations

import asyncio
import logging
import threading
import time

from lighthouse_poc.config import WorkerConfig
from lighthouse_poc.jobs import REGISTRY, Job, Requester
from lighthouse_worker.engines import MemoryEngine
from lighthouse_worker.metrics import WorkerMetrics
from lighthouse_worker.runner import JobRunner

LOG = logging.getLogger("test.jobs")
EVERYONE = Requester(None, None)  # access control off: every job is seen


class Worker:
    def __init__(self, services, *, kinds=REGISTRY):
        self.services, self.kinds = services, kinds
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop: asyncio.Event | None = None
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True, name="test-worker")

    def _run(self) -> None:
        jobs = self.services.job_service
        metrics = WorkerMetrics()
        runner = JobRunner(
            jobs,
            self.kinds,
            logger=LOG,
            metrics=metrics,
            profile=self.services.profile,
            cancel_check=0.05,
            hold_delay=0.1,
        )
        engine = MemoryEngine(
            jobs.queue, runner, WorkerConfig(dequeue_timeout=0.05, heartbeat_timeout=1, idle_stop=0), metrics, LOG
        )

        async def go():
            self._loop, self._stop = asyncio.get_running_loop(), asyncio.Event()
            self._ready.set()
            await engine.run(self._stop)

        asyncio.run(go())

    def __enter__(self) -> "Worker":
        self._thread.start()
        self._ready.wait(5)
        return self

    def __exit__(self, *_) -> None:
        if self._loop and self._stop:
            self._loop.call_soon_threadsafe(self._stop.set)
        self._thread.join(10)

    def job(self, job_id: str) -> Job:
        return self.services.job_service.get(EVERYONE, job_id)

    def wait(self, job_id: str, *, until=lambda job: not job.status.open, seconds: float = 20) -> Job:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            job = self.job(job_id)
            if until(job):
                return job
            time.sleep(0.03)
        raise AssertionError(f"job {job_id} still {self.job(job_id).status.value} after {seconds} s")

    def idle(self, seconds: float = 20) -> None:
        """Until no job waits or runs (follow-up jobs included)."""
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if not any(j.status.open for j in self.services.job_service.list(EVERYONE, limit=100).items):
                return
            time.sleep(0.03)
        raise AssertionError("jobs still open")


def playground(client, path: str, body: dict) -> dict:
    """Run a Playground request as the app does since Q7: start the ``playground.run`` job (``202``), let a worker run
    it with the app's own model clients (``services._model``: each test's fake), and read the run back from the
    person's history. Returns what the old synchronous route answered: the run's result."""
    from lighthouse_poc import playground_jobs

    services = client.services
    real = playground_jobs.chat_model
    playground_jobs.chat_model = lambda profile, key, logger: services._model(key)
    try:
        with Worker(services) as worker:
            started = client.post(path, json=body)
            assert started.status_code == 202, started.text
            worker.wait(started.json()["job_id"])
            return client.get(f"/api/playground/history/{started.json()['job_id']}").json()["result"]
    finally:
        playground_jobs.chat_model = real
