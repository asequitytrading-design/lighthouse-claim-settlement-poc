#!/usr/bin/env python3
"""Acceptance numbers for the background jobs (item Q14, docs/spec-async-jobs.md): workers, fairness, lost jobs.

    python3 scripts/jobs_acceptance.py                          # every scenario on the local stack
    python3 scripts/jobs_acceptance.py --scenario scaling --json out.json
    python3 scripts/jobs_acceptance.py --profile local-postgres --jobs 50 --ms 2000

Scenarios (each starts its own worker processes, ``python -m lighthouse_worker``, and stops them at the end):

- ``scaling``: 50 queued *worker checks* (``platform.probe``: a wait of known length, no model or store work) run by
  one worker, then by three. Reports jobs per minute, the wait from queued to started (p50/p95) and how many each
  worker ran.
- ``fairness``: one person queues most of the jobs, a second person queues a few after them. With fair use
  (``per_person``) the second person's jobs start before the first person's queue has drained. Reports both people's
  waits.
- ``worker-kill``: three workers; one is killed (SIGKILL) while it runs jobs. Its jobs are picked again after the
  heartbeat timeout. Reports jobs lost (target 0) and how long the recovery took.
- ``restart``: the API with its embedded worker is stopped (SIGTERM) while it runs jobs and started again. Reports
  jobs lost (target 0).

Needs a profile with ``ops_store`` postgres or lakebase (the job queue must outlive a process). Each run works in an
operational schema of its own (``lh_q14_<random>``: created and migrated at the start, dropped at the end), so its
workers never see another person's jobs and nobody else's workers see its checks, even on a shared store (Q14
review: a bench worker with a short heartbeat timeout took a live worker's running job). Its workers and the API it
restarts run no schedules (``worker.schedules: false``): a new schema would make every schedule due at once, and some
reach shared systems (the gateway check, the usage collection). The login needs ``CREATE`` on the database.
The jobs are queued as two people of the access store who may run the setup check (``doctor.run``), in two
organizations where there are two; the access store is only read. Prints a table and, with ``--json``, writes the
numbers. Nothing here reads or writes a person's data; the worker checks' results hold only the wait and the
worker's name.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import secrets
import signal
import socket
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.request
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

KIND = "platform.probe"
ENDED = {"succeeded", "failed", "cancelled"}
RUN_SCHEMA_PREFIX = "lh_q14_"  # the only schemas this script creates and drops
LOG = logging.getLogger("jobs_acceptance")


@dataclass
class Run:
    scenario: str
    workers: int
    jobs: int
    ms: int
    seconds: float = 0.0
    per_minute: float = 0.0
    wait_p50: float = 0.0
    wait_p95: float = 0.0
    by_worker: dict[str, int] = field(default_factory=dict)
    statuses: dict[str, int] = field(default_factory=dict)
    lost: int = 0
    notes: dict = field(default_factory=dict)


# ------------------------------------------------------------------ setup
def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def write_profile(folder: Path, base: str, name: str, extra: dict) -> Path:
    """A profile that extends ``base`` (found in config/profiles) with this run's worker and fair-use settings."""
    import yaml

    path = folder / f"{name}.yaml"
    path.write_text(yaml.safe_dump({"extends": base, **extra}), encoding="utf-8")
    return path


def settings(
    per_person: int, health_port: int, heartbeat: float, max_concurrent: int, queued: int, *, schema: str
) -> dict:
    """The run's settings over the base profile: its own operational schema, no schedules, its limits."""
    if not schema.startswith(RUN_SCHEMA_PREFIX):
        raise ValueError(f"not a run schema: {schema}")  # never the shared queue
    return {
        "ops_store": {"schema": schema},
        "worker": {
            "schedules": False,
            "mode": "service",
            "health_port": health_port,
            "heartbeat_timeout": heartbeat,
            "max_concurrent": max_concurrent,
            "dequeue_timeout": 1.0,
        },
        "jobs": {"queued_per_person": queued, "kinds": {KIND: {"per_person": per_person, "per_org": 1000}}},
    }


