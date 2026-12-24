"""The jobs module on a real Postgres with PgQueuer (spec-async-jobs Q2): our row and the queue entry commit together.

Runs only when LIGHTHOUSE_TEST_PG_URL points at a local Postgres (scripts/check_before_pr.py sets it). Each run uses
its own schema (our chain at head plus PgQueuer's tables) and drops it afterwards. Never point it at a shared database.
"""

import logging
import os
import threading
import time
import uuid

import pytest
from pydantic import BaseModel

URL = os.environ.get("LIGHTHOUSE_TEST_PG_URL")
pytestmark = pytest.mark.skipif(not URL, reason="LIGHTHOUSE_TEST_PG_URL not set (local Postgres only)")
LOG = logging.getLogger("test")


class Request(BaseModel):
    use_case: str
    dataset: str


@pytest.fixture()
def ops():
    from sqlalchemy import create_engine, text

    from lighthouse_poc.config import OpsStoreConfig
    from lighthouse_poc.platform.ops_store import OpsMigrator, OpsStore, sqlalchemy_url

    try:
        import pgqueuer  # noqa: F401
    except ImportError:  # never a silent skip of the Postgres tests (X-50): say what to install
        pytest.fail("PgQueuer is missing: install the extra 'jobs' (python3 scripts/setup_local.py)")
    schema = f"t_jobs_{uuid.uuid4().hex[:8]}"
    store = OpsStore(OpsStoreConfig(kind="postgres", url=URL, schema=schema))
    OpsMigrator(store, LOG).upgrade()
    yield store
    engine = create_engine(sqlalchemy_url(URL))
    with engine.begin() as connection:
        connection.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
    engine.dispose()


def service(ops, queue=None, **kw):
    from lighthouse_poc.jobs import JobKind, JobKindRegistry, JobService, PgQueuerJobQueue, PostgresJobStore

    kinds = JobKindRegistry(
        (
            JobKind(
                "evaluation.run",
                Request,
                permission="eval.run",
                dedupe=lambda r: f"{r.use_case}/{r.dataset}",
                resource_type="use_case",
                resource_id=lambda r: r.use_case,
            ),
            JobKind("platform.sync", Request, permission="eval.run"),
            JobKind(
                "platform.check", Request, permission="eval.run", dedupe=lambda r: r.use_case, dedupe_while_open=True
            ),
        )
    )
    return JobService(
        PostgresJobStore(ops.connect, ops.schema),
        queue or PgQueuerJobQueue(ops.schema, ops.prefix),
        kinds,
        logger=LOG,
        **kw,
    )


def queue_rows(ops) -> list[dict]:
    from psycopg.rows import dict_row

    with ops.connect() as connection, connection.cursor(row_factory=dict_row) as cur:
        cur.execute(f"SELECT id, entrypoint, headers FROM {ops.schema}.{ops.prefix}pgqueuer ORDER BY id")
        return cur.fetchall()


A = ("alice", "org-a")


def test_enqueue_writes_our_row_and_the_pgqueuer_entry_together(ops):
    from lighthouse_poc.jobs import JobStatus, Requester

    jobs = service(ops)
    job = jobs.enqueue(Requester(*A), "evaluation.run", {"use_case": "uc1", "dataset": "golden"}).job
    rows = queue_rows(ops)
    assert len(rows) == 1 and rows[0]["entrypoint"] == "evaluation.run" and rows[0]["id"] == job.queue_job_id
    assert '"lh_job_id": "' + job.job_id in str(rows[0]["headers"]).replace("'", '"')
    stored = jobs.get(Requester(*A), job.job_id)
    assert (stored.status, stored.resource_id, stored.queued_at is not None) == (JobStatus.QUEUED, "uc1", True)
    assert [e.kind for e in jobs.events(Requester(*A), job.job_id)] == ["queued"]


