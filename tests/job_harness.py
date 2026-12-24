"""A worker for API tests (not a test module itself): ``with Worker(services) as worker:`` runs the in-memory engine
in a background thread on the app's own job service, so a test starts jobs through the API and waits for them."""

from __future__ import annotations

import asyncio
import contextlib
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
        """The job as stored, whoever started it (with access control on, nobody is signed in here)."""
        with self.services.job_service.store.transaction() as tx:
            return tx.get(job_id)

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


def studio(person, services, path: str, body: dict):
    """Run a Studio or scorer request as the app does since Q8: start the job (``202``), let a worker run it with the
    app's own model clients and scorer review (each test's fakes), and read it back from the person's own reader
    (``.../studio/jobs/{id}`` or ``.../scorers/jobs/{id}``). Returns that reader's response: ``.json()["result"]`` is
    what the old synchronous route answered; a refusal before the job started is returned as it came."""
    from lighthouse_poc import studio_jobs

    saved = (studio_jobs.chat_model, studio_jobs.scorer_review, studio_jobs.checker)
    studio_jobs.chat_model = lambda profile, key, logger: services._model(key)
    studio_jobs.scorer_review = lambda profile, logger: services.scorer_review
    studio_jobs.checker = lambda profile, logger: services.scorer_review._checker
    try:
        with Worker(services) as worker:
            started = person.post(path, body)
            if started.status_code != 202:
                return started
            job_id = started.json()["job_id"]
            worker.wait(job_id)
            area = "studio" if "/studio/" in path else "scorers"
            use_case = path.split("/api/usecases/", 1)[1].split("/", 1)[0]
            return person.get(f"/api/usecases/{use_case}/{area}/jobs/{job_id}")
    finally:
        studio_jobs.chat_model, studio_jobs.scorer_review, studio_jobs.checker = saved


class _Answer:
    """What the old synchronous route answered, rebuilt from a finished job: its result (``200``), or the job's
    catalogued notice when it failed (``409``, as the route refused)."""

    def __init__(self, read):
        found = read.json()
        self.text = read.text
        if found.get("status") == "succeeded":
            self.status_code, self._body = 200, found["result"]
        else:
            self.status_code, self._body = 409, {"detail": found.get("notice")}

    def json(self):
        return self._body


class Following:
    """A ``Person`` whose posts to the Studio and scorer job routes (Q8) wait for the job and answer like the route
    did before; every other call goes to the person as it is."""

    JOBS = ("/studio/scorers", "/studio/records", "/scorers/trial", "/check")

    def __init__(self, person, app):
        self.person, self.services = person, app.state.services

    def post(self, path, body):
        if not path.endswith(self.JOBS):
            return self.person.post(path, body)
        read = studio(self.person, self.services, path, body)
        return _Answer(read) if read.status_code == 200 and "job_id" in read.json() else read

    def __getattr__(self, name):
        return getattr(self.person, name)


@contextlib.contextmanager
def dataset_worker(services, runtime=None):
    """A worker for Q9's dataset and import jobs that writes with the app's own (test) stores: the dataset store the
    test prepared and the app's access runtime, instead of building them from the profile as a worker does."""
    from lighthouse_poc import dataset_jobs

    saved = (dataset_jobs.dataset_store, dataset_jobs.access_admin)
    dataset_jobs.dataset_store = lambda profile, logger, experiment_id, org_id: services.catalog.datasets_service
    dataset_jobs.access_admin = lambda profile, logger: runtime or services.access_runtime
    try:
        with Worker(services) as worker:
            yield worker
    finally:
        dataset_jobs.dataset_store, dataset_jobs.access_admin = saved


def finished(get, worker, response, reader: str = "/api/datasets/jobs/{id}"):
    """The answer of a request that may have become a job (Q9): a ``202`` is waited for and read back like the old
    synchronous answer (``_Answer``); anything else is returned as it came."""
    if response.status_code != 202:
        return response
    job_id = response.json()["job_id"]
    worker.wait(job_id)
    return _Answer(get(reader.format(id=job_id)))


_CHAT_WORKERS: list[Worker] = []


def chat_worker(services) -> Worker:
    """A test worker for an app whose chat turns run as jobs (Q11), stopped after the test (``conftest``)."""
    worker = Worker(services).__enter__()
    _CHAT_WORKERS.append(worker)
    return worker


def stop_chat_workers() -> None:
    while _CHAT_WORKERS:
        _CHAT_WORKERS.pop().__exit__(None, None, None)
