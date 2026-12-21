"""The worker (spec-async-jobs Q3) on the in-memory engine; PgQueuer and killed workers: test_postgres_worker.py.

A handler runs from enqueue to succeeded; an error becomes failed with its notice (or a retry); cancel stops a
cancellable handler; access is checked again before the work; fair use holds a job back; the embedded worker stops
polling after its idle period and wakes on the next enqueue; /health and /metrics answer.
"""

import asyncio
import json
import logging
import threading
import time
import urllib.request

import pytest
from pydantic import BaseModel

from lighthouse_poc.config import WorkerConfig, _worker_config
from lighthouse_poc.exceptions import ConfigurationError
from lighthouse_poc.jobs import (
    FairUse,
    InMemoryJobQueue,
    InMemoryJobStore,
    JobKind,
    JobKindRegistry,
    JobResult,
    JobService,
    JobStatus,
    Requester,
)
from lighthouse_worker.embedded import EmbeddedWorker
from lighthouse_worker.engines import IDLE, STOPPED, MemoryEngine
from lighthouse_worker.health import serve_health
from lighthouse_worker.metrics import WorkerMetrics
from lighthouse_worker.runner import JobRunner, Outcome

LOG = logging.getLogger("test.worker")
ALICE = Requester("alice", "org-a")


class Work(BaseModel):
    n: int = 1
    fail: int = 0  # fail this many attempts, then succeed
    wait: float = 0.0
    notice: str | None = None


calls: dict[str, int] = {}
release = threading.Event()


def count(ctx, req: Work):
    calls[ctx.job.job_id] = calls.get(ctx.job.job_id, 0) + 1
    if calls[ctx.job.job_id] <= req.fail:
        error = RuntimeError("attempt failed")
        error.notice_code = req.notice
        raise error
    ctx.progress(0.5, f"{req.n} of {req.n * 2} records")
    return JobResult({"n": req.n}, ref=f"run-{req.n}")


def slow(ctx, req: Work):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and not release.is_set():
        ctx.raise_if_cancelled()
        time.sleep(0.02)
    return {"done": True}


async def async_handler(ctx, req: Work):
    await asyncio.sleep(0)
    return {"async": req.n}


def kinds() -> JobKindRegistry:
    return JobKindRegistry(
        (
            JobKind("test.count", Work, permission="eval.run", handler=count, retries=1, result_kind="reference"),
            JobKind("test.once", Work, permission="eval.run", handler=count, retries=0),
            JobKind("test.slow", Work, permission="eval.run", handler=slow),
            JobKind("test.async", Work, permission="eval.run", handler=async_handler),
            JobKind("test.nohandler", Work, permission="eval.run"),
        )
    )


CONFIG = WorkerConfig(dequeue_timeout=0.05, heartbeat_timeout=1, idle_stop=0, cancel_check=0.02)


def setup(config=CONFIG, **service_kw):
    queue = InMemoryJobQueue()
    registry = kinds()
    service = JobService(InMemoryJobStore(), queue, registry, logger=LOG, **service_kw)
    metrics = WorkerMetrics()
    runner = JobRunner(service, registry, logger=LOG, metrics=metrics, hold_delay=0.05, cancel_check=0.02)
    return service, MemoryEngine(queue, runner, config, metrics, LOG), metrics


def drain(engine, until, timeout=5.0):
    """Run the engine until ``until()`` holds (or the timeout), then stop it."""

    async def go():
        stop = asyncio.Event()
        task = asyncio.create_task(engine.run(stop))
        deadline = time.monotonic() + timeout
        while not until() and time.monotonic() < deadline:
            await asyncio.sleep(0.02)
        stop.set()
        return await task

    return asyncio.run(go())


def status(service, job_id):
    return service.peek(job_id)


def test_a_handler_runs_from_enqueue_to_succeeded():
    service, engine, metrics = setup()
    job = service.enqueue(ALICE, "test.count", {"n": 3}).job
    assert drain(engine, lambda: not status(service, job.job_id).status.open) == STOPPED
    done = status(service, job.job_id)
    assert (done.status, done.result, done.result_ref, done.progress) == (JobStatus.SUCCEEDED, {"n": 3}, "run-3", 1.0)
    events = [e.kind for e in service.events(ALICE, job.job_id)]
    assert events == ["queued", "started", "progress", "succeeded"]
    assert metrics.finished_total[("test.count", "succeeded")] == 1 and metrics.busy == 0


