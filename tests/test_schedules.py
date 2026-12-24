"""Worker schedules (spec-async-jobs Q10): regular platform work on the worker instead of API threads.

A due schedule runs; one that is off in the profile does not; a failed round is recorded by its error type and runs
again; two workers on one store run a round once; schedules run beside either engine and end with the embedded
worker's idle stop. The Postgres claim: tests/test_postgres_worker.py.
"""

import asyncio
import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from lighthouse_poc.config import WorkerConfig
from lighthouse_poc.jobs import InMemoryJobQueue, InMemoryJobStore, JobKindRegistry, JobService
from lighthouse_poc.jobs.schedules import SLACK, InMemoryScheduleStore, Schedule, ScheduleRegistry
from lighthouse_worker.embedded import EmbeddedWorker
from lighthouse_worker.engines import MemoryEngine
from lighthouse_worker.metrics import WorkerMetrics
from lighthouse_worker.runner import JobRunner
from lighthouse_worker.scheduler import Scheduler

LOG = logging.getLogger("test.schedules")
PROFILE = SimpleNamespace(every=0.05)


def registry(*schedules):
    return ScheduleRegistry(tuple(schedules))


def counting(name="t.count", every=lambda p: p.every, fail=False):
    ran = []

    def run(profile, logger):
        ran.append(time.monotonic())
        if fail:
            raise ConnectionError("gateway unreachable")

    return Schedule(name, every, run), ran


def scheduler(schedules, store=None, metrics=None):
    return Scheduler(
        PROFILE, schedules, store or InMemoryScheduleStore(), logger=LOG, metrics=metrics or WorkerMetrics()
    )


def run_until(done, *schedulers, limit=30.0):
    """Run the schedulers until ``done()``. The limit only ends a broken run: a busy machine is slow, not wrong."""

    async def go():
        stop = asyncio.Event()
        tasks = [asyncio.create_task(s.run(stop)) for s in schedulers]
        deadline = time.monotonic() + limit
        while not done() and time.monotonic() < deadline:
            await asyncio.sleep(0.01)
        stop.set()
        await asyncio.gather(*tasks)

    asyncio.run(go())


class Claims(InMemoryScheduleStore):
    """The store, noting when it granted each round: spacing is checked on its clock, not on when threads started."""

    def __init__(self):
        super().__init__()
        self.granted, self._noting = [], threading.Lock()

    def claim(self, name, every):
        with self._noting:
            won = super().claim(name, every)
            if won:
                self.granted.append(self.last()[0]["last_started"])
            return won

    def spaced(self, every):
        return all((b - a).total_seconds() > every * SLACK - 1e-6 for a, b in zip(self.granted, self.granted[1:]))


def test_a_due_schedule_runs_every_interval_and_one_that_is_off_never():
    on, ran = counting()
    off, never = counting("t.off", every=lambda p: 0)
    store = Claims()
    s = scheduler(registry(on, off), store)
    assert s.active() == ["t.count"]
    run_until(lambda: len(ran) >= 3, s)
    assert len(ran) >= 3 and never == []
    assert store.spaced(PROFILE.every)  # no more often than the interval


def test_a_failed_round_is_recorded_by_its_type_and_runs_again():
    failing, ran = counting(fail=True, every=lambda p: p.every if len(ran) < 2 else 0)  # off after the second round
    store, metrics = InMemoryScheduleStore(), WorkerMetrics()

    def both_recorded():
        rows = store.last()
        recorded = metrics.schedule_total.get(("t.count", "ConnectionError"), 0)
        return recorded == 2 and rows[0]["last_finished"] >= rows[0]["last_started"]

    run_until(both_recorded, scheduler(registry(failing), store, metrics))
    assert len(ran) == 2  # tried again at the next round
    row = store.last()[0]
    assert row["last_status"] == "ConnectionError" and row["runs"] == 2
    assert metrics.schedule_total[("t.count", "ConnectionError")] == 2
    assert "gateway unreachable" not in str(row)  # the type, never the text


def test_two_workers_on_one_store_run_each_round_once():
    one, ran = counting()
    store = Claims()
    run_until(lambda: len(ran) >= 3, scheduler(registry(one), store), scheduler(registry(one), store))
    assert 3 <= len(ran) <= len(store.granted)  # every run had a claim of its own
    assert store.spaced(PROFILE.every)  # never two rounds at once


