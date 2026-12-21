"""PgQueuer spike: measure what the background-jobs design depends on (developer tool, never shipped).

Runs against one Postgres database in a throwaway schema (dropped at the end unless --keep) and prints one JSON
document with every measurement:

  upgrade      `pgq upgrade --plan`, `pgq upgrade`, the plan again (must be empty) and `pgq verify`
  atomic       enqueue inside our own transaction: rolled back -> no queue row; committed -> one
  dedupe       the same dedupe_key twice: what the second enqueue does
  wakeup       enqueue -> start latency of single jobs on an idle worker, with NOTIFY and with NOTIFY lost
  throughput   N jobs on 1 and on 3 workers: jobs/s, queue wait p50/p95, jobs per worker, jobs run twice
  heartbeat    a worker killed (SIGKILL) while it runs a job: when and whether another worker runs it again

Local:     python scripts/spike_pgqueuer.py all            (LIGHTHOUSE_TEST_PG_URL or the local demo-pg database)
Lakebase:  PGQUEUER_DSN=postgresql://<identity>:<token>@<host>:5432/databricks_postgres?sslmode=require \
           python scripts/spike_pgqueuer.py all --label lakebase           (only with the Lead's OK)

Needs `pgqueuer` (`pip install -e ".[jobs]"`). Payloads hold timings only; nothing is logged but the JSON summary.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import select
import tempfile
import signal
import statistics
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCAL_DSN = "postgresql://lighthouse:lighthouse-local-only@127.0.0.1:5434/lighthouse"  # compose default (demo-pg)
SAFE = set("abcdefghijklmnopqrstuvwxyz0123456789_")


class SpikeError(RuntimeError):
    """A spike step could not run or found something the design must not accept."""


# ------------------------------------------------------------------ pure helpers (unit-tested)
def plain_dsn(url: str) -> str:
    """SQLAlchemy-style URL (postgresql+psycopg://) to a libpq DSN."""
    return url.replace("postgresql+psycopg://", "postgresql://", 1).replace("postgres+psycopg://", "postgres://", 1)


def identifier(name: str) -> str:
    """A schema or prefix we create: lower-case letters, digits and underscores only."""
    if not name or not set(name) <= SAFE or name[0].isdigit():
        raise SpikeError(f"not a safe identifier: {name!r}")
    return name


def spike_schema(name: str) -> str:
    """The throwaway schema the spike drops (CASCADE) at its start and end: only a name ending in `_spike`, so a real
    operational store (`lighthouse_ops`) can never be named by mistake."""
    identifier(name)
    if not name.endswith("_spike"):
        raise SpikeError(f"the spike drops its schema; use a name ending in _spike, not {name!r}")
    return name


def percentile(values: list[float], pct: float) -> float | None:
    """Nearest-rank percentile (pct in 0..100); None for no values."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, -(-len(ordered) * pct // 100))  # ceil without float drift
    return ordered[int(rank) - 1]


def summarise_ms(values_s: list[float]) -> dict:
    """p50/p95/max/mean in milliseconds, rounded to 0.1 ms."""
    if not values_s:
        return {"n": 0}
    ms = [v * 1000 for v in values_s]
    return {
        "n": len(ms),
        "p50_ms": round(percentile(ms, 50), 1),
        "p95_ms": round(percentile(ms, 95), 1),
        "max_ms": round(max(ms), 1),
        "mean_ms": round(statistics.fmean(ms), 1),
    }


def tail(path: Path, chars: int = 800) -> str:
    """The end of a worker's stderr, for the error that says why it did not start."""
    try:
        text = path.read_text(errors="replace").strip()
    except OSError as exc:
        return f"(no log: {type(exc).__name__})"
    return text[-chars:] or "(empty stderr)"


def plan_is_empty(plan_output: str) -> bool:
    """`pgq upgrade --plan` prints nothing to do when the schema already matches."""
    text = plan_output.lower()
    return any(marker in text for marker in ("up to date", "no changes", "nothing to", "already"))


# ------------------------------------------------------------------ settings and connections
@dataclass
class Target:
    dsn: str
    schema: str
    prefix: str
    label: str

    @property
    def env(self) -> dict[str, str]:
        return {**os.environ, "PGQUEUER_DSN": self.dsn, "PGQUEUER_SCHEMA": self.schema, "PGQUEUER_PREFIX": self.prefix}

    def settings(self):
        from pgqueuer import DBSettings

        return DBSettings(prefix=self.prefix, db_schema=self.schema)


async def connect(target: Target):
    import psycopg

    return await psycopg.AsyncConnection.connect(target.dsn, autocommit=True)


def queries_for(conn, target: Target):
    from pgqueuer import Queries
    from pgqueuer.db import PsycopgDriver

    return Queries(PsycopgDriver(conn), target.settings())


def pgq_cli(target: Target, *args: str) -> tuple[int, str, float]:
    """Run the PgQueuer CLI (DSN through the environment, never on the command line)."""
    exe = Path(sys.executable).with_name("pgq")
    cmd = [str(exe) if exe.exists() else "pgq", *args]
    started = time.perf_counter()
    done = subprocess.run(cmd, env=target.env, capture_output=True, text=True, timeout=180)
    return done.returncode, (done.stdout + done.stderr).strip(), time.perf_counter() - started


# ------------------------------------------------------------------ worker process
async def worker_main(args: argparse.Namespace) -> None:
    from pgqueuer import Job, PgQueuer
    from pgqueuer.db import PsycopgDriver

    target = Target(plain_dsn(os.environ["PGQUEUER_DSN"]), spike_schema(args.schema), identifier(args.prefix), "")
    queue_conn, record_conn = await connect(target), await connect(target)
    pgq = PgQueuer(PsycopgDriver(queue_conn), settings=target.settings())
    run_table = f"{target.schema}.spike_run"

    async def record_start(job: Job, kind: str) -> None:
        payload = json.loads(job.payload or b"{}")
        await record_conn.execute(
            f"INSERT INTO {run_table} (job_id, worker, kind, enqueued_at, started_at) VALUES (%s, %s, %s, %s, %s)",
            (int(job.id), args.name, kind, payload.get("t", 0.0), time.time()),
        )

    async def record_end(job: Job) -> None:
        await record_conn.execute(
            f"UPDATE {run_table} SET finished_at = %s WHERE job_id = %s AND worker = %s AND finished_at IS NULL",
            (time.time(), int(job.id), args.name),
        )

    @pgq.entrypoint("spike.work", concurrency_limit=0)
    async def work(job: Job) -> None:
        await record_start(job, "work")
        await asyncio.sleep(args.work_ms / 1000)
        await record_end(job)

    @pgq.entrypoint("spike.slow")
    async def slow(job: Job) -> None:
        await record_start(job, "slow")
        await asyncio.sleep(args.slow_s)
        await record_end(job)

    runner = asyncio.create_task(
        pgq.run(
            dequeue_timeout=timedelta(seconds=args.dequeue_timeout),
            batch_size=args.batch,
            max_concurrent_tasks=args.max_concurrent,
            heartbeat_timeout=timedelta(seconds=args.heartbeat),
        )
    )
    await pgq.qm.listening.wait()
    print("READY", flush=True)
    stop = asyncio.Event()
    asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, stop.set)
    await asyncio.wait({runner, asyncio.create_task(stop.wait())}, return_when=asyncio.FIRST_COMPLETED)
    pgq.shutdown.set()
    await asyncio.wait_for(runner, timeout=10)
    await queue_conn.close()
    await record_conn.close()


