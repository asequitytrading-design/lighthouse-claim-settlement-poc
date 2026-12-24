"""Live job updates for one person (spec-async-jobs Q4, QD-7): what ``GET /api/jobs/stream`` sends.

A change wakes the stream in one of three ways, and the stream then reads the person's changed jobs (scoped like the
list, so a wake-up never shows anyone else's job):
- **this process** changed a job (``JobService.on_change``): at once;
- **another process** did (the worker): Postgres NOTIFY on the operational store, one listening connection per process
  (``JobWakeups``), reopened with a fresh credential if it drops;
- **neither** (no Postgres, or a pooler that drops NOTIFY): the stream polls, every ``poll`` seconds after a change,
  backing off to ``max_poll`` while nothing changes (PF2's rule: no polling storms).
A notification carries only the job ID. The stream ends after ``timeout`` seconds; the browser's EventSource opens it
again (no connection stays open forever).
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import AsyncIterator

from ..access.errors import AccessError
from ..logging_config import get_logger
from .errors import NOTICE_FEED_ACCESS_CHANGED
from .model import Requester
from .service import JobService
from .store import jobs_channel

OVERLAP = timedelta(seconds=2)  # a transaction's now() can be older than its commit: read a little back
# below the five minutes after which proxies and platforms cut a request: the stream ends itself, cleanly
STREAM_SECONDS = 270.0
PAGE, MAX_PAGE = 50, 2000  # a full page is read again at once with a larger limit (a burst never waits for a wake-up)


class JobWakeups:
    """Wakes every open stream of this process; listens on the store's NOTIFY channel when there is one."""

    def __init__(self, ops=None, logger: logging.Logger | None = None):
        self.ops = ops
        self.logger = logger or get_logger("lighthouse_poc.jobs")
        self.listening = False
        self.notified = False  # a NOTIFY has arrived since the process started listening (proof the path works)
        self._subscribers: set[tuple[asyncio.AbstractEventLoop, asyncio.Event]] = set()
        self._task: asyncio.Task | None = None

    def ping(self, *_: object) -> None:
        """Thread-safe: something changed; wake every stream (they read what changed for their viewer)."""
        for loop, event in list(self._subscribers):
            try:
                loop.call_soon_threadsafe(event.set)
            except RuntimeError:  # its event loop is closed: that stream is gone; the others are still woken
                self.unsubscribe(event)

    def subscribe(self) -> asyncio.Event:
        event = asyncio.Event()
        self._subscribers.add((asyncio.get_running_loop(), event))
        if self.ops is not None and (self._task is None or self._task.done()):
            self._task = asyncio.get_running_loop().create_task(self._listen())
        return event

    def unsubscribe(self, event: asyncio.Event) -> None:
        self._subscribers = {(loop, e) for loop, e in self._subscribers if e is not event}

    async def _listen(self) -> None:
        backoff = 1.0
        channel = jobs_channel(self.ops.schema)
        while self._subscribers:
            try:
                connection = await self.ops.connect_async()
            except Exception as exc:  # noqa: BLE001 - no NOTIFY: the streams poll meanwhile
                self.listening = False
                self.logger.warning("job feed cannot listen", extra={"error_type": type(exc).__name__})
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 60.0)
                continue
            try:
                await connection.execute(f"LISTEN {channel}")
                self.listening, self.notified, backoff = True, False, 1.0  # trusted again after the first NOTIFY
                await self._prove(channel)  # an idle stream must not wait for the first job to learn the path works
                while self._subscribers:
                    async for _ in connection.notifies(timeout=5.0):
                        self.notified = True
                        self.ping()
            except Exception as exc:  # noqa: BLE001 - a dropped connection: listen again
                self.logger.warning("job feed listener ended", extra={"error_type": type(exc).__name__})
            finally:
                self.listening = False
                try:
                    await connection.close()
                except Exception:  # noqa: BLE001 - closing a broken connection may fail; nothing to keep
                    pass
        self._task = None

    async def _prove(self, channel: str) -> None:
        """Send one notification of our own, from another connection as the worker would. It arrives where
        notifications work; through a pooler that drops them it never does, and the streams go on polling."""
        try:
            sender = await self.ops.connect_async()
            try:
                await sender.execute("SELECT pg_notify(%s, '')", (channel,))
            finally:
                await sender.close()
        except Exception as exc:  # noqa: BLE001 - unproven: the streams poll until a real notification arrives
            self.logger.info("job feed notify unproven", extra={"error_type": type(exc).__name__})