@contextmanager
def run_schema(base: str):
    """A new operational schema for this run, migrated to head (our tables and PgQueuer's); dropped at the end."""
    from dataclasses import replace

    from lighthouse_poc.config import load_profile
    from lighthouse_poc.platform.ops_store import OpsMigrator, OpsStore

    config = load_profile(base).ops_store
    if config.kind not in {"postgres", "lakebase"}:
        raise SystemExit(f"profile {base}: ops_store must be postgres or lakebase (it is {config.kind})")
    store = OpsStore(replace(config, schema=RUN_SCHEMA_PREFIX + secrets.token_hex(4)))
    try:
        OpsMigrator(store, LOG).upgrade()
        yield store.schema
    finally:
        drop_schema(store)


def drop_schema(store) -> None:
    """Drop the run's schema with everything in it; refuses any schema this script did not name."""
    if not store.schema.startswith(RUN_SCHEMA_PREFIX):
        raise ValueError(f"refusing to drop {store.schema}: not a run schema")
    with store.connect() as connection:
        connection.execute(f"DROP SCHEMA IF EXISTS {store.schema} CASCADE")


@contextmanager
def workers(
    count: int,
    folder: Path,
    base: str,
    *,
    schema: str,
    per_person: int,
    heartbeat: float,
    max_concurrent: int,
    queued: int,
):
    """``count`` worker services, each with its own /health port; stopped (SIGTERM, then SIGKILL) at the end."""
    procs: list[tuple[subprocess.Popen, int]] = []
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    try:
        for i in range(count):
            port = free_port()
            profile = write_profile(
                folder,
                base,
                f"q14-worker-{i}",
                settings(per_person, port, heartbeat, max_concurrent, queued, schema=schema),
            )
            log = open(folder / f"worker-{i}.log", "w")  # noqa: SIM115 - closed with the process
            proc = subprocess.Popen(
                [sys.executable, "-m", "lighthouse_worker", "--profile", str(profile)],
                cwd=ROOT,
                env=env,
                stdout=log,
                stderr=subprocess.STDOUT,
            )
            procs.append((proc, port))
        for proc, port in procs:
            wait_healthy(port, proc)
        yield procs
    finally:
        for proc, _ in procs:
            if proc.poll() is None:
                proc.send_signal(signal.SIGTERM)
        for proc, _ in procs:
            try:
                proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                proc.kill()


def wait_healthy(port: int, proc: subprocess.Popen, timeout: float = 90) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if proc.poll() is not None:
            raise SystemExit(f"a worker stopped at start (exit {proc.returncode}); see its log in the run folder")
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2) as r:
                if json.loads(r.read()).get("polling"):
                    return
        except OSError:
            pass
        time.sleep(0.5)
    raise SystemExit(f"a worker did not answer on /health within {timeout:.0f} s")