@dataclass
class Workers:
    target: Target
    procs: list[subprocess.Popen] = field(default_factory=list)
    logs: list[Path] = field(default_factory=list)

    def start(
        self,
        name: str,
        *,
        dequeue_timeout: float = 30,
        heartbeat: float = 30,
        batch: int = 4,
        max_concurrent: int = 4,
        work_ms: int = 50,
        slow_s: float = 15,
        ready_timeout: float = 90,
    ) -> subprocess.Popen:
        cmd = [
            sys.executable,
            str(Path(__file__).resolve()),
            "worker",
            "--name",
            name,
            "--schema",
            self.target.schema,
            "--prefix",
            self.target.prefix,
            "--dequeue-timeout",
            str(dequeue_timeout),
            "--heartbeat",
            str(heartbeat),
            "--batch",
            str(batch),
            "--max-concurrent",
            str(max_concurrent),
            "--work-ms",
            str(work_ms),
            "--slow-s",
            str(slow_s),
        ]
        log = Path(tempfile.mkstemp(prefix=f"spike-{name}-", suffix=".log")[1])
        self.logs.append(log)
        with log.open("w") as err:
            proc = subprocess.Popen(cmd, env=self.target.env, stdout=subprocess.PIPE, stderr=err, text=True)
        ready, _, _ = select.select([proc.stdout], [], [], ready_timeout)
        line = proc.stdout.readline().strip() if ready else ""
        if line != "READY":
            proc.kill()
            proc.wait(timeout=10)
            reason = "no READY within %.0f s" % ready_timeout if not ready else f"exit {proc.returncode}"
            raise SpikeError(f"worker {name} did not start ({reason}): {tail(log)}")
        self.procs.append(proc)
        return proc

    def stop_all(self) -> None:
        for proc in self.procs:
            if proc.poll() is None:
                proc.send_signal(signal.SIGTERM)
        for proc in self.procs:
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
        self.procs.clear()

    def remove_logs(self) -> None:
        for log in self.logs:
            log.unlink(missing_ok=True)
        self.logs.clear()


