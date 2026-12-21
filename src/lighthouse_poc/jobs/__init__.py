"""Background jobs (spec-async-jobs, ADR-048): kinds, the queue port, the job store and ``JobService``.

The API and the worker meet only through this package (import contract ``api-and-worker-only-through-jobs``).
``build_job_service(profile)`` wires it from the profile: the operational store with PgQueuer when one is configured,
otherwise in memory (QD-9).
"""

from __future__ import annotations

import logging

from .access import AuthorizerJobAccess, JobAccess, OpenJobAccess
from .context import JobCancelRequested, JobContext, JobResult
from .errors import (
    JobAccessChanged,
    JobCancelled,
    JobError,
    JobFailed,
    JobLimitReached,
    JobNotCancellable,
    JobNotFound,
    JobPayloadInvalid,
    UnknownJobKind,
)
from .kinds import REGISTRY, JobKind, JobKindRegistry
from .model import Admission, Enqueued, Job, JobEvent, JobPage, JobStatus, JobViewer, Requester
from .queue import InMemoryJobQueue, JobQueue, PgQueuerJobQueue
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
    "JobCancelled",
    "JobCancelRequested",
    "JobContext",
    "JobError",
    "JobEvent",
    "JobFailed",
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
    "UnknownJobKind",
    "build_job_access",
    "build_job_service",
]


def build_job_service(
    profile, *, access: JobAccess | None = None, kinds: JobKindRegistry = REGISTRY, logger: logging.Logger | None = None
) -> JobService:
    """The service for this profile: ``ops_store`` postgres or lakebase → our tables and PgQueuer; none → memory."""
    from ..platform.ops_store import OpsStore

    jobs = profile.jobs
    fair_use = FairUse(
        per_person=jobs.per_person,
        per_org=jobs.per_org,
        queued_per_person=jobs.queued_per_person,
        kinds=dict(jobs.kinds),
    )
    ops = OpsStore.configured(profile.ops_store)
    if ops is None:
        store, queue = InMemoryJobStore(), InMemoryJobQueue()
    else:
        store, queue = PostgresJobStore(ops.connect, ops.schema), PgQueuerJobQueue(ops.schema, ops.prefix)
    return JobService(store, queue, kinds, access=access, fair_use=fair_use, logger=logger)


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
