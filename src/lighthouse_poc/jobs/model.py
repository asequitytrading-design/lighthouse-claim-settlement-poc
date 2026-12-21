"""What a background job is, as the product sees it (spec-async-jobs QD-3): our ``job`` and ``job_event`` rows.

PgQueuer is the engine behind the ``JobQueue`` port; nothing here knows it. A job carries the person and the
organization that asked (QD-5); its payload travels with the queue entry, never in these rows (no prompt text).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any


class JobStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"

    @property
    def open(self) -> bool:
        return self in (JobStatus.QUEUED, JobStatus.RUNNING)


OPEN_STATUSES = (JobStatus.QUEUED, JobStatus.RUNNING)


@dataclass(frozen=True)
class Requester:
    """Who asked for a job: the person and the organization they acted in. ``None`` for a system job."""

    principal_id: str | None
    org_id: str | None


@dataclass(frozen=True)
class JobViewer:
    """Whose jobs a person may see: their own, or their organization's with ``job.view.all`` (QD-5)."""

    principal_id: str | None
    org_id: str | None
    sees_org: bool = False


@dataclass(frozen=True)
class Job:
    job_id: str
    kind: str
    status: JobStatus = JobStatus.QUEUED
    payload_version: int = 1
    org_id: str | None = None
    principal_id: str | None = None
    resource_type: str | None = None
    resource_id: str | None = None
    progress: float | None = None
    message: str | None = None
    attempts: int = 0
    notice_code: str | None = None
    result_ref: str | None = None
    result: dict[str, Any] | None = None
    dedupe_key: str | None = None
    queue_job_id: int | None = None
    cancel_requested: bool = False
    queued_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    updated_at: datetime | None = None

    def as_dict(self) -> dict[str, Any]:
        """For the API (Q4): no dedupe key or queue id (the engine's business), timestamps as ISO text."""

        def iso(value: datetime | None) -> str | None:
            return value.isoformat() if value else None

        return {
            "job_id": self.job_id,
            "kind": self.kind,
            "status": self.status.value,
            "org_id": self.org_id,
            "principal_id": self.principal_id,
            "resource_type": self.resource_type,
            "resource_id": self.resource_id,
            "progress": self.progress,
            "message": self.message,
            "attempts": self.attempts,
            "notice_code": self.notice_code,
            "result_ref": self.result_ref,
            "result": self.result,
            "cancel_requested": self.cancel_requested,
            "queued_at": iso(self.queued_at),
            "started_at": iso(self.started_at),
            "finished_at": iso(self.finished_at),
            "updated_at": iso(self.updated_at),
        }


@dataclass(frozen=True)
class JobEvent:
    job_id: str
    seq: int
    kind: str  # queued | started | progress | succeeded | failed | cancel_requested | cancelled
    at: datetime | None = None
    progress: float | None = None
    message: str | None = None


@dataclass(frozen=True)
class JobPage:
    items: list[Job] = field(default_factory=list)
    total: int = 0
    limit: int = 10
    offset: int = 0


@dataclass(frozen=True)
class Enqueued:
    """The job a request led to; ``created`` is False when the same request already had one (dedupe, QD-4)."""

    job: Job
    created: bool


@dataclass(frozen=True)
class Admission:
    """Whether a queued job may start now under the fair-use limits (QD-6), and how many wait before it."""

    start: bool
    reason: str = ""
    ahead: int = 0