class JobFeed:
    def __init__(
        self,
        service: JobService,
        wakeups: JobWakeups,
        *,
        poll: float = 2.0,
        max_poll: float = 15.0,
        keepalive: float = 15.0,
        access_every: float = 60.0,
        clock=lambda: datetime.now(timezone.utc),
    ):
        self.service = service
        self.wakeups = wakeups
        self.poll, self.max_poll, self.keepalive = poll, max_poll, keepalive
        self.access_every = access_every  # how long an idle stream goes before access is looked up and jobs are read
        self.clock = clock
        service.on_change(wakeups.ping)

    def _shown(self, requester: Requester, jobs: list) -> list:
        return [self.service.shown_to(requester, job) for job in jobs]

    async def _changed(self, viewer, since: datetime) -> list:
        """Everything changed since ``since`` (oldest first): a full page is read again at once with a larger limit,
        so a burst of changes goes out in one cycle (capped at ``MAX_PAGE``; the rest follows in the next cycle)."""
        limit = PAGE
        while True:
            changed = await asyncio.to_thread(self.service.changes, viewer, since, limit)
            if len(changed) < limit or limit >= MAX_PAGE:
                return changed
            limit = min(limit * 4, MAX_PAGE)

    async def events(self, requester: Requester, *, timeout: float = STREAM_SECONDS) -> AsyncIterator[dict]:
        """``ready`` (how updates arrive), then one ``job`` event per change the person may see, ``keepalive``
        while nothing changes, and ``end`` after ``timeout`` seconds. While notifications work, an idle stream asks
        nothing: it waits to be woken. Access is looked up again before any job is sent and at least every
        ``access_every`` seconds (QD-5, X-110):
        when it is gone (suspended, role removed, organization changed) the stream sends ``access_changed`` with the
        catalogued notice and ends."""
        viewer = await asyncio.to_thread(self.service.viewer, requester)
        wake: asyncio.Event | None = None  # subscribed only once the response runs: a stream never sent holds nothing
        since, seen = self.clock() - OVERLAP, {}
        wait, quiet, deadline = self.poll, 0.0, asyncio.get_running_loop().time() + timeout
        checked = time.monotonic()
        mode, sent, opened = "notify" if self.wakeups.ops is not None else "local", 0, time.monotonic()
        log = self.wakeups.logger
        log.info("job stream opened", extra={"kpi_name": "jobs_stream_opened", "mode": mode, "org_id": viewer.org_id})
        try:
            yield {"type": "ready", "mode": mode, "poll": self.poll}
            wake = self.wakeups.subscribe()  # changes since ``since`` are read on the first cycle: none is missed
            first = True
            while True:
                left = deadline - asyncio.get_running_loop().time()
                if left <= 0:
                    yield {"type": "end"}
                    return
                # NOTIFY is trusted only once one has arrived: a pooler can accept LISTEN and drop every
                # notification. Without an operational store every change is made by this process, which wakes us.
                trusted = self.wakeups.ops is None or (self.wakeups.listening and self.wakeups.notified)
                step = min(left, self.keepalive if trusted else wait)
                if first:  # read at once: a change between ``ready`` and the subscription had no wake-up to wait for
                    first, woke, step = False, False, 0.0
                    read = True
                else:
                    try:
                        await asyncio.wait_for(wake.wait(), timeout=step)
                        woke = True
                    except asyncio.TimeoutError:
                        woke = False
                    read = woke or not trusted
                wake.clear()
                due = time.monotonic() - checked >= self.access_every
                changed, fresh = [], []
                if read or due:
                    changed = await self._changed(viewer, since)
                    fresh = [j for j in changed if seen.get(j.job_id) != j.updated_at]
                if fresh or due:  # nothing is sent on an old answer about who may see it
                    try:
                        current = await asyncio.to_thread(self.service.viewer, requester)
                    except AccessError as exc:
                        log.info(
                            "job stream access changed",
                            extra={"kpi_name": "jobs_stream_access_changed", "error_type": type(exc).__name__},
                        )
                        yield {"type": "access_changed", "notice": NOTICE_FEED_ACCESS_CHANGED}
                        return
                    checked = time.monotonic()
                    if current != viewer:  # their organization or role changed: read again as who they are now
                        viewer = current
                        changed = await self._changed(viewer, since)
                        fresh = [j for j in changed if seen.get(j.job_id) != j.updated_at]
                if fresh:  # a result only for whom its kind allows (result_permission, Q10), as in get and list
                    fresh = await asyncio.to_thread(self._shown, requester, fresh)
                for job in fresh:
                    seen[job.job_id] = job.updated_at
                    sent += 1
                    yield {"type": "job", "job": job.as_dict()}
                if changed:
                    since = max(j.updated_at for j in changed) - OVERLAP
                if fresh or woke:
                    wait, quiet = self.poll, 0.0
                else:
                    wait = min(wait * 1.5, self.max_poll)  # nothing changed: poll less often
                    quiet += step
                    if quiet >= self.keepalive:
                        quiet = 0.0
                        yield {"type": "keepalive"}
        finally:
            if wake is not None:  # also when the route closes the stream (aclose) as the client leaves
                self.wakeups.unsubscribe(wake)
            log.info(
                "job stream closed",
                extra={
                    "kpi_name": "jobs_stream_closed",
                    "mode": mode,
                    "listening": self.wakeups.listening,
                    "events_sent": sent,
                    "duration_s": round(time.monotonic() - opened, 1),
                },
            )