def test_async_handlers_run_too():
    service, engine, _ = setup()
    job = service.enqueue(ALICE, "test.async", {"n": 2}).job
    drain(engine, lambda: not status(service, job.job_id).status.open)
    assert status(service, job.job_id).result == {"async": 2}


def test_an_error_is_retried_while_the_kind_allows_then_succeeds():
    service, engine, metrics = setup()
    job = service.enqueue(ALICE, "test.count", {"n": 1, "fail": 1}).job
    drain(engine, lambda: not status(service, job.job_id).status.open)
    done = status(service, job.job_id)
    assert (done.status, done.attempts) == (JobStatus.SUCCEEDED, 2)
    assert "retry" in [e.kind for e in service.events(ALICE, job.job_id)]
    assert metrics.finished_total[("test.count", "retried")] == 1


def test_an_error_without_retries_fails_with_its_notice_and_never_its_text():
    service, engine, _ = setup()
    plain = service.enqueue(ALICE, "test.once", {"n": 1, "fail": 1}).job
    coded = service.enqueue(ALICE, "test.once", {"n": 2, "fail": 1, "notice": "model_unavailable"}).job
    drain(engine, lambda: all(not status(service, j.job_id).status.open for j in (plain, coded)))
    assert (status(service, plain.job_id).status, status(service, plain.job_id).notice_code) == (
        JobStatus.FAILED,
        "job_failed",
    )
    assert status(service, coded.job_id).notice_code == "model_unavailable"
    assert status(service, plain.job_id).message is None


def test_a_kind_without_a_handler_or_a_broken_payload_fails_cleanly():
    service, engine, _ = setup()
    orphan = service.enqueue(ALICE, "test.nohandler", {}).job
    drain(engine, lambda: not status(service, orphan.job_id).status.open)
    assert status(service, orphan.job_id).notice_code == "job_failed"
    runner = engine.runner
    broken = service.enqueue(ALICE, "test.once", {"n": 9}).job
    verdict = asyncio.run(runner.run(broken.job_id, json.dumps({"payload": {"n": "many"}}).encode()))
    assert verdict.outcome is Outcome.DONE and status(service, broken.job_id).notice_code == "job_payload_invalid"


def test_cancel_stops_a_cancellable_running_handler():
    release.clear()
    service, engine, _ = setup()
    job = service.enqueue(ALICE, "test.slow", {}).job

    def cancel_once_running():
        current = status(service, job.job_id)
        if current.status is JobStatus.RUNNING and not current.cancel_requested:
            service.cancel(ALICE, job.job_id)
        return not current.status.open

    started = time.monotonic()
    drain(engine, cancel_once_running)
    done = status(service, job.job_id)
    assert (done.status, done.notice_code) == (JobStatus.CANCELLED, "job_cancelled")
    assert time.monotonic() - started < 5  # stopped at a safe point, not after the handler's 10 s


def test_a_cancelled_queued_job_is_dropped_by_the_worker():
    service, engine, metrics = setup()
    job = service.enqueue(ALICE, "test.count", {}).job
    service.cancel(ALICE, job.job_id)
    drain(engine, lambda: not engine.queue.entries, timeout=1)
    assert status(service, job.job_id).status is JobStatus.CANCELLED and job.job_id not in calls
    assert metrics.started_total == {}


def test_access_is_checked_again_before_the_work_starts():
    class Revoked:
        def require(self, *a, **k):
            return None

        def allows(self, requester, permission, **k):
            return permission != "eval.run" or not revoked.is_set()

    revoked = threading.Event()
    service, engine, _ = setup(access=Revoked())
    job = service.enqueue(ALICE, "test.count", {}).job
    revoked.set()  # suspended after asking, before the worker picked it
    drain(engine, lambda: not status(service, job.job_id).status.open)
    assert (status(service, job.job_id).status, status(service, job.job_id).notice_code) == (
        JobStatus.FAILED,
        "job_access_changed",
    )
    assert job.job_id not in calls


