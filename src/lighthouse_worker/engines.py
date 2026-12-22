"""The engines that hand jobs to the runner (spec-async-jobs Q3, QD-8, QD-9, ADR-048).

- ``PgQueuerEngine``: PgQueuer on the operational store; one entrypoint per registered kind with its concurrency limit;
  a lost connection (token, suspend, disable) is opened again with a fresh credential after a short backoff.
- ``MemoryEngine``: the in-memory queue in this process, for ``ops_store.kind: none`` (QD-9) and tests.

Both run until ``stop`` is set, or (``idle_stop`` > 0) until nothing has happened for that long and nothing runs: the
run loop then ends, so Lakebase can scale to zero; the embedded worker starts it again on the next enqueue.
Both return why they ended: ``"stopped"`` or ``"idle"``.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from typing import Any

from lighthouse_poc.config import WorkerConfig
from lighthouse_poc.jobs import JobKindRegistry
from lighthouse_poc.jobs.queue import InMemoryJobQueue

from .metrics import WorkerMetrics
from .runner import JobRunner, Outcome

STOPPED, IDLE = "stopped", "idle"


async def _wait(event: asyncio.Event, seconds: float) -> bool:
    try:
        await asyncio.wait_for(event.wait(), timeout=max(0.0, seconds))
        return True
    except asyncio.TimeoutError:
        return False


class Engine:
    def __init__(self, runner: JobRunner, config: WorkerConfig, metrics: WorkerMetrics, logger: logging.Logger):
        self.runner = runner
        self.config = config
        self.metrics = metrics
        self.logger = logger
        self._wake: asyncio.Event | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self.scheduler: Any = None  # lighthouse_worker.scheduler.Scheduler, set by main.build_worker (Q10)
        self._stop: asyncio.Event | None = None

    def notify(self) -> None:
        """Thread-safe: a job was just enqueued in this process (the in-memory engine takes it at once)."""
        if self._loop is not None and self._wake is not None:
            self._loop.call_soon_threadsafe(self._wake.set)

    def _idle(self) -> bool:
        return self.config.idle_stop > 0 and self.metrics.busy == 0 and self.metrics.idle_for() >= self.config.idle_stop

    def stopping(self) -> bool:
        """True once the engine was asked to stop: handlers that run a child process stop it (Q6 review)."""
        return self._stop is not None and self._stop.is_set()

    async def run(self, stop: asyncio.Event) -> str:
        """The engine's loop, with the schedules beside it while it runs (Q10). Returns ``stopped`` or ``idle``."""
        self._stop = stop
        if self.scheduler is None:
            return await self._run(stop)
        schedules_stop = asyncio.Event()
        schedules = asyncio.create_task(self.scheduler.run(schedules_stop))
        try:
            return await self._run(stop)
        finally:
            schedules_stop.set()
            await asyncio.gather(schedules, return_exceptions=True)

    async def _run(self, stop: asyncio.Event) -> str:
        raise NotImplementedError