def test_a_failing_queue_rolls_our_row_back(ops):
    from lighthouse_poc.jobs import PgQueuerJobQueue, Requester

    class FailsAfterEnqueue(PgQueuerJobQueue):
        def enqueue(self, tx, entrypoint, payload, *, job_id, priority=0):
            super().enqueue(tx, entrypoint, payload, job_id=job_id, priority=priority)
            raise ConnectionError("lost the connection after the queue insert")

    jobs = service(ops, queue=FailsAfterEnqueue(ops.schema, ops.prefix))
    with pytest.raises(ConnectionError):
        jobs.enqueue(Requester(*A), "evaluation.run", {"use_case": "uc1", "dataset": "golden"})
    assert queue_rows(ops) == [] and service(ops).list(Requester(*A)).total == 0


def test_the_same_request_twice_returns_the_first_job_even_at_the_same_moment(ops):
    from lighthouse_poc.jobs import Requester

    jobs = service(ops)
    results, start = [], threading.Barrier(4)

    def ask(n):
        start.wait()
        results.append(
            jobs.enqueue(Requester(f"p{n}", "org-a"), "evaluation.run", {"use_case": "uc1", "dataset": "golden"})
        )

    threads = [threading.Thread(target=ask, args=(n,)) for n in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len({r.job.job_id for r in results}) == 1 and sum(r.created for r in results) == 1
    assert len(queue_rows(ops)) == 1


def test_failed_jobs_give_their_key_up_and_finished_ones_keep_it(ops):
    from lighthouse_poc.jobs import Requester

    jobs, who = service(ops), Requester(*A)
    first = jobs.enqueue(who, "evaluation.run", {"use_case": "uc1", "dataset": "golden"}).job
    jobs.start(first.job_id)
    jobs.fail(first.job_id)
    second = jobs.enqueue(who, "evaluation.run", {"use_case": "uc1", "dataset": "golden"})
    assert second.created
    jobs.start(second.job.job_id)
    jobs.succeed(second.job.job_id, result={"cases": 3})
    again = jobs.enqueue(who, "evaluation.run", {"use_case": "uc1", "dataset": "golden"})
    assert not again.created and again.job.result == {"cases": 3}


def test_lists_page_on_the_server_and_scope_by_person_and_organization(ops):
    from lighthouse_poc.jobs import JobNotFound, JobStatus, Requester

    jobs = service(ops)
    ids = [
        jobs.enqueue(Requester(*A), "platform.sync", {"use_case": "u", "dataset": str(n)}).job.job_id for n in range(12)
    ]
    other = jobs.enqueue(Requester("carol", "org-b"), "platform.sync", {"use_case": "u", "dataset": "x"}).job
    page = jobs.list(Requester(*A), limit=10)
    assert (page.total, len(page.items), page.items[0].job_id) == (12, 10, ids[-1])
    assert jobs.list(Requester(*A), limit=10, offset=20).total == 12
    assert jobs.list(Requester("carol", "org-b")).total == 1
    with pytest.raises(JobNotFound):
        jobs.get(Requester(*A), other.job_id)
    jobs.cancel(Requester(*A), ids[0])
    assert jobs.list(Requester(*A), statuses=[JobStatus.CANCELLED]).total == 1


def test_the_summary_counts_open_jobs_and_those_finished_since_scoped_like_the_list(ops):
    """Activity's score cards (Q5) on Postgres: the same counts as in memory, never another organization's."""
    from datetime import timedelta

    from lighthouse_poc.jobs import Requester
    from lighthouse_poc.jobs.store import utcnow

    jobs = service(ops)
    made = [jobs.enqueue(Requester(*A), "platform.sync", {"use_case": "u", "dataset": str(n)}).job for n in range(4)]
    jobs.enqueue(Requester("carol", "org-b"), "platform.sync", {"use_case": "u", "dataset": "x"})
    jobs.start(made[0].job_id)
    jobs.start(made[1].job_id)
    jobs.succeed(made[1].job_id)
    jobs.start(made[2].job_id)
    jobs.fail(made[2].job_id)
    counts = jobs.summary(Requester(*A), utcnow() - timedelta(hours=1))
    assert counts == {"queued": 1, "running": 1, "succeeded": 1, "failed": 1, "cancelled": 0}
    later = jobs.summary(Requester(*A), utcnow() + timedelta(hours=1))  # finished before ``since``: not counted
    assert later == {"queued": 1, "running": 1, "succeeded": 0, "failed": 0, "cancelled": 0}
    assert jobs.summary(Requester("carol", "org-b"), utcnow() - timedelta(hours=1))["queued"] == 1


def test_jobs_of_a_resource_open_ones_of_a_kind_and_old_results_cleared(ops):
    """Q6 on Postgres (ops revision ops_0003's index): a run's newest traces job, whoever started it; every open
    evaluation; a result cleared after its kind's keep_result_days, without counting as a change people follow."""
    from datetime import timedelta

    from lighthouse_poc.jobs import Requester
    from lighthouse_poc.jobs.store import utcnow

    jobs = service(ops)
    first = jobs.enqueue(Requester(*A), "evaluation.run", {"use_case": "u", "dataset": "1"}).job
    second = jobs.enqueue(Requester("carol", "org-b"), "evaluation.run", {"use_case": "u", "dataset": "2"}).job
    jobs.enqueue(Requester(*A), "evaluation.run", {"use_case": "v", "dataset": "1"})
    assert [j.job_id for j in jobs.for_resource("evaluation.run", "use_case", "u")] == [second.job_id, first.job_id]
    assert jobs.for_resource("platform.sync", "use_case", "u") == []
    jobs.start(first.job_id)
    jobs.succeed(first.job_id, result={"traces": ["text"]})
    assert {j.job_id for j in jobs.open_jobs("evaluation.run")} == {second.job_id} | {
        j.job_id for j in jobs.for_resource("evaluation.run", "use_case", "v")
    }
    stamped = jobs.peek(first.job_id).updated_at
    assert jobs.clear_results("evaluation.run", utcnow() - timedelta(days=1)) == 0  # not old enough
    assert jobs.clear_results("evaluation.run", utcnow() + timedelta(seconds=1)) == 1
    cleared = jobs.peek(first.job_id)
    assert cleared.result is None and cleared.updated_at == stamped and cleared.status.value == "succeeded"


def test_admission_counts_running_jobs_and_ahead_counts_the_queue(ops):
    from lighthouse_poc.jobs import FairUse, Requester

    jobs = service(ops, fair_use=FairUse(per_person=1, per_org=5))
    first, second, third = (
        jobs.enqueue(Requester(*A), "platform.sync", {"use_case": "u", "dataset": str(n)}).job for n in range(3)
    )
    jobs.start(first.job_id)
    held = jobs.admission(jobs.get(Requester(*A), third.job_id))
    assert (held.start, held.reason, held.ahead) == (False, "per_person", 1)
    jobs.progress(first.job_id, 0.5, "6 of 12 records")
    jobs.succeed(first.job_id)
    assert jobs.admission(jobs.get(Requester(*A), second.job_id)).start
    assert [e.kind for e in jobs.events(Requester(*A), first.job_id)] == ["queued", "started", "progress", "succeeded"]


def test_a_change_made_by_another_process_reaches_the_stream_through_notify(ops):
    """The worker changes a job; the API's stream hears it through LISTEN/NOTIFY within a second (QD-7, Q4)."""
    import asyncio
    import time

    from lighthouse_poc.jobs import Requester
    from lighthouse_poc.jobs.feed import JobFeed, JobWakeups

    api, worker = service(ops), service(ops)  # two services: no in-process wake-up between them
    feed = JobFeed(api, JobWakeups(ops, LOG), poll=30.0, max_poll=30.0, keepalive=30.0)
    who = Requester("p1", "org-a")
    job = api.enqueue(who, "platform.sync", {"use_case": "u", "dataset": "d"}).job

    async def go():
        events = feed.events(who, timeout=10)
        assert (await anext(events))["type"] == "ready"
        got: asyncio.Queue = asyncio.Queue()

        async def consume():  # the stream subscribes (and the listener starts) once it runs past ``ready``
            async for event in events:
                await got.put(event)

        reader = asyncio.create_task(consume())
        for _ in range(50):  # until the listener is up (it connects in the background)
            if feed.wakeups.listening:
                break
            await asyncio.sleep(0.05)
        assert feed.wakeups.listening
        for _ in range(50):  # the listener's own notification proves the path, with no job at all (X-110)
            if feed.wakeups.notified:
                break
            await asyncio.sleep(0.05)
        assert feed.wakeups.notified
        started = time.monotonic()
        await asyncio.to_thread(worker.start, job.job_id)
        try:
            while True:
                event = await asyncio.wait_for(got.get(), timeout=5.0)
                if event["type"] == "job" and event["job"]["status"] == "running":
                    assert feed.wakeups.notified  # the NOTIFY arrived: from now on the stream trusts it
                    return time.monotonic() - started
        finally:
            reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)

    assert asyncio.run(go()) < 1.0


