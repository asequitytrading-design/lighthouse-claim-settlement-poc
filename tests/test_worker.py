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


def wrong_type(ctx, req: Work):
    return "a string"


def overrun(ctx, req: Work):
    """Runs past its kind's timeout, stopping only when asked; counts attempts that run at the same time."""
    overrun.running += 1
    overrun.most = max(overrun.most, overrun.running)
    try:
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and not ctx.cancelled:
            time.sleep(0.01)
        overrun.stopped_by_ask = ctx.cancelled
    finally:
        overrun.running -= 1
    return {"late": True}


def limited(ctx, req: Work):
    """Counts how many run at once (the kind allows one); waits ``req.wait`` seconds."""
    limited.running += 1
    limited.most = max(limited.most, limited.running)
    try:
        time.sleep(req.wait)
    finally:
        limited.running -= 1
    return {"n": req.n}


def hand_on(ctx, req: Work):
    """Works until the worker stops, then stops its work and hands the job on (an evaluation's child, Q6)."""
    from lighthouse_poc.jobs import WorkerStopping

    hand_on.started.set()
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if ctx.stopping:
            raise WorkerStopping("stopping")
        time.sleep(0.01)
    return {"finished": True}


async def async_progress(ctx, req: Work):
    await ctx.aprogress(0.5, "half")
    return {"async": req.n}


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
            JobKind("test.wrongtype", Work, permission="eval.run", handler=wrong_type, retries=0),
            JobKind("test.overrun", Work, permission="eval.run", handler=overrun, retries=2, timeout_seconds=1),
            JobKind("test.aprogress", Work, permission="eval.run", handler=async_progress),
            JobKind("test.limited", Work, permission="eval.run", handler=limited, concurrency_limit=1),
            JobKind("test.handon", Work, permission="eval.run", handler=hand_on),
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
    assert WorkerConfig().health_host == "127.0.0.1"  # /health and /metrics have no sign-in
    assert _worker_config({"health_host": "0.0.0.0"}, "p").health_host == "0.0.0.0"
    assert WorkerConfig().schedules and _worker_config({"schedules": False}, "p").schedules is False
    for bad in (
        {"mode": "cluster"},
        {"dequeue_timeout": 0},
        {"batch_size": 8, "max_concurrent": 4},
        {"heartbeat_timeout": 3, "dequeue_timeout": 5},
        {"idle_stop": 10},  # shorter than the longest retry delay (review of #177)
        {"health_host": " "},
        {"schedules": "no"},  # true or false only: a typo never switches the schedules off silently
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


# ------------------------------------------------------------------ review of #177
def test_a_handler_returning_the_wrong_type_fails_its_job_instead_of_leaving_it_running():
    service, engine, metrics = setup()
    job = service.enqueue(ALICE, "test.wrongtype", {}).job
    drain(engine, lambda: not status(service, job.job_id).status.open)
    done = status(service, job.job_id)
    assert (done.status, done.notice_code) == (JobStatus.FAILED, "job_failed") and metrics.busy == 0


class Flaky(JobService):
    """``succeed`` fails as a dropped connection would; ``fail`` too while ``down``."""

    down = False

    def succeed(self, job_id, **kw):
        raise ConnectionError("connection dropped")

    def fail(self, job_id, *args, **kw):
        if self.down:
            raise ConnectionError("still down")
        return super().fail(job_id, *args, **kw)


def _flaky():
    registry = kinds()
    service = Flaky(InMemoryJobStore(), InMemoryJobQueue(), registry, logger=LOG)
    return service, JobRunner(service, registry, logger=LOG, metrics=WorkerMetrics(), cancel_check=0.02)


def test_a_service_error_after_the_claim_fails_the_job_or_retries_when_the_store_is_down():
    service, runner = _flaky()
    job = service.enqueue(ALICE, "test.once", {}).job
    verdict = asyncio.run(runner.run(job.job_id, None))
    assert verdict.outcome is Outcome.DONE and status(service, job.job_id).status is JobStatus.FAILED
    service.down = True
    other = service.enqueue(ALICE, "test.once", {"n": 2}).job
    verdict = asyncio.run(runner.run(other.job_id, None))
    assert verdict.outcome is Outcome.RETRY and verdict.delay > 0  # tried again later; claim restarts the job


def test_a_timed_out_handler_is_asked_to_stop_fails_with_its_notice_and_is_not_retried_beside_itself():
    overrun.running, overrun.most, overrun.stopped_by_ask = 0, 0, False
    service, engine, _ = setup()
    job = service.enqueue(ALICE, "test.overrun", {}).job
    drain(engine, lambda: not status(service, job.job_id).status.open and overrun.running == 0)
    done = status(service, job.job_id)
    assert (done.status, done.notice_code, done.attempts) == (JobStatus.FAILED, "job_timed_out", 1)
    assert overrun.stopped_by_ask and overrun.most == 1


def test_a_job_whose_worker_is_lost_twice_is_not_run_a_third_time():
    service, _, _ = setup()
    job = service.enqueue(ALICE, "test.once", {}).job  # retries 0: one start and one restart
    assert service.claim(job.job_id)[1].start  # attempt 1, then the worker is lost
    restarted, admission = service.claim(job.job_id)
    assert admission.start and restarted.attempts == 2  # picked again after the heartbeat: runs once more
    failed, admission = service.claim(job.job_id)  # lost again
    assert not admission.start and (failed.status, failed.notice_code) == (JobStatus.FAILED, "job_interrupted")
    assert service.start(job.job_id).status is JobStatus.FAILED


def test_the_in_memory_engine_is_not_idle_while_a_retry_waits_for_its_delay():
    calls.clear()
    service, engine, _ = setup(WorkerConfig(dequeue_timeout=0.05, heartbeat_timeout=1, idle_stop=0.1))
    job = service.enqueue(ALICE, "test.count", {"fail": 1}).job  # the retry waits 1 s, longer than the idle stop

    async def go():
        return await asyncio.wait_for(engine.run(asyncio.Event()), timeout=5)

    assert asyncio.run(go()) == IDLE  # ends only once nothing is due
    assert status(service, job.job_id).status is JobStatus.SUCCEEDED


def test_async_handlers_report_progress_without_blocking_the_loop():
    service, engine, _ = setup()
    job = service.enqueue(ALICE, "test.aprogress", {"n": 4}).job
    drain(engine, lambda: not status(service, job.job_id).status.open)
    assert [e.kind for e in service.events(ALICE, job.job_id)] == ["queued", "started", "progress", "succeeded"]


def test_a_result_arriving_after_the_job_was_closed_is_counted_as_what_the_row_says():
    service, engine, metrics = setup()
    release.clear()
    job = service.enqueue(ALICE, "test.slow", {}).job

    async def go():
        stop = asyncio.Event()
        task = asyncio.create_task(engine.run(stop))
        while status(service, job.job_id).status is not JobStatus.RUNNING:
            await asyncio.sleep(0.01)
        engine.runner.cancel_check = 60  # the handler does not look: it finishes with a result
        await asyncio.to_thread(service.fail, job.job_id, cancelled=True)  # the row closed meanwhile
        release.set()
        while status(service, job.job_id).status.open:
            await asyncio.sleep(0.01)
        stop.set()
        await task

    asyncio.run(go())
    release.clear()
    assert status(service, job.job_id).status is JobStatus.CANCELLED  # the late result never overwrites it
    assert metrics.finished_total[("test.slow", "cancelled")] == 1
    assert ("test.slow", "succeeded") not in metrics.finished_total


def test_the_in_memory_engine_keeps_each_kinds_concurrency_limit():
    """Q6 review: PgQueuer's entrypoints keep ``concurrency_limit``; the in-memory engine (``ops_store: none``) too.
    A job of a full kind waits in its place; other kinds go on meanwhile."""
    limited.running = limited.most = 0
    service, engine, _ = setup()
    jobs = [service.enqueue(ALICE, "test.limited", {"n": n, "wait": 0.1}).job for n in range(3)]
    other = service.enqueue(ALICE, "test.count", {"n": 9}).job
    drain(engine, lambda: all(not status(service, j.job_id).status.open for j in (*jobs, other)))
    assert limited.most == 1 and all(status(service, j.job_id).status is JobStatus.SUCCEEDED for j in jobs)
    assert status(service, other.job_id).status is JobStatus.SUCCEEDED


def test_a_stopping_worker_hands_a_running_job_on_instead_of_ending_it():
    """Q6 review: a handler that stops its child for the shutdown raises ``WorkerStopping``. Q14: the job goes back
    to queued without counting the stop as an attempt, and its queue entry is kept for the next worker."""
    hand_on.started = threading.Event()
    service, engine, _ = setup()
    queue = engine.queue
    job = service.enqueue(ALICE, "test.handon", {}).job
    drain(engine, hand_on.started.is_set)
    handed = status(service, job.job_id)
    assert handed.status is JobStatus.QUEUED and handed.attempts == 0  # not failed, not cancelled, not "lost"
    assert [e.job_id for e in queue.entries] == [job.job_id]


# ------------------------------------------------------------------ Q14
def _probe_service():
    from lighthouse_poc.platform.ops_jobs import PROBE

    queue = InMemoryJobQueue()
    registry = JobKindRegistry((PROBE,))
    service = JobService(InMemoryJobStore(), queue, registry, logger=LOG)
    metrics = WorkerMetrics()
    runner = JobRunner(service, registry, logger=LOG, metrics=metrics, hold_delay=0.05, cancel_check=0.02)
    return service, MemoryEngine(queue, runner, CONFIG, metrics, LOG), metrics


def test_the_worker_check_waits_its_time_and_names_its_worker():
    service, engine, metrics = _probe_service()
    job = service.enqueue(ALICE, "platform.probe", {"ms": 50}).job
    drain(engine, lambda: not status(service, job.job_id).status.open)
    done = status(service, job.job_id)
    assert done.status is JobStatus.SUCCEEDED and done.result["waited_ms"] == 50
    assert set(done.result) == {"waited_ms", "worker"}  # the wait and the worker's name, nothing else
    from lighthouse_poc.jobs import JobPayloadInvalid

    with pytest.raises(JobPayloadInvalid):
        service.enqueue(ALICE, "platform.probe", {"ms": 10_001})  # at most 10 s: it measures workers, not patience


def test_a_cancelled_worker_check_ends_cancelled():
    service, engine, _ = _probe_service()
    job = service.enqueue(ALICE, "platform.probe", {"ms": 5000}).job

    def cancel_once_running():
        if status(service, job.job_id).status is JobStatus.RUNNING:
            service.cancel(ALICE, job.job_id)
        return not status(service, job.job_id).status.open

    drain(engine, cancel_once_running)
    assert status(service, job.job_id).status is JobStatus.CANCELLED


def test_a_stopping_worker_hands_the_check_back_and_starts_nothing_new():
    """Q14: the check watches ``ctx.stopping`` like a long job; a stop hands it back (queued, attempt not counted), and
    a job offered while the worker stops is not started."""
    service, engine, metrics = _probe_service()
    running = service.enqueue(ALICE, "platform.probe", {"ms": 5000}).job
    drain(engine, lambda: status(service, running.job_id).status is JobStatus.RUNNING)
    back = status(service, running.job_id)
    assert (back.status, back.attempts) == (JobStatus.QUEUED, 0)
    assert metrics.finished_total[("platform.probe", "handed_back")] == 1
    assert [e.job_id for e in engine.queue.entries] == [running.job_id]  # still in the queue for the next worker

    async def offered_while_stopping():
        return await engine.runner.run(running.job_id, None, stopping=lambda: True)

    verdict = asyncio.run(offered_while_stopping())
    assert verdict.outcome is Outcome.HOLD and verdict.reason == "worker_stopping"
    assert status(service, running.job_id).status is JobStatus.QUEUED  # never claimed


def test_a_job_cancelled_just_before_its_worker_stops_ends_cancelled_and_is_never_started_again():
    """Q14 review: the cancel came before the next cancel check, then the worker stopped. The job is not handed on (the
    next worker would start it from the beginning): it ends cancelled, and its queue entry is forgotten."""
    from lighthouse_poc.platform.ops_jobs import PROBE

    queue = InMemoryJobQueue()
    registry = JobKindRegistry((PROBE,))
    service = JobService(InMemoryJobStore(), queue, registry, logger=LOG)
    metrics = WorkerMetrics()
    runner = JobRunner(service, registry, logger=LOG, metrics=metrics, hold_delay=0.05, cancel_check=60)
    engine = MemoryEngine(queue, runner, CONFIG, metrics, LOG)
    job = service.enqueue(ALICE, "platform.probe", {"ms": 5000}).job

    def cancel_then_stop():
        if status(service, job.job_id).status is not JobStatus.RUNNING:
            return False
        service.cancel(ALICE, job.job_id)  # cancel_requested; the runner's next check is a minute away
        return True

    drain(engine, cancel_then_stop)
    ended = status(service, job.job_id)
    assert ended.status is JobStatus.CANCELLED and ended.notice_code == "job_cancelled"
    events = [e.kind for e in service.events(ALICE, job.job_id)]
    assert "handed_back" not in events and events.count("started") == 1 and events[-1] == "cancelled"
    assert metrics.finished_total.get(("platform.probe", "handed_back"), 0) == 0
    assert not [e for e in queue.entries if e.job_id == job.job_id]  # nothing left for the next worker
    drain(MemoryEngine(queue, runner, CONFIG, metrics, LOG), lambda: False, timeout=0.3)  # the next worker
    assert [e.kind for e in service.events(ALICE, job.job_id)].count("started") == 1


def test_hand_back_ends_a_job_whose_cancel_was_asked():
    service, _, _ = setup()
    job = service.enqueue(ALICE, "test.count", {"n": 1}).job
    service.claim(job.job_id)
    service.cancel(ALICE, job.job_id)
    back = service.hand_back(job.job_id)
    assert back.status is JobStatus.CANCELLED and back.finished_at is not None
    assert service.claim(job.job_id)[1].start is False  # a later pick never starts it


def test_the_queued_gauge_answers_while_every_job_thread_is_busy():
    """Q14 review: the count ran on the default thread pool, which the job handlers fill on a small machine."""
    from concurrent.futures import ThreadPoolExecutor

    metrics = WorkerMetrics()
    release = threading.Event()

    async def go():
        loop = asyncio.get_running_loop()
        pool = ThreadPoolExecutor(max_workers=1)  # the default pool, every thread inside a job
        loop.set_default_executor(pool)
        busy = loop.run_in_executor(None, release.wait, 10)
        server = await serve_health(0, metrics, lambda: {}, host="127.0.0.1", queued=lambda: {"platform.probe": 2})
        port = server.sockets[0].getsockname()[1]
        started = time.monotonic()
        text = await asyncio.wait_for(
            loop.run_in_executor(ThreadPoolExecutor(max_workers=1), _get, f"http://127.0.0.1:{port}/metrics"), 10
        )
        took = time.monotonic() - started
        release.set()
        await busy
        server.close()
        await server.wait_closed()
        return text, took

    text, took = asyncio.run(go())
    assert 'lighthouse_worker_jobs_queued{kind="platform.probe"} 2' in text and took < 2


def test_a_worker_without_schedules_runs_jobs_only():
    from lighthouse_worker.main import build_worker

    service, _, _ = setup()
    from lighthouse_poc.config import load_profile
    from dataclasses import replace

    profile = load_profile("local")
    on = build_worker(
        replace(profile, worker=replace(profile.worker, schedules=True)), service=service, kinds=service.kinds
    )
    off = build_worker(
        replace(profile, worker=replace(profile.worker, schedules=False)), service=service, kinds=service.kinds
    )
    assert on.engine.scheduler is not None and off.engine.scheduler is None


def test_metrics_carry_the_queued_gauge_and_answer_without_it_when_the_store_is_away():
    metrics = WorkerMetrics()

    def away():
        raise OSError("store unreachable")

    async def go(queued):
        server = await serve_health(0, metrics, lambda: {"mode": "service"}, host="127.0.0.1", queued=queued)
        port = server.sockets[0].getsockname()[1]
        text = await asyncio.to_thread(_get, f"http://127.0.0.1:{port}/metrics")
        server.close()
        await server.wait_closed()
        return text

    text = asyncio.run(go(lambda: {"platform.probe": 3, "eval.run": 1}))
    assert "# TYPE lighthouse_worker_jobs_queued gauge" in text
    assert 'lighthouse_worker_jobs_queued{kind="platform.probe"} 3' in text
    assert 'lighthouse_worker_jobs_queued{kind="eval.run"} 1' in text
    text = asyncio.run(go(away))
    assert "lighthouse_worker_polling" in text and "lighthouse_worker_jobs_queued" not in text


def test_the_queued_gauge_counts_waiting_jobs_by_kind():
    from lighthouse_worker.main import queued_by_kind

    service, _, _ = setup()
    for n in range(3):
        service.enqueue(Requester(f"p{n}", "org-a"), "test.count", {"n": n})
    service.enqueue(ALICE, "test.slow", {"n": 9})
    counts = queued_by_kind(service)
    assert counts["test.count"] == 3 and counts["test.slow"] == 1
    assert set(counts) == set(service.kinds.names())  # every kind, 0 included: an empty queue is 0, never "no data"
    assert all(n == 0 for k, n in counts.items() if k not in {"test.count", "test.slow"})


def test_a_jobs_lines_carry_the_trace_of_the_request_that_started_it():
    from lighthouse_poc import telemetry

    seen: list = []
    service, engine, _ = setup()
    engine_logger = LOG.handlers[:]

    class Ids(logging.Handler):
        def emit(self, record):
            if record.getMessage() == "job_finished":
                seen.append(telemetry.current_ids())

    LOG.addHandler(Ids(level=logging.INFO))
    level = LOG.level
    LOG.setLevel(logging.INFO)
    try:
        with telemetry.span("request", "request", new_trace=True):
            request_trace = telemetry.current_ids()[0]
            job = service.enqueue(ALICE, "test.async", {"n": 2}).job
        drain(engine, lambda: not status(service, job.job_id).status.open)
    finally:
        LOG.handlers[:] = engine_logger
        LOG.setLevel(level)
    assert [trace for trace, _ in seen] == [request_trace]


def test_cancel_still_works_after_the_database_failed_to_answer_once(caplog):
    """X-84: one error in the cancel watcher must not end the watching."""

    class Blinks(JobService):
        failures = 0

        def peek(self, job_id):
            job = super().peek(job_id)
            # the watcher's reads: of a running job, outside the test's own thread
            watching = threading.current_thread() is not threading.main_thread() and job.status is JobStatus.RUNNING
            if watching and self.failures < 2:
                type(self).failures += 1
                raise ConnectionError("connection dropped")
            return job

    release.clear()
    registry = kinds()
    queue = InMemoryJobQueue()
    service = Blinks(InMemoryJobStore(), queue, registry, logger=LOG)
    runner = JobRunner(service, registry, logger=LOG, metrics=WorkerMetrics(), hold_delay=0.05, cancel_check=0.02)
    job = service.enqueue(ALICE, "test.slow", {}).job
    asked = []

    def cancel_after_the_failures():
        current = JobService.peek(service, job.job_id)
        if Blinks.failures and current.status is JobStatus.RUNNING and not asked:
            asked.append(service.cancel(ALICE, job.job_id))
        return not current.status.open

    started = time.monotonic()
    drain(MemoryEngine(queue, runner, CONFIG, WorkerMetrics(), LOG), cancel_after_the_failures)
    release.set()
    done = JobService.peek(service, job.job_id)
    assert (done.status, done.notice_code) == (JobStatus.CANCELLED, "job_cancelled")
    assert time.monotonic() - started < 5
