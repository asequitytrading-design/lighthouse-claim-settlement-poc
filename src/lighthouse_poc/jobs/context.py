"""What a job handler gets (spec-async-jobs Q3): the contract between the modules that own the work and the worker.

A handler is ``handler(ctx: JobContext, payload) -> dict | JobResult | None``, sync or async, registered on its
``JobKind``. It reports progress with counts and stages (never prompt or response text), checks ``ctx.cancelled`` at
safe points (or calls ``ctx.raise_if_cancelled()``; async handlers report with ``await ctx.aprogress(...)``), and is idempotent: a job picked again after a lost worker runs
the handler once more. Model calls inside it carry the job's organization and person (the worker sets the usage scope).
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any, Callable

from pydantic import BaseModel

from ..logging_config import get_logger
from .errors import JobError
from .model import Job, Requester


class JobCancelRequested(JobError):
    """Raised inside a handler at a safe point once someone asked the job to stop."""


class WorkerStopping(JobError):
    """Raised inside a handler that stopped its work because the worker is shutting down (``ctx.stopping``): the job is
    not ended; it is handed to the next worker like any job of a worker that stops (Q6 review)."""


@dataclass(frozen=True)
class JobResult:
    """A handler's result: a small JSON value (``result_kind: small``) and/or a reference such as a run ID."""

    result: dict[str, Any] | None = None
    ref: str | None = None


@dataclass
class JobContext:
    job: Job
    payload: BaseModel
    attempt: int
    _progress: Callable[[float | None, str | None], None]
    _cancelled: Callable[[], bool]
    profile: Any = None  # the worker's profile (Q10): handlers that need settings or stores read them here
    logger: logging.Logger = field(default_factory=lambda: get_logger("lighthouse_poc.worker"))
    # Enqueue another job as the person who asked for this one, on the service running it (Q6: an evaluation's traces).
    _follow_up: Callable[[str, dict[str, Any]], str] | None = None
    # The state of a job this one started (a follow-up) and a request to stop it; None where no queue is at hand (MM10).
    _job_state: Callable[[str], Job | None] | None = None
    _cancel_job: Callable[[str], None] | None = None
    # True once the worker is shutting down: a handler that started a child process stops it (Q6 review).
    _stopping: Callable[[], bool] = lambda: False

    @property
    def requester(self) -> Requester:
        return Requester(self.job.principal_id, self.job.org_id)

    def progress(self, fraction: float | None, message: str | None = None) -> None:
        """Record progress (one database round trip). From an async handler use ``await ctx.aprogress(...)``:
        this call would block the event loop that sends the queue's heartbeats."""
        self._progress(fraction, message)

    async def aprogress(self, fraction: float | None, message: str | None = None) -> None:
        """``progress`` for async handlers: runs in a thread, never on the event loop."""
        await asyncio.to_thread(self._progress, fraction, message)

    @property
    def cancelled(self) -> bool:
        return self._cancelled()

    @property
    def stopping(self) -> bool:
        return self._stopping()

    def follow_up(self, kind: str, payload: dict[str, Any]) -> str | None:
        """Start a job of ``kind`` as the person who asked for this one; its ID, or None where no queue is at hand.
        A sync handler may call it; an async one runs it in a thread (it is one database transaction)."""
        return self._follow_up(kind, payload) if self._follow_up else None

    def job_state(self, job_id: str) -> Job | None:
        """A job this one started, as the person who asked for it; None when it cannot be read."""
        return self._job_state(job_id) if self._job_state else None

    def cancel_job(self, job_id: str) -> None:
        """Ask a job this one started to stop; one that has finished is left alone."""
        if self._cancel_job:
            self._cancel_job(job_id)

    def raise_if_cancelled(self) -> None:
        if self._cancelled():
            raise JobCancelRequested(f"job {self.job.job_id} was asked to stop")
