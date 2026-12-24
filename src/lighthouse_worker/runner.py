"""What happens to one job, whichever engine hands it over (spec-async-jobs Q3, QD-4, QD-5, QD-6).

1. Skip it if our row says it is finished (cancelled while queued, or already done).
2. Check access again as the person who asked (``JobService.recheck``); refused → failed with ``job_access_changed``.
3. Fair use (``admission``): over the running limit → hold it back and try again shortly.
4. Start it, decode the payload with the kind's model, run the handler with progress, a cancel check and the usage
   scope of the job's organization and person.
5. Success → ``succeeded`` with the result; ``JobCancelRequested`` or a cancel seen → ``cancelled``; an error
   (also a result that is not a dict, a ``JobResult`` or None) → retried while the kind allows it, else ``failed``
   with the exception's ``notice_code`` (default ``job_failed``). Over ``timeout_seconds`` → the handler is asked to
   stop and the job fails with ``job_timed_out``, never retried: the thread may still run until its next safe point,
   and a retry beside it would break the kind's concurrency limit (QD-4).
6. Whatever else goes wrong (the store dropped mid-way) never leaves a job ``running``: the row is failed, or, when the
   store cannot be reached, the entry is retried later (``claim`` then restarts the job).

The job service is synchronous (one database round trip at a time), so every call runs in a thread and never blocks
the event loop that sends PgQueuer's heartbeats. Logs carry the job ID, kind, organization and durations, never the
payload or a result's text.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import time
from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable

from lighthouse_poc.jobs import JobContext, JobKindRegistry, JobResult, JobService, Requester
from lighthouse_poc.jobs.context import JobCancelRequested, WorkerStopping
from lighthouse_poc.jobs.errors import NOTICE_TIMED_OUT, JobPayloadInvalid, UnknownJobKind
from lighthouse_poc.logging_config import get_logger
from lighthouse_poc.usage import org_scope

from .metrics import WorkerMetrics
from lighthouse_poc import telemetry


class Outcome(str, Enum):
    DONE = "done"  # finished (succeeded, failed or cancelled): the engine forgets the entry
    RETRY = "retry"  # the attempt failed and the kind retries: the engine runs the entry again after ``delay``
    HOLD = "hold"  # fair use holds it back: the engine offers it again after ``delay``
    SKIPPED = "skipped"  # nothing to do (finished or unknown): the engine forgets the entry


@dataclass(frozen=True)
class Verdict:
    outcome: Outcome
    delay: float = 0.0
    reason: str = ""


STORE_RETRY = 30.0  # seconds before an entry whose outcome could not be recorded is tried again
HAND_BACK = 1.0  # seconds before a job handed back by a stopping worker is offered again (to another worker, Q14)


def retry_delay(attempt: int) -> float:
    """1 s, 2 s, 4 s ... at most 60 s."""
    return float(min(60, 2 ** max(0, attempt - 1)))


class JobRunner:
    def __init__(
        self,
        service: JobService,
        kinds: JobKindRegistry,
        *,
        logger: logging.Logger | None = None,
        metrics: WorkerMetrics | None = None,
        hold_delay: float = 5.0,
        cancel_check: float = 2.0,
        profile: Any = None,
    ):
        self.service = service
        self.kinds = kinds
        self.profile = profile
        self.logger = logger or get_logger("lighthouse_poc.worker")
        self.metrics = metrics or WorkerMetrics()
        self.hold_delay = hold_delay
        self.cancel_check = cancel_check

    async def _call(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        return await asyncio.to_thread(fn, *args, **kwargs)

    async def run(
        self,
        job_id: str,
        payload: bytes | None,
        *,
        engine_cancelled: Callable[[], bool] = lambda: False,
        stopping: Callable[[], bool] = lambda: False,
    ):
        try:
            return await self._run(job_id, payload, engine_cancelled, stopping)
        except asyncio.CancelledError:
            raise  # the engine itself is cancelled: a handler that stops for a shutdown raises WorkerStopping instead
            # (handed back below); PgQueuer deletes an entry whose handler raised CancelledError (Q14)
        except Exception as exc:  # noqa: BLE001 - last guard: a job is never left running by a runner error
            self.logger.error(
                "job runner error", extra={"job_id": job_id, "error_type": type(exc).__name__}, exc_info=True
            )
            try:
                job = await self._call(self.service.fail, job_id)
            except Exception as again:  # noqa: BLE001 - the store is unreachable: try the entry again later
                self.logger.warning(
                    "job runner error not recorded, retrying",
                    extra={"job_id": job_id, "error_type": type(again).__name__},
                )
                return Verdict(Outcome.RETRY, STORE_RETRY, type(again).__name__)
            self.metrics.finished(job.kind, job.status.value)
            return Verdict(Outcome.DONE, reason="runner_error")

    async def _run(
        self,
        job_id: str,
        payload: bytes | None,
        engine_cancelled: Callable[[], bool],
        stopping: Callable[[], bool] = lambda: False,
    ) -> Verdict:
        parent = _traceparent(payload)
        with telemetry.span("job", "job", parent=parent, new_trace=True, report_slow=False):
            return await self._run_job(job_id, payload, engine_cancelled, stopping)

    async def _run_job(
        self,
        job_id: str,
        payload: bytes | None,
        engine_cancelled: Callable[[], bool],
        stopping: Callable[[], bool] = lambda: False,
    ) -> Verdict:
        log = {"job_id": job_id}
        job = await self._call(self.service.peek, job_id)
        if job is None or not job.status.open:
            self.logger.info("job skipped", extra={**log, "status": job.status.value if job else "missing"})
            return Verdict(Outcome.SKIPPED, reason="finished" if job else "missing")
        log |= {"job_kind": job.kind, "org_id": job.org_id}
        try:
            kind = self.kinds.get(job.kind)
        except UnknownJobKind:
            self.logger.error("job kind not registered in this worker", extra=log)
            await self._call(self.service.fail, job_id)
            self.metrics.finished(job.kind, "failed")
            return Verdict(Outcome.DONE, reason="unknown_kind")
        if kind.handler is None:
            self.logger.error("job kind has no handler", extra=log)
            await self._call(self.service.fail, job_id)
            self.metrics.finished(job.kind, "failed")
            return Verdict(Outcome.DONE, reason="no_handler")
        job = await self._call(self.service.recheck, job_id)
        if not job.status.open:
            self.metrics.finished(job.kind, job.status.value)
            return Verdict(Outcome.DONE, reason=job.notice_code or job.status.value)
        if stopping():  # a stopping worker starts nothing new: the entry goes back, the job is still queued (Q14)
            return Verdict(Outcome.HOLD, HAND_BACK, "worker_stopping")
        job, admission = await self._call(self.service.claim, job_id)  # fair use and start in one locked step
        if not job.status.open:  # finished meanwhile, or failed by claim after losing its worker too often
            return Verdict(Outcome.SKIPPED, reason=job.notice_code or job.status.value)
        if not admission.start:
            self.metrics.held(job.kind)
            return Verdict(Outcome.HOLD, self.hold_delay, admission.reason)
        try:
            request = kind.validate(_decode(payload))
        except JobPayloadInvalid:
            self.logger.error("job payload invalid", extra=log)
            await self._call(self.service.fail, job_id, "job_payload_invalid")
            self.metrics.finished(job.kind, "failed")
            return Verdict(Outcome.DONE, reason="payload")
        return await self._execute(job, kind, request, engine_cancelled, log, stopping)

    async def _execute(self, job, kind, request, engine_cancelled, log, stopping=lambda: False) -> Verdict:
        job_id, started = job.job_id, time.monotonic()
        asked = asyncio.Event()

        def cancelled() -> bool:
            return asked.is_set() or engine_cancelled()

        def progress(fraction: float | None, message: str | None = None) -> None:
            self.service.progress(job_id, fraction, message)

        def follow_up(kind_name: str, payload: dict[str, Any]) -> str:
            return self.service.enqueue(Requester(job.principal_id, job.org_id), kind_name, payload).job.job_id

        who = Requester(job.principal_id, job.org_id)

        def job_state(other: str):
            try:
                return self.service.get(who, other)
            except Exception:  # a job that cannot be read is not a state; the caller waits and tries again
                return None

        def cancel_job(other: str) -> None:
            try:
                self.service.cancel(who, other)
            except Exception:  # it has finished or is not ours to stop: nothing more to do
                return

        ctx = JobContext(
            job,
            request,
            job.attempts,
            progress,
            cancelled,
            profile=self.profile,
            logger=self.logger,
            _follow_up=follow_up,
            _job_state=job_state,
            _cancel_job=cancel_job,
            _stopping=stopping,
        )
        watcher = asyncio.create_task(self._watch_cancel(job_id, asked))
        limit = asyncio.timeout(kind.timeout_seconds)
        self.metrics.started(kind.name)
        self.logger.info("job started", extra={**log, "attempt": job.attempts})
        try:
            with org_scope(job.org_id, job.principal_id):  # model calls carry the job's org and person (QD-5)
                async with limit:
                    if inspect.iscoroutinefunction(kind.handler):
                        output = await kind.handler(ctx, request)
                    else:
                        output = await asyncio.to_thread(kind.handler, ctx, request)  # copies the usage scope
            result, ref = _result(output)
        except JobCancelRequested:
            return await self._end(job, "cancelled", started, log)
        except WorkerStopping:  # the handler stopped its work for the shutdown: the job goes to the next worker
            # Back to queued and the entry back in the queue (a retry, never a cancel: PgQueuer deletes an entry
            # whose handler raised CancelledError, and the job then stayed running for good; Q14).
            back = await self._call(self.service.hand_back, job_id)
            if back is not None and not back.status.open:  # cancelled by its person meanwhile: nothing to hand on
                self.metrics.finished(kind.name, back.status.value, time.monotonic() - started)
                self.logger.info("job_stopped_with_worker", extra={**log, "status": back.status.value})
                return Verdict(Outcome.DONE, reason=back.status.value)
            self.metrics.finished(kind.name, "handed_back")
            self.logger.info("job handed back, worker stopping", extra=log)
            return Verdict(Outcome.RETRY, HAND_BACK, "worker_stopping")
        except Exception as exc:  # noqa: BLE001 - a handler may raise anything; it becomes a notice, never text
            if limit.expired():
                asked.set()  # the thread cannot be stopped from outside: it sees ctx.cancelled at its next safe point
                self.logger.error("job timed out", extra={**log, "timeout_s": kind.timeout_seconds})
                return await self._end(job, "failed", started, log, notice=NOTICE_TIMED_OUT)
            if cancelled():
                return await self._end(job, "cancelled", started, log)
            failure = {**log, "error_type": type(exc).__name__, "attempt": job.attempts}
            if job.attempts <= kind.retries and getattr(exc, "retryable", True):  # JobIncomplete: never again
                self.logger.warning("job attempt failed, retrying", extra=failure, exc_info=True)
                await self._call(self.service.requeue, job_id, "Retrying after an error")
                self.metrics.finished(kind.name, "retried")
                return Verdict(Outcome.RETRY, retry_delay(job.attempts), type(exc).__name__)
            self.logger.error("job failed", extra=failure, exc_info=True)
            notice = getattr(exc, "notice_code", None) or "job_failed"
            return await self._end(job, "failed", started, log, notice=notice)
        finally:
            watcher.cancel()
            self.metrics.ended(kind.name)
        done = await self._call(self.service.succeed, job_id, result=result, result_ref=ref)
        status = done.status.value  # "cancelled" when a cancel won the race: the result is not kept
        self.metrics.finished(kind.name, status, time.monotonic() - started)
        self.logger.info(
            "job_finished", extra={**log, "status": status, "duration_s": round(time.monotonic() - started, 3)}
        )
        return Verdict(Outcome.DONE, reason=status)

    async def _end(self, job, status: str, started: float, log: dict, notice: str = "job_failed") -> Verdict:
        if status == "cancelled":
            ended = await self._call(self.service.fail, job.job_id, cancelled=True)
        else:
            ended = await self._call(self.service.fail, job.job_id, notice)
        status = ended.status.value  # as stored: a finished job is never overwritten
        self.metrics.finished(job.kind, status, time.monotonic() - started)
        self.logger.info(
            "job_finished", extra={**log, "status": status, "duration_s": round(time.monotonic() - started, 3)}
        )
        return Verdict(Outcome.DONE, reason=status)

    async def _watch_cancel(self, job_id: str, asked: asyncio.Event) -> None:
        """A cancel asked through the API sets ``cancel_requested`` on our row; the handler sees it at its next
        safe point (cooperative: a thread cannot be stopped from outside). A database that does not answer for a
        moment is logged and asked again: the watching goes on for as long as the job runs (X-84)."""
        answering = True
        while not asked.is_set():
            await asyncio.sleep(self.cancel_check)
            try:
                job = await self._call(self.service.peek, job_id)
            except Exception as exc:  # noqa: BLE001 - said once per outage; the next check asks again
                if answering:
                    self.logger.warning(
                        "job_cancel_check_failed", extra={"job_id": job_id, "error_type": type(exc).__name__}
                    )
                answering = False
                continue
            answering = True
            if job is None or job.cancel_requested or not job.status.open:
                asked.set()


def _traceparent(payload: bytes | None) -> str | None:
    try:
        body = json.loads(payload or b"{}")
    except ValueError:  # an unreadable payload is reported by the job itself
        return None
    return body.get("traceparent") if isinstance(body, dict) else None


def _decode(payload: bytes | None) -> dict:
    body = json.loads(payload or b"{}")
    return body.get("payload", body) if isinstance(body, dict) else {}


def _result(output: Any) -> tuple[dict | None, str | None]:
    if output is None:
        return None, None
    if isinstance(output, JobResult):
        return output.result, output.ref
    if isinstance(output, dict):
        return output, None
    raise TypeError(f"a job handler returns a dict, a JobResult or None, not {type(output).__name__}")
