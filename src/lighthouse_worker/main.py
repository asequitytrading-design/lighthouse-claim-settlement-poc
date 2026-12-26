"""Start the worker (spec-async-jobs Q3, QD-8).

- ``python -m lighthouse_worker [--profile NAME]``: the worker service (mode ``service``): runs until SIGTERM or
  SIGINT, with ``/health`` and ``/metrics`` on ``worker.health_port``.
- ``pgq run lighthouse_worker.main:factory``: PgQueuer's own runner with our entrypoints (same handlers and checks).
- ``build_embedded(profile, service)``: the embedded worker for a process that serves the API (QD-8).

The job kinds come from ``lighthouse_poc.jobs.REGISTRY``; the modules that own the work register them on import
(``KIND_MODULES`` below lists those modules; Q6-Q11 add them). ``pgq run`` opens one connection and does not
reconnect: it is the simple path; ``python -m lighthouse_worker`` is the one that recovers from a dropped connection.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import logging
import signal
from dataclasses import dataclass, replace

from lighthouse_poc.config import Profile, load_profile
from lighthouse_poc.jobs import (
    REGISTRY,
    SCHEDULES,
    InMemoryJobQueue,
    JobKindRegistry,
    JobService,
    ScheduleRegistry,
    build_job_access,
    build_job_service,
    build_schedule_store,
)
from lighthouse_poc.logging_config import configure_logging, get_logger
from lighthouse_poc.platform.live import live_profile
from lighthouse_poc.platform.ops_store import OpsStore

from .embedded import EmbeddedWorker
from .engines import Engine, MemoryEngine, PgQueuerEngine
from .health import serve_health
from .metrics import WorkerMetrics
from .runner import JobRunner
from .scheduler import Scheduler
from lighthouse_poc import telemetry

LOG = get_logger("lighthouse_poc.worker")
KIND_MODULES: tuple[str, ...] = (
    "lighthouse_poc.platform.ops_jobs",
    "lighthouse_poc.eval_jobs",
    "lighthouse_poc.playground_jobs",
    "lighthouse_poc.studio_jobs",
    "lighthouse_poc.dataset_jobs",
    "lighthouse_poc.chat_jobs",
    "lighthouse_poc.assessment_jobs",
)  # modules that register kinds and schedules


@dataclass
class Worker:
    profile: Profile
    service: JobService
    engine: Engine
    metrics: WorkerMetrics


def load_kinds(modules: tuple[str, ...] = KIND_MODULES) -> JobKindRegistry:
    for name in modules:
        importlib.import_module(name)
    return REGISTRY


def build_worker(
    profile: Profile,
    *,
    service: JobService | None = None,
    kinds: JobKindRegistry | None = None,
    schedules: ScheduleRegistry | None = None,
    logger: logging.Logger = LOG,
) -> Worker:
    """The engine for this profile: PgQueuer on the operational store, or the service's in-memory queue (QD-9)."""
    kinds = kinds or load_kinds()
    service = service or build_job_service(
        profile, access=build_job_access(profile, logger), kinds=kinds, logger=logger
    )
    metrics = WorkerMetrics()
    config = worker_config(profile, service)
    runner = JobRunner(
        service,
        kinds,
        logger=logger,
        metrics=metrics,
        hold_delay=config.dequeue_timeout,
        cancel_check=config.cancel_check,
        profile=profile,
    )
    ops = OpsStore.configured(profile.ops_store)
    if ops is not None:
        engine: Engine = PgQueuerEngine(ops, kinds, runner, config, metrics, logger)
    elif isinstance(service.queue, InMemoryJobQueue):
        engine = MemoryEngine(service.queue, runner, config, metrics, logger)
    else:
        raise TypeError("no operational store and no in-memory queue: nothing for the worker to read")
    if config.schedules:  # off for a worker that must only run jobs (scripts/jobs_acceptance.py, Q14 review)
        engine.scheduler = Scheduler(
            profile, schedules or SCHEDULES, build_schedule_store(profile), logger=logger, metrics=metrics
        )
    return Worker(profile, service, engine, metrics)


def build_embedded(profile: Profile, service: JobService, *, kinds: JobKindRegistry | None = None) -> EmbeddedWorker:
    """The embedded worker for a process that also serves the API; it wakes on every enqueue of ``service``."""
    worker = build_worker(profile, service=service, kinds=kinds)
    return EmbeddedWorker(worker.engine).attach(service.on_enqueued)


