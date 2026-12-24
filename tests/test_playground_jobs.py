"""Q7: Playground runs as ``playground.run`` jobs: many at once, each with its own usage tracker; results kept for the
person who ran them only, never shown as text in job lists."""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from types import SimpleNamespace

import pytest

from lighthouse_poc import playground_jobs, usage
from lighthouse_poc.config import WorkerConfig, load_profile
from lighthouse_poc.exceptions import ModelInvocationError
from lighthouse_poc.jobs import InMemoryJobQueue, InMemoryJobStore, JobKindRegistry, JobService, Requester
from lighthouse_poc.jobs.errors import JobNotFound
from lighthouse_poc.jobs.service import FairUse
from lighthouse_poc.usage import UsageTracker, activate, active_tracker
from lighthouse_worker.engines import MemoryEngine
from lighthouse_worker.metrics import WorkerMetrics
from lighthouse_worker.runner import JobRunner

LOG = logging.getLogger("test.playground")
ANA, BEN = Requester("ana", "org-1"), Requester("ben", "org-1")
PROFILE = load_profile("local")


class Fake:
    """A model that waits a little, notes the tracker its call would be tagged with, and answers JSON."""

    def __init__(self, key, seen, lock, delay=0.2):
        self.key, self.seen, self.lock, self.delay = key, seen, lock, delay

    def complete_messages(self, messages, tags=None):
        if self.key == "broken":
            raise ModelInvocationError("busy", "rate_limit")
        with self.lock:
            self.seen["running"] += 1
            self.seen["most"] = max(self.seen["most"], self.seen["running"])
        if "hold_until" in self.seen:  # answer only once this many calls are in flight together
            if self.seen["running"] >= self.seen["hold_until"]:
                self.seen["together"].set()
            self.seen["together"].wait(5)
        time.sleep(self.delay)
        with self.lock:
            self.seen["running"] -= 1
            self.seen["trackers"].append(active_tracker())
        return SimpleNamespace(text='{"answer": "ok"}', prompt_tokens=3, completion_tokens=2, served_model="s")


@pytest.fixture
def models(monkeypatch):
    seen = {"running": 0, "most": 0, "trackers": []}
    lock = threading.Lock()
    monkeypatch.setattr(playground_jobs, "chat_model", lambda profile, key, logger: Fake(key, seen, lock))
    monkeypatch.setattr(playground_jobs, "price_of", lambda profile: lambda key, i, o: 0.0)
    monkeypatch.setenv("LIGHTHOUSE_RECORD_USAGE", "false")
    return seen


def _setup(max_concurrent=8, fair_use=None):
    queue = InMemoryJobQueue()
    registry = JobKindRegistry((playground_jobs.RUN_KIND,))
    service = JobService(InMemoryJobStore(), queue, registry, logger=LOG, fair_use=fair_use)
    metrics = WorkerMetrics()
    runner = JobRunner(
        service, registry, logger=LOG, metrics=metrics, profile=PROFILE, hold_delay=0.02, cancel_check=0.02
    )
    config = WorkerConfig(
        dequeue_timeout=0.02,
        heartbeat_timeout=1,
        idle_stop=0,
        cancel_check=0.02,
        batch_size=4,
        max_concurrent=max_concurrent,
    )
    return service, MemoryEngine(queue, runner, config, metrics, LOG)


def _drain(engine, until, timeout=10.0):
    async def go():
        stop = asyncio.Event()
        task = asyncio.create_task(engine.run(stop))
        deadline = time.monotonic() + timeout
        while not until() and time.monotonic() < deadline:
            await asyncio.sleep(0.02)
        stop.set()
        await task

    asyncio.run(go())


def _run(models_=("small",), text="hi"):
    messages = [{"role": "user", "content": text}]
    return playground_jobs.PlaygroundRun(
        mode="text", calls=[playground_jobs.PlaygroundCall(model=m, messages=messages) for m in models_], input=text
    )


def _done(service, ids):
    return lambda: all(not service.peek(i).status.open for i in ids)


def test_many_runs_go_at_once_each_with_its_own_tracker_and_no_process_wide_one(models):
    service, engine = _setup(max_concurrent=8)
    people = [Requester(f"p{i}", "org-1") for i in range(6)]
    ids = [service.enqueue(p, playground_jobs.PLAYGROUND_RUN, _run()).job.job_id for p in people]
    chat = UsageTracker()  # a chat turn's process-wide tracker, active the whole time
    models.update(hold_until=4, together=threading.Event())  # in parallel, not one after the other
    with activate(chat):
        _drain(engine, _done(service, ids))
    assert all(service.peek(i).status.value == "succeeded" for i in ids)
    assert models["most"] >= 4 and models["together"].is_set()
    trackers = models["trackers"]
    assert len(trackers) == 6 and len({id(t) for t in trackers}) == 6  # one tracker per run
    assert chat not in trackers  # the chat turn's tracker never tags a Playground call
    assert all(t.context.activity == "playground" for t in trackers)


def test_a_per_thread_tracker_stays_in_its_thread():
    mine, others = UsageTracker(), []
    with activate(mine, per_thread=True):
        assert active_tracker() is mine
        worker = threading.Thread(target=lambda: others.append(active_tracker()))
        worker.start()
        worker.join()
    assert others == [None] and active_tracker() is None
    assert usage._ACTIVE == []


def test_fair_use_limits_come_from_the_profile_before_the_kind():
    kind = playground_jobs.RUN_KIND
    assert FairUse().limits(kind) == (playground_jobs.PER_PERSON, playground_jobs.PER_ORG)
    tuned = FairUse(kinds={playground_jobs.PLAYGROUND_RUN: {"per_person": 1, "per_org": 200}})
    assert tuned.limits(kind) == (1, 200)


