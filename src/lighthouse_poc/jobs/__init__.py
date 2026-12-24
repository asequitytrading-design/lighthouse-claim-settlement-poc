"""Background jobs (spec-async-jobs, ADR-048): kinds, the queue port, the job store and ``JobService``.

The API and the worker meet only through this package (import contract ``api-and-worker-only-through-jobs``).
``build_job_service(profile)`` wires it from the profile: the operational store with PgQueuer when one is configured,
otherwise in memory (QD-9).
"""

from __future__ import annotations

import logging

from ..logging_config import get_logger
from .access import AuthorizerJobAccess, JobAccess, OpenJobAccess
from .context import JobCancelRequested, JobContext, JobResult, WorkerStopping
from .errors import (
    JobAccessChanged,
    JobCancelled,
    JobError,
    JobFailed,
    JobIncomplete,
    JobLimitReached,
    JobNotCancellable,
    JobNotFound,
    JobPayloadInvalid,
    UnknownJobKind,
)
from .kinds import REGISTRY, JobKind, JobKindRegistry
from .model import Admission, Enqueued, Job, JobEvent, JobPage, JobStatus, JobViewer, Requester
from .queue import InMemoryJobQueue, JobQueue, PgQueuerJobQueue
from .schedules import SCHEDULES, Schedule, ScheduleRegistry
from .service import FairUse, JobService
from .store import InMemoryJobStore, JobStore, PostgresJobStore

__all__ = [
    "Admission",
    "AuthorizerJobAccess",
    "Enqueued",
    "FairUse",
    "InMemoryJobQueue",
    "InMemoryJobStore",
    "Job",
    "JobAccess",
    "JobAccessChanged",
    "JobCancelRequested",
    "WorkerStopping",
    "JobCancelled",
    "JobContext",
    "JobError",
    "JobEvent",
    "JobFailed",
    "JobIncomplete",
    "JobKind",
    "JobKindRegistry",
    "JobLimitReached",
    "JobNotCancellable",
    "JobNotFound",
    "JobPage",
    "JobPayloadInvalid",
    "JobQueue",
    "JobResult",
    "JobService",
    "JobStatus",
    "JobStore",
    "JobViewer",
    "OpenJobAccess",
    "PgQueuerJobQueue",
    "PostgresJobStore",
    "REGISTRY",
    "Requester",
    "SCHEDULES",
    "Schedule",
    "ScheduleRegistry",
    "UnknownJobKind",
    "build_job_access",
    "build_job_service",
    "build_schedule_store",
    "start_embedded",
]


def build_job_service(
    profile, *, access: JobAccess | None = None, kinds: JobKindRegistry = REGISTRY, logger: logging.Logger | None = None
) -> JobService:
    """The service for this profile: ``ops_store`` postgres or lakebase → our tables and PgQueuer; none → memory."""
    from ..platform.job_limits import live_job_limits
    from ..platform.ops_store import OpsStore

    jobs = profile.jobs
    saved = live_job_limits(profile, logger or get_logger("lighthouse.jobs"))  # set in the app (X-68)
    fair_use = FairUse(
        per_person=jobs.per_person,
        per_org=jobs.per_org,
        queued_per_person=jobs.queued_per_person,
        kinds=dict(jobs.kinds),
        overrides=saved.overrides if saved is not None else None,
        source=saved,
    )
    ops = OpsStore.configured(profile.ops_store)
    if ops is None:
        store, queue = InMemoryJobStore(), InMemoryJobQueue()
    else:
        store, queue = PostgresJobStore(ops.connect, ops.schema), PgQueuerJobQueue(ops.schema, ops.prefix)
    return JobService(store, queue, kinds, access=access, fair_use=fair_use, logger=logger)


def build_schedule_store(profile):
    """Where schedule rounds are claimed: ``schedule_run`` on the operational store, else in this process (Q10)."""
    from ..platform.ops_store import OpsStore
    from .schedules import InMemoryScheduleStore
    from .store import PostgresScheduleStore

    ops = OpsStore.configured(profile.ops_store)
    return InMemoryScheduleStore() if ops is None else PostgresScheduleStore(ops.connect, ops.schema)


def build_job_access(profile, logger: logging.Logger) -> JobAccess:
    """The access check for processes outside the API (the worker, QD-5): the same role catalogue and store."""
    if profile.access.mode == "off":
        return OpenJobAccess()
    from ..access.runtime import AccessRuntime
    from ..platform.runtime import platform_sql

    runtime = AccessRuntime.build(profile, lambda: platform_sql(profile, logger), logger)
    store = runtime.store

    def org_active(org_id: str) -> bool:
        org = store.get_org(org_id) if store is not None else None
        return bool(org and org.active)

    return AuthorizerJobAccess(runtime.authorizer, store.get_principal if store else (lambda _pid: None), org_active)


EMBEDDED_WORKER = "lighthouse_worker.main:build_embedded"  # loaded by name: the API never imports the worker (QD-8)


def start_embedded(profile, service: JobService, logger: logging.Logger):
    """The embedded worker for a process that serves the API (``worker.mode: embedded``), or None: another mode, or
    the worker package is not installed (said once in the log; the jobs then wait for a worker service)."""
    if profile.worker.mode != "embedded":
        return None
    import importlib

    module, _, name = EMBEDDED_WORKER.partition(":")
    try:
        build = getattr(importlib.import_module(module), name)
    except ImportError as exc:
        logger.warning("embedded worker unavailable", extra={"error_type": type(exc).__name__})
        return None
    worker = build(profile, service)
    worker.wake()  # schedules run while the process is awake; the idle stop ends them (Q10)
    return worker