class MemoryEngine(Engine):
    def __init__(self, queue: InMemoryJobQueue, *args: Any, **kwargs: Any):
        super().__init__(*args, **kwargs)
        self.queue = queue
        self._pending = 0  # retries and holds waiting for their delay: the engine is not idle while any wait

    def _limit(self, kind: str) -> int:
        kinds = self.runner.kinds
        return kinds.get(kind).concurrency_limit if kind in kinds else 0

    def _next(self, held: list, running: dict[str, int]):
        """The next entry whose kind is below its ``concurrency_limit`` (as PgQueuer's entrypoints are): held ones
        first, in their order; an entry of a full kind waits in ``held`` and keeps its place (Q6 review)."""
        room = lambda e: not self._limit(e.entrypoint) or running.get(e.entrypoint, 0) < self._limit(e.entrypoint)  # noqa: E731
        for index, entry in enumerate(held):
            if room(entry):
                return held.pop(index)
        while (entry := self.queue.take()) is not None:
            if room(entry):
                return entry
            held.append(entry)
        return None

    async def _run(self, stop: asyncio.Event) -> str:
        self._loop, self._wake = asyncio.get_running_loop(), asyncio.Event()
        slots = asyncio.Semaphore(self.config.max_concurrent)
        tasks: set[asyncio.Task] = set()
        held: list = []
        running: dict[str, int] = {}
        self.metrics.polling = True
        self.metrics.touch()
        try:
            while not stop.is_set():
                entry = self._next(held, running)
                if entry is None:
                    if self._idle() and not tasks and not self._pending and not held:
                        return IDLE
                    self._wake.clear()
                    wait = self.config.dequeue_timeout
                    if self.config.idle_stop > 0:
                        wait = min(wait, max(0.05, self.config.idle_stop - self.metrics.idle_for()))
                    await asyncio.wait(
                        {asyncio.ensure_future(self._wake.wait()), asyncio.ensure_future(stop.wait())},
                        timeout=wait,
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    continue
                await slots.acquire()
                running[entry.entrypoint] = running.get(entry.entrypoint, 0) + 1
                task = asyncio.create_task(self._one(entry, slots, running))
                tasks.add(task)
                task.add_done_callback(tasks.discard)
            return STOPPED
        finally:
            for entry in held:  # not started: back in the queue for the next run of the loop
                self.queue.put_back(entry)
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            self.metrics.polling = False

    async def _one(self, entry, slots: asyncio.Semaphore, running: dict[str, int]) -> None:
        try:
            verdict = await self.runner.run(entry.job_id, entry.payload, stopping=self.stopping)
            if verdict.outcome in (Outcome.RETRY, Outcome.HOLD):
                if self.stopping():  # the loop ends with the stop: back in the queue now, not after the delay (Q14)
                    self.queue.put_back(entry)
                    return
                self._pending += 1
                self._loop.call_later(verdict.delay, self._put_back, entry)
        except asyncio.CancelledError:  # the worker stopped: the job goes back for the next run of the loop
            self.queue.put_back(entry)
        except Exception:  # noqa: BLE001 - the runner already recorded the job; the loop goes on
            self.logger.exception("job runner error", extra={"job_id": entry.job_id})
        finally:
            running[entry.entrypoint] -= 1
            slots.release()
            if self._wake is not None:
                self._wake.set()  # a held entry of this kind may start now

    def _put_back(self, entry) -> None:
        self._pending -= 1
        self.queue.put_back(entry)
        self._wake.set()


class PgQueuerEngine(Engine):
    def __init__(self, ops, kinds: JobKindRegistry, *args: Any, **kwargs: Any):
        super().__init__(*args, **kwargs)
        self.ops = ops
        self.kinds = kinds

    def build(self, connection):
        """PgQueuer on ``connection`` with an entrypoint for every kind that has a handler."""
        from pgqueuer import PgQueuer
        from pgqueuer.db import PsycopgDriver
        from pgqueuer.domain.settings import DBSettings

        pgq = PgQueuer(
            PsycopgDriver(connection), settings=DBSettings(prefix=self.ops.prefix, db_schema=self.ops.schema)
        )
        for kind in self.kinds.all():
            if kind.handler is not None:
                self._entrypoint(pgq, kind)
        return pgq

    def _entrypoint(self, pgq, kind) -> None:
        from pgqueuer.errors import RetryRequested

        runner, logger, engine = self.runner, self.logger, self

        @pgq.entrypoint(kind.name, concurrency_limit=kind.concurrency_limit)
        async def handle(job) -> None:
            job_id = str((job.headers or {}).get("lh_job_id") or "")
            if not job_id:
                logger.error("queue entry without a job ID", extra={"job_kind": kind.name, "queue_job_id": job.id})
                return
            scope = pgq.qm.get_context(job.id).cancellation
            verdict = await runner.run(
                job_id, job.payload, engine_cancelled=lambda: scope.cancel_called, stopping=engine.stopping
            )
            if verdict.outcome in (Outcome.RETRY, Outcome.HOLD):
                raise RetryRequested(delay=timedelta(seconds=verdict.delay), reason=verdict.reason)

    async def _run(self, stop: asyncio.Event) -> str:
        self._loop, self._wake = asyncio.get_running_loop(), asyncio.Event()
        backoff = 1.0
        self.metrics.touch()
        while not stop.is_set():
            try:
                connection = await self.ops.connect_async()
            except Exception as exc:  # noqa: BLE001 - unreachable store: retry with backoff, never give up
                self.logger.warning(
                    "worker cannot reach the operational store",
                    extra={"error_type": type(exc).__name__, "retry_s": backoff},
                )
                if await _wait(stop, backoff):
                    return STOPPED
                backoff = min(backoff * 2, 60.0)
                continue
            backoff = 1.0
            try:
                ended = await self._run_once(self.build(connection), stop)
                if ended in (STOPPED, IDLE):
                    return ended
            except Exception as exc:  # noqa: BLE001 - a dropped connection (token, suspend): open a new one
                self.logger.warning("worker connection ended, reconnecting", extra={"error_type": type(exc).__name__})
                if await _wait(stop, backoff):
                    return STOPPED
            finally:
                try:
                    await connection.close()
                except Exception:  # noqa: BLE001 - closing a broken connection may fail; nothing to keep
                    pass
        return STOPPED

    async def _run_once(self, pgq, stop: asyncio.Event) -> str:
        config = self.config
        loop = asyncio.create_task(
            pgq.run(
                dequeue_timeout=timedelta(seconds=config.dequeue_timeout),
                batch_size=config.batch_size,
                max_concurrent_tasks=config.max_concurrent,
                heartbeat_timeout=timedelta(seconds=config.heartbeat_timeout),
            )
        )
        self.metrics.polling = True
        reason = ""
        try:
            while not loop.done():
                if stop.is_set():
                    reason = STOPPED
                elif self._idle():
                    reason = IDLE
                if reason:
                    pgq.shutdown.set()
                    break
                await asyncio.wait({loop}, timeout=0.5)
            await loop  # raises if the run loop failed (the caller reconnects)
        finally:
            self.metrics.polling = False
        return reason or STOPPED
