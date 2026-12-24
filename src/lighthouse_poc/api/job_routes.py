"""Background jobs over HTTP (spec-async-jobs Q4, QD-5, QD-7): the routes the Activity page (Q5) reads.

    GET  /api/jobs                       mine, or the organization's with job.view.all; kind, status; server paging
    GET  /api/jobs/summary               counts by status for Activity's score cards: open, and finished since ``since``
    GET  /api/jobs/stream                live updates for the signed-in person (Server-Sent Events)
    GET  /api/jobs/{job_id}              status, progress, events, result or result link, notice, jobs ahead
    GET  /api/jobs/{job_id}/impact       what cancelling would do (ConfirmDialog, ADR-037)
    POST /api/jobs/{job_id}/cancel       cancel a queued job, or ask a running one to stop

Who sees and cancels what is decided in ``JobService`` (core), never here: another organization's job is not found;
``job.cancel`` (``:own`` for developers and reviewers) is checked against the job's owner. Failures are catalogued
notices (``job_not_found``, ``job_not_cancellable``).

``evaluations.py``'s ``/api/evals/jobs`` stay as they are until evaluations move onto the queue (Q6).
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from fastapi import FastAPI, Query, Request
from fastapi.responses import StreamingResponse

from ..jobs import JobStatus, Requester
from ..jobs.errors import (
    JobAccessChanged,
    JobLimitReached,
    JobNotCancellable,
    JobNotFound,
    JobPayloadInvalid,
    JobRequestInvalid,
)
from .auth import refusal_notice
from .errors import notice_for_code
from ..jobs.service import PAGE_SIZES
from ..jobs.feed import STREAM_SECONDS


def job_started(services: Any, started: Any) -> dict[str, Any]:
    """The ``202`` body of a route that started a job (QD-1): its ID, status and label; ``new`` is false when the
    same request was already waiting or running and its job is returned instead."""
    job = started.job
    return {
        "job_id": job.job_id,
        "status": job.status.value,
        "label": services.job_service.label(job.kind),
        "new": started.created,
    }


def requester_of(request: Request) -> Requester:
    """The signed-in person and their active organization; nobody (access off) asks as no one in no org."""
    ctx = getattr(request.state, "access", None)
    if ctx is None:
        return Requester(None, None)
    return Requester(ctx.principal.principal_id, ctx.org_id)


def _statuses(raw: str | None) -> tuple[JobStatus, ...]:
    if not raw:
        return ()
    try:
        return tuple(JobStatus(s.strip()) for s in raw.split(",") if s.strip())
    except ValueError:
        known = ", ".join(s.value for s in JobStatus)
        raise JobRequestInvalid(f"status must be one or more of: {known}") from None


def _since(raw: str) -> datetime:
    """An ISO 8601 moment with its offset (the page sends its local midnight); naive values are read as UTC."""
    try:
        moment = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
    except ValueError:
        raise JobRequestInvalid("since must be an ISO 8601 date and time, e.g. 2026-12-22T00:00:00+01:00") from None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def install_job_routes(app: FastAPI, services) -> None:
    import lighthouse_poc.platform.ops_jobs  # noqa: F401 - registers the platform kinds, so their labels are known
    import lighthouse_poc.eval_jobs  # noqa: F401 - and the evaluation kinds: labels, result views and permissions (Q6)
    import lighthouse_poc.playground_jobs  # noqa: F401 - and the Playground's (Q7)
    import lighthouse_poc.studio_jobs  # noqa: F401 - and the Studio's and the scorer checks' (Q8)
    import lighthouse_poc.dataset_jobs  # noqa: F401 - and the datasets' and imports' (Q9)
    import lighthouse_poc.chat_jobs  # noqa: F401 - and the agents' chat turns (Q11)
    import lighthouse_poc.assessment_jobs  # noqa: F401 - and the model assessments' (MM10)

    def shown(job) -> dict[str, Any]:
        """A job as the API gives it, with the label people read and, when it ended badly, its catalogued notice (Q5:
        the job page shows it with ``ErrorNotice``; the reference is the job ID, which its log lines carry)."""
        notice = notice_for_code(job.notice_code, job.job_id) if job.notice_code else None
        return {**job.as_dict(), "label": services.job_service.label(job.kind), "notice": notice}

    for refused in (
        JobNotFound,
        JobNotCancellable,
        JobLimitReached,
        JobPayloadInvalid,
        JobAccessChanged,
        JobRequestInvalid,
    ):
        # what the person asked cannot be done: its catalogued notice (4xx), not an error page
        app.add_exception_handler(refused, lambda request, exc: refusal_notice(exc, services.logger))

    @app.get("/api/jobs")
    def jobs_list(
        request: Request,
        kind: str | None = None,
        status: str | None = Query(None, description="comma-separated: queued, running, succeeded, failed, cancelled"),
        limit: int = 10,
        offset: int = 0,
    ) -> dict[str, Any]:
        if limit not in PAGE_SIZES:
            raise JobRequestInvalid(f"limit must be one of {list(PAGE_SIZES)}")
        if offset < 0:
            raise JobRequestInvalid("offset must not be negative")
        page = services.job_service.list(
            requester_of(request), kind=kind, statuses=_statuses(status), limit=limit, offset=offset
        )
        return {"items": [shown(j) for j in page.items], "total": page.total, "limit": page.limit, "offset": offset}

    @app.get("/api/jobs/summary")
    def jobs_summary(
        request: Request,
        since: str = Query(..., description="ISO 8601 with offset: finished jobs count from here (local midnight)"),
    ) -> dict[str, Any]:
        """Activity's score cards (Q5): queued and running now; succeeded, failed and cancelled since ``since``."""
        moment = _since(since)
        return {"counts": services.job_service.summary(requester_of(request), moment), "since": moment.isoformat()}

    @app.get("/api/jobs/stream")
    async def jobs_stream(request: Request, timeout: float = STREAM_SECONDS):
        timeout = min(max(timeout, 1.0), STREAM_SECONDS)
        events = services.job_feed.events(requester_of(request), timeout=timeout)
        try:
            first = await anext(events)  # access refused → a notice now, before the stream starts
        except BaseException:
            await events.aclose()
            raise

        def _labelled(event: dict) -> dict:
            if event.get("type") == "access_changed" and isinstance(event.get("notice"), str):
                # the catalogued notice itself, so the page says it in the words of every other notice (ADR-023)
                return {**event, "notice": notice_for_code(event["notice"]) or event["notice"]}
            job = event.get("job")
            if isinstance(job, dict) and "kind" in job:
                return {**event, "job": {**job, "label": services.job_service.label(job["kind"])}}
            return event

        async def frames():
            try:
                yield _frame(_labelled(first))
                async for event in events:
                    if await request.is_disconnected():
                        break
                    yield _frame(_labelled(event))
            finally:  # closed on purpose: unsubscribe and log the close now, not when the generator is collected
                await events.aclose()

        return StreamingResponse(
            frames(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
        )

    @app.get("/api/jobs/{job_id}")
    def job_detail(job_id: str, request: Request) -> dict[str, Any]:
        jobs, who = services.job_service, requester_of(request)
        job = jobs.get(who, job_id)
        return {
            **shown(job),
            "events": [
                {
                    "seq": e.seq,
                    "kind": e.kind,
                    "at": e.at.isoformat() if e.at else None,
                    "progress": e.progress,
                    "message": e.message,
                }
                for e in jobs.events(who, job_id)
            ],
            "ahead": jobs.ahead(job),
        }

    @app.get("/api/jobs/{job_id}/impact")
    def job_cancel_impact(job_id: str, request: Request) -> dict[str, list[str]]:
        return services.job_service.cancel_impact(requester_of(request), job_id).as_dict()

    @app.post("/api/jobs/{job_id}/cancel")
    def job_cancel(job_id: str, request: Request) -> dict[str, Any]:
        return shown(services.job_service.cancel(requester_of(request), job_id))


def _frame(event: dict) -> str:
    if event.get("type") == "keepalive":
        return ": keepalive\n\n"
    return f"event: {event.get('type', 'message')}\ndata: {json.dumps(event, default=str)}\n\n"