async def serve(worker: Worker, stop: asyncio.Event) -> str:
    """The service mode: the run loop never stops for idleness, plus /health and /metrics."""
    config = worker.profile.worker
    server = None
    if config.health_port:
        server = await serve_health(
            config.health_port,
            worker.metrics,
            lambda: {
                "mode": "service",
                "store": worker.profile.ops_store.kind,
                "kinds": len(worker.service.kinds.names()),
                "schedules": worker.engine.scheduler.active() if worker.engine.scheduler else [],
            },
            host=config.health_host,
            queued=lambda: queued_by_kind(worker.service),
        )
    try:
        return await worker.engine.run(stop)
    finally:
        if server is not None:
            server.close()
            await server.wait_closed()


def queued_by_kind(service: JobService) -> dict[str, int]:
    """Jobs waiting in the queue by kind, every worker's (Q14's gauge). Every registered kind has a value, 0 included:
    an empty queue reads 0, never "no data" (which is what an unreachable store gives). It also counts jobs that fair
    use holds back (``per_person``, ``per_org``): another worker does not start those sooner."""
    from lighthouse_poc.jobs.model import JobStatus

    with service.store.transaction() as tx:
        return {name: tx.count(name, [JobStatus.QUEUED]) for name in service.kinds.names()}


def use_mlflow(profile: Profile) -> None:
    """The tracking and registry servers of the profile, as the app sets them (handlers such as ``release.record``
    read runs and write assessments), and the prompt index of the process (PF12)."""
    import mlflow

    if profile.tracking_uri:
        mlflow.set_tracking_uri(profile.tracking_uri)
    if profile.registry_uri:
        mlflow.set_registry_uri(profile.registry_uri)
    from lighthouse_poc.prompt_index.runtime import install_for

    install_for(profile, LOG)  # a job that changes a prompt keeps the index right (PF12)


def worker_config(profile: Profile, service) -> object:
    """The profile's worker settings with the size saved in the app (X-68, ADR-051): read once, when the worker starts
    (the limits are read in the background otherwise, so the first read is asked for here)."""
    source = getattr(service.fair_use, "source", None)
    if source is not None:
        source.refresh()  # a store that does not answer leaves the profile's size (logged by the reader)
    size = service.fair_use.max_concurrent(profile.worker.max_concurrent)
    if size != profile.worker.max_concurrent:
        LOG.info("worker size from the app", extra={"kpi_name": "worker_max_concurrent", "kpi_value": size})
    return replace(profile.worker, max_concurrent=size)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m lighthouse_worker", description="Run background jobs.")
    parser.add_argument("--profile", help="profile name (default: LIGHTHOUSE_PROFILE)")
    args = parser.parse_args(argv)
    configure_logging(queued=True, service="lighthouse-worker")
    telemetry.instrument_mlflow()
    profile = live_profile(load_profile(args.profile), LOG)  # models and the Kong connection saved in the app
    use_mlflow(profile)
    if profile.worker.mode == "off":
        LOG.info("worker mode off in this profile: nothing to run")
        return 0
    worker = build_worker(profile)
    worker.engine.config = replace(worker.engine.config, idle_stop=0.0)  # the service never stops for idleness

    async def run() -> str:
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            try:
                loop.add_signal_handler(sig, stop.set)
            except (
                RuntimeError,
                ValueError,
            ):  # not the main thread (scripts/worker.py on Databricks): the run stops it
                break
        LOG.info(
            "worker started",
            extra={"mode": "service", "store": profile.ops_store.kind, "kinds": worker.service.kinds.names()},
        )
        return await serve(worker, stop)

    ended = asyncio.run(run())
    LOG.info("worker stopped", extra={"reason": ended})
    return 0


async def factory():
    """For ``pgq run lighthouse_worker.main:factory``: PgQueuer with our entrypoints on the profile's store. PgQueuer
    runs the loop here, so the schedules do not run (use ``python -m lighthouse_worker`` for those)."""
    profile = live_profile(load_profile(), LOG)  # as main(): models and the Kong connection saved in the app
    use_mlflow(profile)  # release.record reads the run from the profile's tracking server
    worker = build_worker(profile)
    if not isinstance(worker.engine, PgQueuerEngine):
        raise SystemExit("pgq run needs ops_store.kind postgres or lakebase in the profile")
    return worker.engine.build(await worker.engine.ops.connect_async())