def test_fair_use_holds_a_job_back_until_a_slot_frees():
    release.clear()
    service, engine, metrics = setup(fair_use=FairUse(per_person=1))
    first = service.enqueue(ALICE, "test.slow", {"n": 1}).job
    second = service.enqueue(ALICE, "test.slow", {"n": 2}).job

    def watch():
        if status(service, first.job_id).status is JobStatus.RUNNING and metrics.held_total.get("test.slow"):
            assert status(service, second.job_id).status is JobStatus.QUEUED
            release.set()
        return all(not status(service, j.job_id).status.open for j in (first, second))

    drain(engine, watch)
    assert status(service, second.job_id).status is JobStatus.SUCCEEDED and metrics.held_total["test.slow"] >= 1


def test_the_embedded_worker_stops_after_its_idle_period_and_wakes_on_the_next_enqueue():
    service, engine, metrics = setup(WorkerConfig(dequeue_timeout=0.05, heartbeat_timeout=1, idle_stop=0.3))
    worker = EmbeddedWorker(engine, LOG).attach(service.on_enqueued)
    assert not worker.running
    first = service.enqueue(ALICE, "test.count", {"n": 1}).job
    _until(lambda: status(service, first.job_id).status is JobStatus.SUCCEEDED)
    _until(lambda: not worker.running)  # idle: the run loop ended, nothing polls
    assert not metrics.polling and worker.runs == 1
    second = service.enqueue(ALICE, "test.count", {"n": 2}).job  # the enqueue wakes it
    _until(lambda: status(service, second.job_id).status is JobStatus.SUCCEEDED)
    assert worker.runs == 2
    worker.stop()


def test_stop_ends_the_embedded_worker():
    service, engine, _ = setup(WorkerConfig(dequeue_timeout=0.05, heartbeat_timeout=1, idle_stop=0))
    worker = EmbeddedWorker(engine, LOG)
    worker.wake()
    _until(lambda: engine._loop is not None)
    worker.stop()
    assert not worker.running


def test_an_idle_engine_returns_idle():
    _, engine, _ = setup(WorkerConfig(dequeue_timeout=0.05, heartbeat_timeout=1, idle_stop=0.1))
    assert asyncio.run(engine.run(asyncio.Event())) == IDLE


def test_health_and_metrics_answer():
    metrics = WorkerMetrics()
    metrics.started("test.count")
    metrics.ended("test.count")
    metrics.finished("test.count", "succeeded", 0.25)

    async def go():
        server = await serve_health(0, metrics, lambda: {"mode": "service"}, host="127.0.0.1")
        port = server.sockets[0].getsockname()[1]
        health = await asyncio.to_thread(_get, f"http://127.0.0.1:{port}/health")
        text = await asyncio.to_thread(_get, f"http://127.0.0.1:{port}/metrics")
        server.close()
        await server.wait_closed()
        return json.loads(health), text

    health, text = asyncio.run(go())
    assert health["status"] == "ok" and health["mode"] == "service" and health["running"] == 0
    assert 'lighthouse_worker_jobs_finished_total{kind="test.count",status="succeeded"} 1' in text
    assert 'lighthouse_worker_job_seconds_count{kind="test.count"} 1' in text


def test_the_worker_profile_section_checks_its_values():
    assert _worker_config(None, "p") == WorkerConfig()
    assert _worker_config({"mode": "service", "idle_stop": 0}, "p").idle_stop == 0
    for bad in (
        {"mode": "cluster"},
        {"dequeue_timeout": 0},
        {"batch_size": 8, "max_concurrent": 4},
        {"heartbeat_timeout": 3, "dequeue_timeout": 5},
        {"surprise": 1},
        ["x"],
    ):
        with pytest.raises(ConfigurationError):
            _worker_config(bad, "p")


def _get(url: str) -> str:
    with urllib.request.urlopen(url, timeout=5) as response:  # noqa: S310 - a local test server
        return response.read().decode()


def _until(condition, timeout=5.0):
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("condition not met in time")
        time.sleep(0.02)
