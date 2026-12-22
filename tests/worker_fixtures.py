"""Job kinds and a worker process for tests/test_postgres_worker.py (not a test module itself).

The handlers write to ``<schema>.t_effect`` so a test can see how often work ran and that a re-run left one record
(idempotent, QD-4).
"""

from __future__ import annotations

import asyncio
import logging
import sys
import time

from pydantic import BaseModel

from lighthouse_poc.config import OpsStoreConfig, WorkerConfig
from lighthouse_poc.jobs import JobKind, JobKindRegistry, JobService, PgQueuerJobQueue, PostgresJobStore
from lighthouse_poc.jobs.context import WorkerStopping
from lighthouse_poc.platform.ops_store import OpsStore, plain_dsn

LOG = logging.getLogger("test.worker.pg")


class Task(BaseModel):
    key: str
    hang_first: bool = False  # the first attempt hangs (until the worker is killed)


def _effect(ops: OpsStore, job_id: str, key: str) -> None:
    import psycopg

    with psycopg.connect(plain_dsn(ops.config.url), autocommit=True) as conn:
        conn.execute(
            f"INSERT INTO {ops.schema}.t_effect (key, runs) VALUES (%s, 1) "
            "ON CONFLICT (key) DO UPDATE SET runs = t_effect.runs + 1",
            (key,),
        )
        conn.execute(
            f"INSERT INTO {ops.schema}.t_record (key, job_id) VALUES (%s, %s) ON CONFLICT (key) DO NOTHING",
            (key, job_id),
        )


def registry(ops: OpsStore) -> JobKindRegistry:
    def work(ctx, task: Task):
        _effect(ops, ctx.job.job_id, task.key)
        if task.hang_first and ctx.attempt == 1:
            time.sleep(120)  # killed before this ends
        time.sleep(0.05)
        return {"key": task.key, "attempt": ctx.attempt}

    def until_stop(ctx, task: Task):
        """The first run waits for its worker to stop and hands the job on, like a handler with a child process; a
        later run (the next worker) finishes. Runs are counted in ``t_effect``: a handed-back job keeps attempt 1."""
        import psycopg

        _effect(ops, ctx.job.job_id, task.key)
        with psycopg.connect(plain_dsn(ops.config.url), autocommit=True) as conn:
            runs = conn.execute(f"SELECT runs FROM {ops.schema}.t_effect WHERE key = %s", (task.key,)).fetchone()[0]
        while runs == 1:
            if ctx.stopping:
                raise WorkerStopping("handed on")
            time.sleep(0.05)
        return {"key": task.key, "runs": runs}

    return JobKindRegistry(
        (
            JobKind("test.work", Task, permission="eval.run", handler=work),
            JobKind("test.until_stop", Task, permission="eval.run", handler=until_stop),
        )
    )


def parts(url: str, schema: str, config: WorkerConfig, fair_use=None):
    from lighthouse_worker.engines import PgQueuerEngine
    from lighthouse_worker.metrics import WorkerMetrics
    from lighthouse_worker.runner import JobRunner

    ops = OpsStore(OpsStoreConfig(kind="postgres", url=url, schema=schema))
    kinds = registry(ops)
    service = JobService(
        PostgresJobStore(ops.connect, ops.schema),
        PgQueuerJobQueue(ops.schema, ops.prefix),
        kinds,
        logger=LOG,
        **({"fair_use": fair_use} if fair_use else {}),
    )
    metrics = WorkerMetrics()
    runner = JobRunner(service, kinds, logger=LOG, metrics=metrics, hold_delay=0.2, cancel_check=0.2)
    return ops, service, PgQueuerEngine(ops, kinds, runner, config, metrics, LOG), metrics


def worker_process(url: str, schema: str, heartbeat: float) -> None:
    """Run a PgQueuer worker until killed (the test sends SIGKILL)."""
    config = WorkerConfig(dequeue_timeout=0.5, heartbeat_timeout=heartbeat, batch_size=1, max_concurrent=1, idle_stop=0)
    _, _, engine, _ = parts(url, schema, config)
    print("READY", flush=True)
    asyncio.run(engine.run(asyncio.Event()))


if __name__ == "__main__":
    worker_process(sys.argv[1], sys.argv[2], float(sys.argv[3]))