# ------------------------------------------------------------------ steps
async def prepare(conn, target: Target) -> None:
    await conn.execute(f"DROP SCHEMA IF EXISTS {target.schema} CASCADE")


async def step_upgrade(target: Target) -> dict:
    rc1, plan_before, t1 = pgq_cli(target, "upgrade", "--plan")
    rc2, applied, t2 = pgq_cli(target, "upgrade")
    rc3, plan_after, t3 = pgq_cli(target, "upgrade", "--plan")
    rc4, verified, t4 = pgq_cli(target, "verify", "--expect", "present")
    result = {
        "plan_before_rc": rc1,
        "upgrade_rc": rc2,
        "plan_after_rc": rc3,
        "verify_rc": rc4,
        "upgrade_s": round(t2, 2),
        "plan_after_empty": plan_is_empty(plan_after) or not plan_after,
        "plan_before_excerpt": plan_before[:400],
        "plan_after_excerpt": plan_after[:300],
        "verify_excerpt": verified[:300],
    }
    if rc2 != 0:
        raise SpikeError(f"pgq upgrade failed: {applied[:500]}")
    return result


async def run_table(conn, target: Target) -> None:
    await conn.execute(f"""CREATE TABLE IF NOT EXISTS {target.schema}.spike_run (
        job_id BIGINT, worker TEXT, kind TEXT, enqueued_at DOUBLE PRECISION,
        started_at DOUBLE PRECISION, finished_at DOUBLE PRECISION)""")
    await conn.execute(f"CREATE TABLE IF NOT EXISTS {target.schema}.spike_job (id SERIAL PRIMARY KEY, note TEXT)")


async def queue_count(conn, target: Target, entrypoint: str) -> int:
    table = f"{target.schema}.{target.settings().queue_table}"
    cur = await conn.execute(f"SELECT count(*) FROM {table} WHERE entrypoint = %s", (entrypoint,))
    return (await cur.fetchone())[0]


async def step_atomic(conn, target: Target) -> dict:
    import psycopg

    queries = queries_for(conn, target)
    try:
        async with conn.transaction():
            await conn.execute(f"INSERT INTO {target.schema}.spike_job (note) VALUES ('rolled back')")
            await queries.enqueue("spike.atomic", b"{}")
            raise psycopg.Rollback()
    except psycopg.Rollback:
        pass
    after_rollback = await queue_count(conn, target, "spike.atomic")
    async with conn.transaction():
        await conn.execute(f"INSERT INTO {target.schema}.spike_job (note) VALUES ('committed')")
        await queries.enqueue("spike.atomic", b"{}")
    after_commit = await queue_count(conn, target, "spike.atomic")
    cur = await conn.execute(f"SELECT count(*) FROM {target.schema}.spike_job")
    own_rows = (await cur.fetchone())[0]
    await conn.execute(f"DELETE FROM {target.schema}.{target.settings().queue_table} WHERE entrypoint = 'spike.atomic'")
    return {
        "queue_rows_after_rollback": after_rollback,
        "queue_rows_after_commit": after_commit,
        "own_rows_after_both": own_rows,
        "atomic": after_rollback == 0 and after_commit == 1 and own_rows == 1,
    }


async def step_dedupe(conn, target: Target) -> dict:
    queries = queries_for(conn, target)
    first = await queries.enqueue("spike.dedupe", b"{}", dedupe_key="same-request")
    skipped = await queries.enqueue("spike.dedupe", b"{}", dedupe_key="same-request", on_conflict="skip")
    try:
        await queries.enqueue("spike.dedupe", b"{}", dedupe_key="same-request")
        raised = None
    except Exception as exc:  # noqa: BLE001 - the type is the measurement
        raised = type(exc).__name__
    rows = await queue_count(conn, target, "spike.dedupe")
    await conn.execute(f"DELETE FROM {target.schema}.{target.settings().queue_table} WHERE entrypoint = 'spike.dedupe'")
    return {
        "first_id_returned": bool(first and first[0]),
        "second_with_skip": "None" if skipped == [None] else str(skipped),
        "second_default_raises": raised,
        "queue_rows": rows,
    }