class Bench:
    """Queues worker checks as two people and reads the jobs back from the store."""

    def __init__(self, profile_name: str):
        self.all_ids: list[str] = []
        from lighthouse_poc.config import load_profile
        from lighthouse_poc.jobs import build_job_access, build_job_service
        from lighthouse_poc.platform import ops_jobs  # noqa: F401 - registers platform.probe

        self.profile = load_profile(profile_name)
        self.schema = self.profile.ops_store.schema
        if self.profile.ops_store.kind not in {"postgres", "lakebase"}:
            raise SystemExit(
                f"profile {profile_name}: ops_store must be postgres or lakebase (it is {self.profile.ops_store.kind})"
            )
        logger = LOG
        self.access = build_job_access(self.profile, logger)
        self.service = build_job_service(self.profile, access=self.access, logger=logger)
        self.people = self._two_people()

    def _two_people(self):
        """Two people who may run the setup check, from two organizations where possible."""
        from lighthouse_poc.access.runtime import AccessRuntime
        from lighthouse_poc.jobs.model import Requester
        from lighthouse_poc.platform.runtime import platform_sql

        runtime = AccessRuntime.build(
            self.profile, lambda: platform_sql(self.profile, logging.getLogger("q14")), logging.getLogger("q14")
        )
        store = runtime.store
        if store is None:
            raise SystemExit("access control is off in this profile: the bench needs people from the access store")
        found: list[Requester] = []
        orgs, _ = store.list_orgs(limit=50)
        for org in orgs:
            if not org.active:
                continue
            members, _ = store.members(org.org_id, limit=100)
            for m in members:
                pid = m.get("principal_id")
                if not pid:
                    continue
                who = Requester(principal_id=pid, org_id=org.org_id)
                if self.access.allows(who, "doctor.run") and all(r.principal_id != pid for r in found):
                    found.append(who)
                    break  # one person per organization first
            if len(found) == 2:
                return found
        if len(found) < 2:
            raise SystemExit("the access store needs two people who may run the setup check (doctor.run)")
        return found

    def queue(self, who, count: int, ms: int) -> list[str]:
        ids = []
        for _ in range(count):
            ids.append(self.service.enqueue(who, KIND, {"ms": ms}).job.job_id)
            self.all_ids.append(ids[-1])
        return ids

    def jobs(self, ids: list[str]) -> list:
        with self.service.store.transaction() as tx:
            return [tx.get(i) for i in ids]

    def wait_ended(self, ids: list[str], timeout: float) -> list:
        end = time.monotonic() + timeout
        while True:
            rows = self.jobs(ids)
            if all(j is not None and j.status.value in ENDED for j in rows) or time.monotonic() > end:
                return rows
            time.sleep(0.5)

    def cancel_leftovers(self, ids: list[str]) -> None:
        """Jobs this run queued that did not end (a failed run): cancelled as the person who queued each one, so no
        worker takes them while the schema is still there. A cancel that fails is logged; the report counts the job
        as lost."""
        from lighthouse_poc.jobs.model import Requester

        for job in self.jobs(ids):
            if job is not None and job.status.value not in ENDED:
                try:
                    self.service.cancel(Requester(principal_id=job.principal_id, org_id=job.org_id), job.job_id)
                except Exception as exc:  # noqa: BLE001 - clean-up goes on with the next job
                    LOG.warning(
                        "leftover job not cancelled", extra={"job_id": job.job_id, "error_type": type(exc).__name__}
                    )


def summarise(run: Run, rows: list, started_at: float) -> Run:
    ends = [j.finished_at.timestamp() for j in rows if j and j.finished_at]
    waits = [(j.started_at - j.queued_at).total_seconds() for j in rows if j and j.started_at]
    run.seconds = round(max(ends) - started_at, 2) if ends else 0.0
    run.per_minute = round(len(ends) / run.seconds * 60, 1) if run.seconds else 0.0
    if waits:
        waits.sort()
        run.wait_p50 = round(statistics.median(waits), 2)
        run.wait_p95 = round(waits[min(len(waits) - 1, int(len(waits) * 0.95))], 2)
    for j in rows:
        status = j.status.value if j else "missing"
        run.statuses[status] = run.statuses.get(status, 0) + 1
        worker = ((j.result or {}).get("worker") if j else None) or "-"
        run.by_worker[worker] = run.by_worker.get(worker, 0) + 1
    run.lost = sum(1 for j in rows if j is None or j.status.value not in ENDED)
    return run


# ------------------------------------------------------------------ scenarios
def scaling(bench: Bench, folder: Path, base: str, jobs: int, ms: int, max_concurrent: int) -> list[Run]:
    out = []
    for count in (1, 3):
        with workers(
            count,
            folder,
            base,
            schema=bench.schema,
            per_person=jobs,
            heartbeat=30,
            max_concurrent=max_concurrent,
            queued=jobs,
        ):
            t0 = time.time()
            half = jobs // 2
            ids = bench.queue(bench.people[0], half, ms) + bench.queue(bench.people[1], jobs - half, ms)
            rows = bench.wait_ended(ids, timeout=jobs * ms / 1000 + 120)
            bench.cancel_leftovers(ids)
        out.append(summarise(Run("scaling", count, jobs, ms), rows, t0))
    return out


