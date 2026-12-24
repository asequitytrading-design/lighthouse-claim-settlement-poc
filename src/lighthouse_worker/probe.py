"""A self-test of the worker where it runs (spec-async-jobs Q3b): ``python -m lighthouse_worker.probe``.

Enqueues no-op jobs of kind ``worker.probe`` on the profile's real store and runs them with the real engine in this
process, then reports from the job rows' own timestamps (one clock, the database's):
- **wake-up**: jobs enqueued one at a time, each after a pause longer than ``worker.dequeue_timeout``, so the worker
  is idle when it arrives. A start well before the next poll means NOTIFY reached the worker (``notify: true``);
  starts spread over the poll interval mean it did not (a transaction pooler drops NOTIFY; ADR-048) and polling
  carried the jobs;
- **throughput**: ``N`` jobs at once, jobs per second from the first enqueue to the last finish.

Probe jobs carry no person and no organization (system jobs, like schedules), so nobody's Activity lists them. Used
to test hosting on Databricks (a serverless job beside Lakebase, ``resources/optional/worker.yml``) and on AWS.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import statistics
import time
from dataclasses import replace
from typing import Any

from pydantic import BaseModel

from lighthouse_poc.config import load_profile
from lighthouse_poc.jobs import JobKind, JobKindRegistry, OpenJobAccess, Requester, build_job_service
from lighthouse_poc.logging_config import configure_logging, get_logger

LOG = get_logger("lighthouse_poc.worker")
KIND = "worker.probe"
REPORT_MARK = "WORKER_PROBE_REPORT "
WORK_SECONDS = 0.05


class Ping(BaseModel):
    n: int = 0


def ping(ctx, request: Ping) -> dict:
    time.sleep(WORK_SECONDS)
    return {"n": request.n}


PROBE = JobKind(KIND, Ping, permission="job.view", handler=ping, result_kind="small", timeout_seconds=60)


def _ms(seconds: float) -> float:
    return round(seconds * 1000, 1)


def _spread(values: list[float]) -> dict[str, float]:
    if not values:
        return {}
    ordered = sorted(values)
    return {
        "p50_ms": _ms(statistics.median(ordered)),
        "p95_ms": _ms(ordered[min(len(ordered) - 1, int(round(0.95 * (len(ordered) - 1))))]),
        "max_ms": _ms(ordered[-1]),
    }


async def run_probe(profile: Any, *, burst: int, spaced: int, logger: logging.Logger) -> dict[str, Any]:
    from .main import build_worker

    kinds = JobKindRegistry((PROBE,))
    service = build_job_service(profile, access=OpenJobAccess(), kinds=kinds, logger=logger)
    worker = build_worker(profile, service=service, kinds=kinds, logger=logger)
    worker.engine.config = replace(profile.worker, idle_stop=0.0)  # stays up between the spaced jobs
    poll = profile.worker.dequeue_timeout
    stop = asyncio.Event()
    engine = asyncio.create_task(worker.engine.run(stop))
    started = time.monotonic()
    while not worker.metrics.polling and time.monotonic() - started < 120:
        await asyncio.sleep(0.2)
    await asyncio.sleep(2.0)  # the listener is up once the loop polls; give it a moment

    async def enqueue(n: int) -> str:
        return (await asyncio.to_thread(service.enqueue, Requester(None, None), KIND, {"n": n})).job.job_id

    async def until_done(ids: list[str], limit: float) -> None:
        deadline = time.monotonic() + limit
        while time.monotonic() < deadline:
            jobs = await asyncio.gather(*(asyncio.to_thread(service.peek, i) for i in ids))
            if all(j is not None and not j.status.open for j in jobs):
                return
            await asyncio.sleep(0.25)

    spaced_ids: list[str] = []
    for n in range(spaced):
        await asyncio.sleep(poll + 1.0)  # idle: the worker has just polled and waits for the next poll or a NOTIFY
        spaced_ids.append(await enqueue(n))
        await until_done(spaced_ids[-1:], poll * 3 + 30)
    burst_ids = [await enqueue(10_000 + n) for n in range(burst)]
    await until_done(burst_ids, 120 + burst * 2)
    stop.set()
    await engine
    rows = {i: service.peek(i) for i in spaced_ids + burst_ids}
    done = [j for j in rows.values() if j is not None and j.status.value == "succeeded"]
    waits = [(rows[i].started_at - rows[i].queued_at).total_seconds() for i in spaced_ids if rows[i].started_at]
    report: dict[str, Any] = {
        "store": profile.ops_store.kind,
        "dequeue_timeout_s": poll,
        "jobs": len(rows),
        "succeeded": len(done),
        "wake_up": _spread(waits),
        "notify": None if profile.ops_store.kind == "none" else bool(waits) and max(waits) < poll * 0.5,
    }
    if burst_ids:
        first = min(rows[i].queued_at for i in burst_ids)
        last = max(rows[i].finished_at for i in burst_ids if rows[i].finished_at) if done else first
        seconds = max((last - first).total_seconds(), 1e-6)
        report["throughput_jobs_s"] = round(len(burst_ids) / seconds, 1)
        report["burst_seconds"] = round(seconds, 2)
    flat = {k: v for k, v in report.items() if k != "wake_up"}
    flat.update({f"wake_up_{k}": v for k, v in report["wake_up"].items()})
    logger.info("worker probe", extra={"kpi_name": "worker_probe", **flat})
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m lighthouse_worker.probe", description=__doc__.splitlines()[0])
    parser.add_argument("--profile", help="profile name (default: LIGHTHOUSE_PROFILE)")
    parser.add_argument("--spaced", type=int, default=5, help="jobs enqueued one at a time on an idle worker")
    parser.add_argument("--burst", type=int, default=50, help="jobs enqueued at once")
    args = parser.parse_args(argv)
    configure_logging()
    profile = load_profile(args.profile)
    report = asyncio.run(run_probe(profile, burst=args.burst, spaced=args.spaced, logger=LOG))
    print(json.dumps(report, indent=2))  # noqa: T201 (the probe's report)
    print(REPORT_MARK + json.dumps(report, sort_keys=True), flush=True)  # noqa: T201 (one line a log reader can find)
    return 0 if report["succeeded"] == report["jobs"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