async def wait_for_runs(conn, target: Target, kind: str, count: int, timeout: float, *, finished: bool = True) -> None:
    deadline = time.monotonic() + timeout
    column = "finished_at" if finished else "started_at"
    while time.monotonic() < deadline:
        cur = await conn.execute(
            f"SELECT count(*) FROM {target.schema}.spike_run WHERE kind = %s AND {column} IS NOT NULL", (kind,)
        )
        if (await cur.fetchone())[0] >= count:
            return
        await asyncio.sleep(0.05)
    raise SpikeError(f"timed out waiting for {count} {kind} runs")


async def latencies(conn, target: Target, kind: str) -> list[float]:
    cur = await conn.execute(f"SELECT started_at - enqueued_at FROM {target.schema}.spike_run WHERE kind = %s", (kind,))
    return [row[0] for row in await cur.fetchall()]


async def notify_trigger(conn, target: Target, enabled: bool) -> None:
    table = f"{target.schema}.{target.settings().queue_table}"
    await conn.execute(f"ALTER TABLE {table} {'ENABLE' if enabled else 'DISABLE'} TRIGGER USER")


async def step_wakeup(conn, target: Target, workers: Workers, jobs: int, dequeue_timeout: float) -> dict:
    queries = queries_for(conn, target)
    out = {"dequeue_timeout_s": dequeue_timeout}
    for mode in ("notify", "notify_lost"):
        await conn.execute(f"TRUNCATE {target.schema}.spike_run")
        await notify_trigger(conn, target, enabled=mode == "notify")
        workers.start(f"wake-{mode}", dequeue_timeout=dequeue_timeout, work_ms=5)
        await asyncio.sleep(1.0)
        for i in range(jobs):
            await queries.enqueue("spike.work", json.dumps({"t": time.time()}).encode())
            await wait_for_runs(conn, target, "work", i + 1, timeout=dequeue_timeout * 2 + 10, finished=False)
            await asyncio.sleep(0.7 + (i % 3) * 0.6)  # idle between jobs, spread over the poll cycle
        out[mode] = summarise_ms(await latencies(conn, target, "work"))
        workers.stop_all()
    await notify_trigger(conn, target, enabled=True)
    return out


async def step_throughput(
    conn, target: Target, workers: Workers, jobs: int, worker_counts: list[int], per_worker: int, work_ms: int
) -> dict:
    queries = queries_for(conn, target)
    out = {"jobs": jobs, "work_ms": work_ms, "concurrent_per_worker": per_worker}
    for count in worker_counts:
        await conn.execute(f"TRUNCATE {target.schema}.spike_run")
        for k in range(count):
            workers.start(f"tp{count}-{k}", batch=per_worker, max_concurrent=per_worker, work_ms=work_ms)
        started = time.perf_counter()
        payloads = [json.dumps({"t": time.time()}).encode() for _ in range(jobs)]
        await queries.enqueue(["spike.work"] * jobs, payloads, [0] * jobs)
        await wait_for_runs(conn, target, "work", jobs, timeout=600)
        elapsed = time.perf_counter() - started
        cur = await conn.execute(
            f"SELECT worker, count(*) FROM {target.schema}.spike_run GROUP BY worker ORDER BY worker"
        )
        per = {row[0]: row[1] for row in await cur.fetchall()}
        cur = await conn.execute(
            f"SELECT count(*) FROM (SELECT job_id FROM {target.schema}.spike_run GROUP BY job_id HAVING count(*) > 1) d"
        )
        twice = (await cur.fetchone())[0]
        ideal = jobs * work_ms / 1000 / (count * per_worker)
        out[f"workers_{count}"] = {
            "elapsed_s": round(elapsed, 2),
            "jobs_per_s": round(jobs / elapsed, 1),
            "ideal_s": round(ideal, 2),
            "queue_wait": summarise_ms(await latencies(conn, target, "work")),
            "jobs_per_worker": per,
            "jobs_run_twice": twice,
        }
        workers.stop_all()
    return out