def fairness(bench: Bench, folder: Path, base: str, jobs: int, ms: int, max_concurrent: int) -> list[Run]:
    first, second = jobs - jobs // 5, jobs // 5
    out = []
    for per_person in (jobs, 4):  # without a per-person limit (queue order), then with fair use
        with workers(
            1,
            folder,
            base,
            schema=bench.schema,
            per_person=per_person,
            heartbeat=30,
            max_concurrent=max_concurrent,
            queued=jobs,
        ):
            t0 = time.time()
            a = bench.queue(bench.people[0], first, ms)
            b = bench.queue(bench.people[1], second, ms)
            rows = bench.wait_ended(a + b, timeout=jobs * ms / 1000 + 120)
            bench.cancel_leftovers(a + b)
        run = summarise(Run("fairness", 1, jobs, ms), rows, t0)
        wait = {
            name: round(
                statistics.median(
                    [(j.started_at - j.queued_at).total_seconds() for j in part if j and j.started_at] or [0]
                ),
                2,
            )
            for name, part in (("first_person", rows[:first]), ("second_person", rows[first:]))
        }
        run.notes = {
            "per_person": per_person,
            "first_person_jobs": first,
            "second_person_jobs": second,
            "median_wait": wait,
        }
        out.append(run)
    return out


def worker_kill(
    bench: Bench, folder: Path, base: str, jobs: int, ms: int, max_concurrent: int, heartbeat: float
) -> list[Run]:
    jobs = min(jobs, 30)
    with workers(
        3,
        folder,
        base,
        schema=bench.schema,
        per_person=jobs,
        heartbeat=heartbeat,
        max_concurrent=max_concurrent,
        queued=jobs,
    ) as procs:
        t0 = time.time()
        ids = bench.queue(bench.people[0], jobs, ms)
        time.sleep(min(ms / 1000 / 2, 2) + 1)  # the workers have taken jobs and are inside them
        victim = procs[0][0]
        victim.kill()
        killed_at = time.time()
        rows = bench.wait_ended(ids, timeout=heartbeat * 4 + jobs * ms / 1000 + 120)
        bench.cancel_leftovers(ids)
    run = summarise(Run("worker-kill", 3, jobs, ms), rows, t0)
    picked_again = [j for j in rows if j and j.attempts > 1]
    run.notes = {
        "heartbeat_timeout": heartbeat,
        "picked_again": len(picked_again),
        "recovered_after_s": round(
            max((j.finished_at.timestamp() for j in picked_again), default=killed_at) - killed_at, 1
        ),
    }
    return [run]


def restart(bench: Bench, folder: Path, base: str, jobs: int, ms: int, max_concurrent: int) -> list[Run]:
    """The API with its embedded worker, stopped while it runs jobs and started again."""
    jobs = min(jobs, 20)
    port = free_port()
    extra = settings(jobs, 0, 30, max_concurrent, jobs, schema=bench.schema)
    extra["worker"] = {**extra["worker"], "mode": "embedded", "idle_stop": 0}
    profile = write_profile(folder, base, "q14-api", extra)
    env = {
        **os.environ,
        "PYTHONPATH": str(ROOT / "src"),
        "LIGHTHOUSE_PROFILE": str(profile),
        "LIGHTHOUSE_SQLITE_PATH": str(folder / "sessions.db"),
    }
    env.pop("LIGHTHOUSE_DEV_NAMES", None)

    def start(n: int) -> subprocess.Popen:
        log = open(folder / f"api-{n}.log", "w")  # noqa: SIM115 - closed with the process
        proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "lighthouse_poc.api.app:create_app", "--factory", "--port", str(port)],
            cwd=ROOT,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        end = time.monotonic() + 120
        while time.monotonic() < end:
            if proc.poll() is not None:
                raise SystemExit(
                    f"the API stopped at start (exit {proc.returncode}); see api-{n}.log in the run folder"
                )
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=2)
                return proc
            except OSError:
                time.sleep(0.5)
        stop(proc)  # never left running behind a failed start
        raise SystemExit("the API did not start within 120 s")

    api: subprocess.Popen | None = None
    try:
        api = start(1)
        t0 = time.time()
        ids = bench.queue(bench.people[0], jobs, ms)
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline and not any(j and j.status.value == "running" for j in bench.jobs(ids)):
            time.sleep(0.3)  # the embedded worker wakes on the first job
        running_at_stop = sum(1 for j in bench.jobs(ids) if j and j.status.value == "running")
        stop(api, timeout=60)
        api = start(2)
        rows = bench.wait_ended(ids, timeout=jobs * ms / 1000 + 180)
        bench.cancel_leftovers(ids)
    finally:
        if api is not None:
            stop(api)  # on every way out: a timeout or a failed start never leaves the API running
    run = summarise(Run("restart", 1, jobs, ms), rows, t0)
    handed_back = sum(1 for i in ids if any(e.kind == "handed_back" for e in bench.service.events(bench.people[0], i)))
    run.notes = {"running_at_stop": running_at_stop, "handed_back": handed_back}
    return [run]