def test_the_worker_holds_one_persons_runs_to_their_share(models):
    service, engine = _setup(
        max_concurrent=8, fair_use=FairUse(kinds={playground_jobs.PLAYGROUND_RUN: {"per_person": 1, "per_org": 50}})
    )
    ids = [service.enqueue(ANA, playground_jobs.PLAYGROUND_RUN, _run()).job.job_id for _ in range(3)]
    _drain(engine, _done(service, ids))
    assert models["most"] == 1 and all(service.peek(i).status.value == "succeeded" for i in ids)


def test_one_models_failure_is_its_answer_and_the_run_still_succeeds(models):
    service, engine = _setup()
    job_id = service.enqueue(ANA, playground_jobs.PLAYGROUND_RUN, _run(("small", "broken"))).job.job_id
    _drain(engine, _done(service, [job_id]))
    result = service.own(ANA, playground_jobs.PLAYGROUND_RUN, job_id).result
    assert [a["status"] for a in result["results"]] == ["ok", "error"]
    assert result["results"][1]["error"] == "rate_limit" and result["input"] == "hi"


def test_lists_show_no_text_and_only_the_person_reads_their_run(models):
    service, engine = _setup()
    job_id = service.enqueue(ANA, playground_jobs.PLAYGROUND_RUN, _run(text="a private question")).job.job_id
    _drain(engine, _done(service, [job_id]))
    listed = service.list(ANA, kind=playground_jobs.PLAYGROUND_RUN).items[0]
    assert listed.result == {
        "mode": "text",
        "prompt_name": None,
        "prompt_version": None,
        "case_id": None,
        "models": [{"model": "small", "status": "ok"}],
    }
    assert "private" not in str(service.get(ANA, job_id).as_dict())
    assert service.own(ANA, playground_jobs.PLAYGROUND_RUN, job_id).result["input"] == "a private question"
    with pytest.raises(JobNotFound):
        service.own(BEN, playground_jobs.PLAYGROUND_RUN, job_id)  # a colleague, whatever their roles
    with pytest.raises(JobNotFound):
        service.own(Requester("ana", "org-2"), playground_jobs.PLAYGROUND_RUN, job_id)
    assert service.list(BEN, kind=playground_jobs.PLAYGROUND_RUN, mine=True).total == 0


def test_cancel_stops_before_the_next_model(models):
    service, engine = _setup()
    job_id = service.enqueue(ANA, playground_jobs.PLAYGROUND_RUN, _run(("small", "medium", "large"))).job.job_id

    def cancel_once_running():
        while service.peek(job_id).status.value != "running":
            time.sleep(0.01)
        service.cancel(ANA, job_id)

    threading.Thread(target=cancel_once_running, daemon=True).start()
    _drain(engine, _done(service, [job_id]))
    assert service.peek(job_id).status.value == "cancelled" and len(models["trackers"]) < 3


def test_the_kind_keeps_results_30_days_never_retries_and_never_dedupes():
    kind = playground_jobs.RUN_KIND
    assert kind.keep_result_days == 30 and kind.retries == 0 and kind.dedupe is None
    assert kind.result_view is playground_jobs.summary_view and kind.result_permission == "playground.run"


def test_old_runs_are_cleared_by_the_hourly_schedule(monkeypatch):
    from datetime import timedelta

    from lighthouse_poc.jobs.store import utcnow
    from lighthouse_poc.platform import ops_jobs

    now = [utcnow() - timedelta(days=31)]
    jobs = JobService(
        InMemoryJobStore(),
        InMemoryJobQueue(),
        JobKindRegistry((playground_jobs.RUN_KIND,)),
        logger=LOG,
        clock=lambda: now[0],
    )
    old = jobs.enqueue(ANA, playground_jobs.PLAYGROUND_RUN, _run(text="old")).job
    jobs.claim(old.job_id)
    jobs.succeed(old.job_id, result={"mode": "text", "input": "old", "results": []})
    now[0] = utcnow()
    new = jobs.enqueue(ANA, playground_jobs.PLAYGROUND_RUN, _run(text="new")).job
    jobs.claim(new.job_id)
    jobs.succeed(new.job_id, result={"mode": "text", "input": "new", "results": []})
    monkeypatch.setattr(ops_jobs, "once_per_profile", lambda profile, what, build: jobs)
    assert ops_jobs.clear_results(SimpleNamespace(), LOG)[playground_jobs.PLAYGROUND_RUN] == 1
    assert jobs.peek(old.job_id).result is None and jobs.peek(new.job_id).result["input"] == "new"


def test_the_persons_own_history_needs_no_job_view(models):
    class NoJobView:
        def require(self, requester, permission, **_):
            if permission.startswith("job.view"):
                raise PermissionError(permission)

        def allows(self, requester, permission, **_):
            return not permission.startswith("job.view")

    queue = InMemoryJobQueue()
    service = JobService(
        InMemoryJobStore(), queue, JobKindRegistry((playground_jobs.RUN_KIND,)), access=NoJobView(), logger=LOG
    )
    service.enqueue(ANA, playground_jobs.PLAYGROUND_RUN, _run())
    assert service.list(ANA, kind=playground_jobs.PLAYGROUND_RUN, mine=True).total == 1
    with pytest.raises(PermissionError):
        service.list(ANA, kind=playground_jobs.PLAYGROUND_RUN)  # the Activity list still needs job.view