async def step_heartbeat(conn, target: Target, workers: Workers, heartbeat: float, slow_s: float) -> dict:
    queries = queries_for(conn, target)
    await conn.execute(f"TRUNCATE {target.schema}.spike_run")
    first = workers.start("hb-killed", heartbeat=heartbeat, slow_s=slow_s)
    job_id = (await queries.enqueue("spike.slow", json.dumps({"t": time.time()}).encode()))[0]
    await wait_for_runs(conn, target, "slow", 1, timeout=30, finished=False)
    first.send_signal(signal.SIGKILL)
    first.wait(timeout=10)
    killed_at = time.time()
    workers.start("hb-rescuer", heartbeat=heartbeat, slow_s=slow_s, dequeue_timeout=heartbeat)
    await wait_for_runs(conn, target, "slow", 2, timeout=heartbeat * 4 + 30, finished=False)
    cur = await conn.execute(
        f"SELECT worker, started_at, finished_at FROM {target.schema}.spike_run WHERE job_id = %s ORDER BY started_at",
        (int(job_id),),
    )
    rows = await cur.fetchall()
    rerun_after = rows[-1][1] - killed_at if len(rows) > 1 else None
    await wait_for_runs(conn, target, "slow", 1, timeout=slow_s + 30)
    workers.stop_all()
    return {
        "heartbeat_timeout_s": heartbeat,
        "runs_of_the_job": len(rows),
        "rerun_by": rows[-1][0] if rows else None,
        "rerun_after_kill_s": round(rerun_after, 2) if rerun_after is not None else None,
        "first_run_finished": rows[0][2] is not None if rows else None,
    }


async def run_all(args: argparse.Namespace) -> dict:
    import pgqueuer

    target = Target(plain_dsn(args.dsn), spike_schema(args.schema), identifier(args.prefix), args.label)
    conn = await connect(target)
    cur = await conn.execute("SELECT current_setting('server_version')")
    server = (await cur.fetchone())[0]
    workers = Workers(target)
    report: dict = {
        "label": target.label,
        "pgqueuer": pgqueuer.__version__,
        "postgres": server,
        "schema": target.schema,
        "prefix": target.prefix,
    }
    try:
        await prepare(conn, target)
        report["upgrade"] = await step_upgrade(target)
        await run_table(conn, target)
        report["atomic"] = await step_atomic(conn, target)
        report["dedupe"] = await step_dedupe(conn, target)
        report["wakeup"] = await step_wakeup(conn, target, workers, args.wakeup_jobs, args.dequeue_timeout)
        report["throughput"] = await step_throughput(
            conn, target, workers, args.jobs, [1, 3], args.per_worker, args.work_ms
        )
        report["heartbeat"] = await step_heartbeat(conn, target, workers, args.heartbeat, args.slow_s)
    finally:
        workers.stop_all()
        workers.remove_logs()
        if not args.keep:
            await conn.execute(f"DROP SCHEMA IF EXISTS {target.schema} CASCADE")
        await conn.close()
    return report


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True)
    every = sub.add_parser("all", help="run every step and print the JSON report")
    every.add_argument(
        "--dsn", default=os.environ.get("PGQUEUER_DSN") or os.environ.get("LIGHTHOUSE_TEST_PG_URL") or LOCAL_DSN
    )
    every.add_argument("--label", default="local")
    every.add_argument("--schema", default="lighthouse_ops_spike")
    every.add_argument("--prefix", default="lh_")
    every.add_argument("--jobs", type=int, default=300)
    every.add_argument("--work-ms", type=int, default=50)
    every.add_argument("--per-worker", type=int, default=4)
    every.add_argument("--wakeup-jobs", type=int, default=12)
    every.add_argument("--dequeue-timeout", type=float, default=10.0)
    every.add_argument("--heartbeat", type=float, default=6.0)
    every.add_argument("--slow-s", type=float, default=12.0)
    every.add_argument("--keep", action="store_true", help="keep the schema for inspection")
    work = sub.add_parser("worker", help="internal: one worker process")
    work.add_argument("--name", required=True)
    work.add_argument("--schema", required=True)
    work.add_argument("--prefix", required=True)
    work.add_argument("--dequeue-timeout", type=float, default=30)
    work.add_argument("--heartbeat", type=float, default=30)
    work.add_argument("--batch", type=int, default=4)
    work.add_argument("--max-concurrent", type=int, default=4)
    work.add_argument("--work-ms", type=int, default=50)
    work.add_argument("--slow-s", type=float, default=15)
    return p


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    if args.command == "worker":
        asyncio.run(worker_main(args))
        return 0
    report = asyncio.run(run_all(args))
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
