"""The worker on PgQueuer and a real Postgres (spec-async-jobs Q3): jobs run, two workers never run the same job, and
a killed worker's job runs once more and stays correct.

Runs only when LIGHTHOUSE_TEST_PG_URL points at a local Postgres (scripts/check_before_pr.py sets it). Each run uses
its own schema and drops it afterwards. Never point it at a shared database.
"""

import asyncio
import os
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest

URL = os.environ.get("LIGHTHOUSE_TEST_PG_URL")
pytestmark = pytest.mark.skipif(not URL, reason="LIGHTHOUSE_TEST_PG_URL not set (local Postgres only)")
ROOT = Path(__file__).resolve().parents[1]
ALICE = ("alice", "org-a")


@pytest.fixture()
def schema():
    from sqlalchemy import create_engine, text

    from lighthouse_poc.config import OpsStoreConfig
    from lighthouse_poc.platform.ops_store import OpsMigrator, OpsStore, sqlalchemy_url

    try:
        import pgqueuer  # noqa: F401
    except ImportError:  # never a silent skip of the Postgres tests (X-50): say what to install
        pytest.fail("PgQueuer is missing: install the extra 'jobs' (python3 scripts/setup_local.py)")
    name = f"t_worker_{uuid.uuid4().hex[:8]}"
    store = OpsStore(OpsStoreConfig(kind="postgres", url=URL, schema=name))
    OpsMigrator(store, __import__("logging").getLogger("test")).upgrade()
    engine = create_engine(sqlalchemy_url(URL))
    with engine.begin() as connection:
        connection.execute(text(f"CREATE TABLE {name}.t_effect (key TEXT PRIMARY KEY, runs INTEGER NOT NULL)"))
        connection.execute(text(f"CREATE TABLE {name}.t_record (key TEXT PRIMARY KEY, job_id TEXT NOT NULL)"))
    yield name
    with engine.begin() as connection:
        connection.execute(text(f"DROP SCHEMA IF EXISTS {name} CASCADE"))
    engine.dispose()


def rows(schema, sql):
    import psycopg

    from lighthouse_poc.platform.ops_store import plain_dsn

    with psycopg.connect(plain_dsn(URL)) as conn:
        return conn.execute(sql.format(s=schema)).fetchall()


def config(**kw):
    from lighthouse_poc.config import WorkerConfig

    return WorkerConfig(**{"dequeue_timeout": 0.5, "heartbeat_timeout": 2.0, "idle_stop": 0, **kw})


def run_engines(engines, until, timeout=30.0):
    async def go():
        stop = asyncio.Event()
        tasks = [asyncio.create_task(e.run(stop)) for e in engines]
        deadline = time.monotonic() + timeout
        while not await asyncio.to_thread(until) and time.monotonic() < deadline:
            await asyncio.sleep(0.1)
        stop.set()
        return await asyncio.gather(*tasks)

    return asyncio.run(go())


def test_a_job_runs_through_pgqueuer_to_succeeded(schema):
    from lighthouse_poc.jobs import JobStatus, Requester
    from worker_fixtures import parts

    _, service, engine, metrics = parts(URL, schema, config())
    job = service.enqueue(Requester(*ALICE), "test.work", {"key": "one"}).job
    assert run_engines([engine], lambda: not service.peek(job.job_id).status.open) == ["stopped"]
    done = service.peek(job.job_id)
    assert (done.status, done.result, done.attempts) == (JobStatus.SUCCEEDED, {"key": "one", "attempt": 1}, 1)
    assert rows(schema, "SELECT runs FROM {s}.t_effect") == [(1,)]
    assert metrics.finished_total[("test.work", "succeeded")] == 1