def test_the_store_claims_a_round_once_per_interval():
    now = [datetime(2026, 12, 21, tzinfo=timezone.utc)]
    store = InMemoryScheduleStore(clock=lambda: now[0])
    assert store.claim("a", 60) and not store.claim("a", 60)
    store.finish("a", "ok")
    assert not store.claim("a", 60)  # finished, and still not due
    now[0] += timedelta(seconds=55)  # 90 % of the interval: due again (timers of workers drift)
    assert store.claim("a", 60)
    store.finish("a", "ok")
    assert store.last()[0]["last_status"] == "ok" and store.last()[0]["runs"] == 2


def test_a_round_slower_than_its_interval_is_not_claimed_again_while_it_runs():
    now = [datetime(2026, 12, 21, tzinfo=timezone.utc)]
    store = InMemoryScheduleStore(clock=lambda: now[0])
    assert store.claim("gateway.check", 60)
    now[0] += timedelta(seconds=90)  # due by the interval, but the first round has not finished
    assert not store.claim("gateway.check", 60)
    now[0] += timedelta(seconds=95)  # three intervals: its worker is taken as lost
    assert store.claim("gateway.check", 60)
    store.finish("gateway.check", "ok")
    now[0] += timedelta(seconds=60)  # finished: due again after the interval as usual
    assert store.claim("gateway.check", 60)


def test_schedules_run_beside_the_engine_and_stop_with_the_embedded_idle_stop():
    one, ran = counting()
    service = JobService(InMemoryJobStore(), InMemoryJobQueue(), JobKindRegistry(()), logger=LOG)
    metrics = WorkerMetrics()
    config = WorkerConfig(dequeue_timeout=0.05, heartbeat_timeout=1, idle_stop=1.0)  # room for two rounds
    engine = MemoryEngine(
        service.queue, JobRunner(service, service.kinds, logger=LOG, metrics=metrics), config, metrics, LOG
    )
    engine.scheduler = scheduler(registry(one), metrics=metrics)
    worker = EmbeddedWorker(engine, LOG)
    worker.wake()
    deadline = time.monotonic() + 30
    while worker.running and time.monotonic() < deadline:
        time.sleep(0.02)
    assert not worker.running  # schedule rounds are not activity: the idle stop still comes
    counted = len(ran)
    assert counted >= 2
    time.sleep(0.2)
    assert len(ran) == counted  # nothing runs while it is stopped
    worker.wake()  # the next request
    deadline = time.monotonic() + 30
    while len(ran) == counted and time.monotonic() < deadline:
        time.sleep(0.02)
    assert len(ran) > counted
    worker.stop()


def test_the_platform_operations_register_their_schedules_off_without_their_settings():
    from lighthouse_poc.jobs import SCHEDULES
    from lighthouse_poc.platform import ops_jobs

    assert {"gateway.check", "usage.collect"} <= set(SCHEDULES.names())
    bare = SimpleNamespace(platform=None, gateway=SimpleNamespace(admin=SimpleNamespace(kind="kong", check_seconds=60)))
    assert ops_jobs.gateway_check_every(bare) == 0 and ops_jobs.usage_collect_every(bare) == 0
    kong = SimpleNamespace(
        platform=SimpleNamespace(usage_source="kong_log", usage_collect_seconds=15),
        gateway=SimpleNamespace(admin=SimpleNamespace(kind="kong", check_seconds=60)),
    )
    assert ops_jobs.gateway_check_every(kong) == 60 and ops_jobs.usage_collect_every(kong) == 15


def test_the_worker_loads_the_platform_operations():
    from lighthouse_worker.main import KIND_MODULES, build_worker

    assert "lighthouse_poc.platform.ops_jobs" in KIND_MODULES
    from lighthouse_poc.config import load_profile

    worker = build_worker(load_profile("local", env={}))
    assert worker.engine.scheduler is not None
    assert {"gateway.check", "usage.collect"} <= set(worker.engine.scheduler.schedules.names())


def test_the_api_starts_no_background_threads_of_its_own():
    """Q10: the gateway check and usage collection threads are gone; the API starts the embedded worker instead."""
    import inspect

    from lighthouse_poc.api import app

    source = inspect.getsource(app.create_app)
    assert "run_every" not in source and "collect_usage" not in source and "start_worker" in source


def test_start_embedded_follows_the_worker_mode():
    from lighthouse_poc.jobs import start_embedded

    service = JobService(InMemoryJobStore(), InMemoryJobQueue(), JobKindRegistry(()), logger=LOG)
    off = SimpleNamespace(worker=WorkerConfig(mode="service"))
    assert start_embedded(off, service, LOG) is None