def test_a_kind_deduped_only_while_open_gives_its_key_up_when_it_succeeds(ops):
    """Q6: the unique dedupe index lets the same check start again once the first one succeeded."""
    from lighthouse_poc.jobs import Requester

    jobs = service(ops)
    first = jobs.enqueue(Requester(*A), "platform.check", {"use_case": "u", "dataset": "1"}).job
    assert jobs.enqueue(Requester(*A), "platform.check", {"use_case": "u", "dataset": "1"}).job.job_id == first.job_id
    jobs.start(first.job_id)
    assert jobs.succeed(first.job_id, result={"ok": True}).dedupe_key is None
    again = jobs.enqueue(Requester(*A), "platform.check", {"use_case": "u", "dataset": "1"})
    assert again.created and again.job.job_id != first.job_id
    # the default stays: a succeeded evaluation.run (test kind) still answers the same request
    run = jobs.enqueue(Requester(*A), "evaluation.run", {"use_case": "w", "dataset": "1"}).job
    jobs.start(run.job_id)
    jobs.succeed(run.job_id, result_ref="r")
    assert jobs.enqueue(Requester(*A), "evaluation.run", {"use_case": "w", "dataset": "1"}).job.job_id == run.job_id


def test_a_job_waiting_at_a_restart_is_run_by_the_next_process(ops):
    """X-107: what a store is for. One process takes the job and ends before any worker ran; a new one runs it."""
    from dataclasses import replace

    from lighthouse_poc.config import WorkerConfig, load_profile
    from lighthouse_poc.jobs import (
        JobKind,
        JobKindRegistry,
        JobService,
        JobStatus,
        PgQueuerJobQueue,
        PostgresJobStore,
        Requester,
    )
    from lighthouse_worker.embedded import EmbeddedWorker
    from lighthouse_worker.main import build_worker

    kinds = JobKindRegistry(
        (JobKind("restart.check", Request, permission="eval.run", handler=lambda context, payload: {"done": True}),)
    )

    def process() -> JobService:  # nothing shared with an earlier one but the database
        return JobService(PostgresJobStore(ops.connect, ops.schema), PgQueuerJobQueue(ops.schema, ops.prefix), kinds)

    who = Requester(*A)
    job = process().enqueue(who, "restart.check", {"use_case": "u", "dataset": "d"}).job
    after = process()
    profile = replace(
        load_profile("local", env={}),
        ops_store=ops.config,
        worker=WorkerConfig(dequeue_timeout=0.1, heartbeat_timeout=1, idle_stop=0, schedules=False),
    )
    worker = EmbeddedWorker(build_worker(profile, service=after, kinds=kinds).engine)
    worker.wake()
    try:
        deadline = time.monotonic() + 15
        while after.get(who, job.job_id).status != JobStatus.SUCCEEDED and time.monotonic() < deadline:
            time.sleep(0.05)
        assert after.get(who, job.job_id).status == JobStatus.SUCCEEDED
    finally:
        worker.stop()
    assert queue_rows(ops) == []


def test_a_set_of_jobs_over_the_waiting_limit_leaves_no_row_and_no_queue_entry(ops):
    """X-87 on the real tables and PgQueuer."""
    from lighthouse_poc.jobs import Requester
    from lighthouse_poc.jobs.errors import JobLimitReached
    from lighthouse_poc.jobs.service import FairUse

    jobs = service(ops, fair_use=FairUse(queued_per_person=1))
    with pytest.raises(JobLimitReached):
        jobs.enqueue_all(Requester(*A), "evaluation.run", [{"use_case": "uc1", "dataset": d} for d in ("a", "b")])
    assert queue_rows(ops) == [] and jobs.list(Requester(*A)).total == 0