def stop(proc: subprocess.Popen, timeout: float = 30) -> None:
    """SIGTERM, then SIGKILL if it has not ended within ``timeout``; nothing if it has already ended."""
    if proc.poll() is None:
        proc.send_signal(signal.SIGTERM)
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=10)


SCENARIOS = ("scaling", "fairness", "worker-kill", "restart")


def table(runs: list[Run]) -> str:
    lines = [
        "| Scenario | Workers | Jobs × ms | Seconds | Jobs/min | Wait p50 / p95 s | Lost | Ran on | Notes |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in runs:
        lines.append(
            f"| {r.scenario} | {r.workers} | {r.jobs} × {r.ms} | {r.seconds} | {r.per_minute} | {r.wait_p50} / {r.wait_p95} "
            f"| {r.lost} | {len([w for w in r.by_worker if w != '-'])} worker(s) | {json.dumps(r.notes) if r.notes else ''} |"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--profile", default="local-postgres", help="a profile with a Postgres or Lakebase ops store")
    parser.add_argument("--scenario", choices=SCENARIOS, action="append", help="run only these (repeatable)")
    parser.add_argument("--jobs", type=int, default=50)
    parser.add_argument("--ms", type=int, default=2000, help="how long each worker check waits")
    parser.add_argument("--max-concurrent", type=int, default=8, help="jobs at once in one worker")
    parser.add_argument(
        "--heartbeat", type=float, default=10.0, help="worker-kill: seconds until a lost job is picked again"
    )
    parser.add_argument("--json", type=Path, help="write the numbers here")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.WARNING)
    folder = Path(tempfile.mkdtemp(prefix="q14-"))
    print(f"run folder (worker logs): {folder}", flush=True)
    runs: list[Run] = []
    with run_schema(args.profile) as schema:
        print(f"operational schema of this run: {schema} (dropped at the end)", flush=True)
        # queued as the workers count them: this run's limits, not the base profile's 20 waiting per person
        extra = settings(args.jobs, 0, 30, 8, args.jobs * 2, schema=schema)
        bench = Bench(str(write_profile(folder, args.profile, "q14-bench", extra)))
        try:
            _run(args, bench, folder, runs)
        finally:
            bench.cancel_leftovers(bench.all_ids)  # a run that stopped halfway: nothing runs on until the drop
    print(table(runs))
    if args.json:
        args.json.write_text(json.dumps([r.__dict__ for r in runs], indent=2), encoding="utf-8")
    return 1 if any(r.lost for r in runs) else 0


def _run(args, bench: Bench, folder: Path, runs: list[Run]) -> None:
    for name in args.scenario or SCENARIOS:
        print(f"running {name} ...", flush=True)
        if name == "scaling":
            runs += scaling(bench, folder, args.profile, args.jobs, args.ms, args.max_concurrent)
        elif name == "fairness":
            runs += fairness(bench, folder, args.profile, args.jobs, args.ms, args.max_concurrent)
        elif name == "worker-kill":
            runs += worker_kill(bench, folder, args.profile, args.jobs, args.ms, args.max_concurrent, args.heartbeat)
        else:
            runs += restart(bench, folder, args.profile, args.jobs, args.ms, args.max_concurrent)


if __name__ == "__main__":
    raise SystemExit(main())