def test_two_workers_never_run_the_same_job(schema):
    from lighthouse_poc.jobs import Requester
    from worker_fixtures import parts

    _, service, first, m1 = parts(URL, schema, config(batch_size=2, max_concurrent=2))
    _, _, second, m2 = parts(URL, schema, config(batch_size=2, max_concurrent=2))
    jobs = [service.enqueue(Requester(f"p{n}", "org-a"), "test.work", {"key": f"k{n}"}).job for n in range(20)]
    run_engines([first, second], lambda: all(not service.peek(j.job_id).status.open for j in jobs))
    assert rows(schema, "SELECT count(*), max(runs) FROM {s}.t_effect") == [(20, 1)]  # each once, none twice
    assert m1.started_total["test.work"] + m2.started_total["test.work"] == 20
    assert m1.started_total["test.work"] and m2.started_total["test.work"]  # both took work


def test_a_killed_workers_job_runs_once_more_and_stays_correct(schema):
    from lighthouse_poc.jobs import JobStatus, Requester
    from worker_fixtures import parts

    _, service, survivor, _ = parts(URL, schema, config(heartbeat_timeout=2.0))
    job = service.enqueue(Requester(*ALICE), "test.work", {"key": "kill", "hang_first": True}).job
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(ROOT / "src"), str(ROOT / "tests")])}
    proc = subprocess.Popen(
        [sys.executable, str(ROOT / "tests" / "worker_fixtures.py"), URL, schema, "2.0"],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    try:
        deadline = time.monotonic() + 30
        while service.peek(job.job_id).status is not JobStatus.RUNNING or not rows(
            schema, "SELECT 1 FROM {s}.t_effect"
        ):
            assert time.monotonic() < deadline, "the first worker never started the job"
            time.sleep(0.1)
        proc.send_signal(signal.SIGKILL)  # lost mid-job: no log, no clean shutdown
        proc.wait(10)
    finally:
        if proc.poll() is None:
            proc.kill()
    started = time.monotonic()
    run_engines([survivor], lambda: not service.peek(job.job_id).status.open)
    done = service.peek(job.job_id)
    assert (done.status, done.attempts, done.result["attempt"]) == (JobStatus.SUCCEEDED, 2, 2)
    assert rows(schema, "SELECT runs FROM {s}.t_effect") == [(2,)]  # the work ran twice ...
    assert rows(schema, "SELECT count(*) FROM {s}.t_record") == [(1,)]  # ... and left one record (idempotent)
    assert time.monotonic() - started < 20
    assert "restarted" in [e.kind for e in service.events(Requester(*ALICE), job.job_id)]


def test_a_stopping_workers_job_goes_back_to_the_queue_and_the_next_worker_finishes_it(schema):
    """Q14: a worker that stops (a deploy, a restart) while a job runs hands it back: queued again, the stop not
    counted as an attempt, and its queue entry kept. Before, PgQueuer deleted the entry (the handler raised
    CancelledError) and the job stayed running for good."""
    from lighthouse_poc.jobs import JobStatus, Requester
    from worker_fixtures import parts

    _, service, first, m1 = parts(URL, schema, config())
    job = service.enqueue(Requester(*ALICE), "test.until_stop", {"key": "stop"}).job

    def running():
        return service.peek(job.job_id).status is JobStatus.RUNNING and rows(schema, "SELECT 1 FROM {s}.t_effect")

    run_engines([first], running)  # stops the worker as soon as the job runs
    handed = service.peek(job.job_id)
    assert (handed.status, handed.attempts) == (JobStatus.QUEUED, 0)
    assert rows(schema, "SELECT count(*) FROM {s}.lh_pgqueuer WHERE status = 'queued'") == [(1,)]  # entry kept
    assert m1.finished_total[("test.until_stop", "handed_back")] == 1
    _, _, second, _ = parts(URL, schema, config())
    run_engines([second], lambda: not service.peek(job.job_id).status.open)
    done = service.peek(job.job_id)
    assert (done.status, done.attempts, done.result["runs"]) == (JobStatus.SUCCEEDED, 1, 2)
    assert "handed_back" in [e.kind for e in service.events(Requester(*ALICE), job.job_id)]


def test_two_workers_never_pass_the_fair_use_limit_together(schema):
    """Review of #177: claim takes an advisory lock per kind and organization, so two workers picking at the same
    moment cannot both see a free slot. One person, per_person 1: their jobs never run at the same time."""
    from lighthouse_poc.jobs import FairUse, Requester
    from worker_fixtures import parts

    one = FairUse(per_person=1)
    _, service, first, m1 = parts(URL, schema, config(batch_size=2, max_concurrent=2), fair_use=one)
    _, _, second, m2 = parts(URL, schema, config(batch_size=2, max_concurrent=2), fair_use=one)
    jobs = [service.enqueue(Requester(*ALICE), "test.work", {"key": f"f{n}"}).job for n in range(6)]
    run_engines([first, second], lambda: all(not service.peek(j.job_id).status.open for j in jobs), timeout=60)
    spans = sorted(
        rows(schema, "SELECT started_at, finished_at FROM {s}.job WHERE status = 'succeeded'"), key=lambda s: s[0]
    )
    assert len(spans) == 6
    assert all(earlier[1] <= later[0] for earlier, later in zip(spans, spans[1:]))  # one at a time, never two
    assert m1.held_total.get("test.work", 0) + m2.held_total.get("test.work", 0) > 0  # the limit did hold some back


def test_concurrent_claims_of_a_schedule_round_have_one_winner(schema):
    """Q10: however many workers run, one runs each round (schedule_run, ops revision ops_0002)."""
    from concurrent.futures import ThreadPoolExecutor

    from lighthouse_poc.config import OpsStoreConfig
    from lighthouse_poc.jobs.store import PostgresScheduleStore
    from lighthouse_poc.platform.ops_store import OpsStore

    ops = OpsStore(OpsStoreConfig(kind="postgres", url=URL, schema=schema))
    stores = [PostgresScheduleStore(ops.connect, ops.schema) for _ in range(8)]
    with ThreadPoolExecutor(8) as pool:
        won = list(pool.map(lambda s: s.claim("gateway.check", 60), stores))
    assert won.count(True) == 1
    assert not stores[0].claim("gateway.check", 60)  # not due again within the interval
    assert stores[0].claim("usage.collect", 15)  # each schedule on its own
    stores[0].finish("gateway.check", "ConnectionError")
    last = {r["name"]: r for r in stores[0].last()}
    assert last["gateway.check"]["last_status"] == "ConnectionError" and last["gateway.check"]["runs"] == 1


def test_a_slow_schedule_round_is_not_claimed_again_while_it_runs(schema):
    """Review of #181: a round slower than its interval never runs twice at once; a lost one is taken after 3."""
    from lighthouse_poc.config import OpsStoreConfig
    from lighthouse_poc.jobs.store import PostgresScheduleStore
    from lighthouse_poc.platform.ops_store import OpsStore

    ops = OpsStore(OpsStoreConfig(kind="postgres", url=URL, schema=schema))
    store = PostgresScheduleStore(ops.connect, ops.schema)

    def started_ago(seconds: int, finished: bool = False) -> None:
        connection = ops.connect()
        try:
            with connection.cursor() as cur:
                cur.execute(
                    f"UPDATE {schema}.schedule_run SET last_started = now() - make_interval(secs => %s), "
                    "last_finished = CASE WHEN %s THEN now() ELSE NULL END WHERE name = 'slow.round'",
                    (seconds, finished),
                )
            connection.commit()
        finally:
            connection.close()

    assert store.claim("slow.round", 60)
    started_ago(90)  # due by the interval, still running
    assert not store.claim("slow.round", 60)
    started_ago(200)  # more than three intervals: its worker is lost
    assert store.claim("slow.round", 60)
    started_ago(70, finished=True)  # finished: due again as usual
    assert store.claim("slow.round", 60)
