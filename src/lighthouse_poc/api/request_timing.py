"""Where a request's time goes (item PF0, ``docs/spec-performance.md``: PD-1 measure first, PD-7 logs stay clean).

One ``RequestTiming`` lives for one request, in a context variable, so the layers below the middleware add to it
without being passed anything: the SQL statements and their wall time (``AppServices`` counts every statement it
runs, which includes the access store that uses its query and execute functions), the time spent resolving the
session and checking access, and the hits, misses and evictions of the query cache.

At the end of the response it becomes:

- the ``Server-Timing`` response header (``total``, ``access``, ``sql`` with its statement count, ``cache``), read by
  ``scripts/perf_probe.py`` and by the browser's network tab; ``total`` is the time until the response starts;
- one ``request_timing`` log line with the route *template* (never the path with its IDs), method, status, the
  durations and counts; like every line of the request it carries the request's ``trace_id`` (X-113). ``ttfb_ms`` is the time until the response starts (the header's ``total``);
  ``total_ms`` is until it ends, which for a stream (chat, job updates) is the stream's lifetime: route latency is
  read from ``ttfb_ms``. No cookie, token, identity, query string or SQL text goes anywhere.

``LIGHTHOUSE_REQUEST_TIMING=off`` turns the middleware off (the counters then cost nothing but a context lookup).
"""

from __future__ import annotations

import logging
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator

from .. import telemetry
from ..logging_config import get_logger

LOG = get_logger("lighthouse_poc.api.timing")
HEADER = "server-timing"
OUTSIDE = ("db_connect", "mlflow", "lakebase", "gateway")  # outside calls summed per request (X-113)
LOGGED_PREFIXES = ("/api", "/auth")  # the UI's own files are served and measured but not logged


@dataclass
class RequestTiming:
    started: float = field(default_factory=time.perf_counter)
    sql_statements: int = 0
    sql_seconds: float = 0.0
    access_seconds: float = 0.0
    cache_hits: int = 0
    cache_misses: int = 0
    cache_evicted: int = 0
    cache_evict_reasons: dict[str, int] = field(default_factory=dict)  # why entries were dropped (PF3)
    first_byte_seconds: float | None = None  # when the response started (a stream then runs on)
    outside: dict[str, tuple[int, float]] = field(default_factory=dict)  # kind -> calls, seconds
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)

    def add_sql(self, seconds: float, statements: int = 1) -> None:
        with self._lock:
            self.sql_statements += statements
            self.sql_seconds += seconds

    def add_outside(self, kind: str, seconds: float) -> None:
        with self._lock:
            calls, total = self.outside.get(kind, (0, 0.0))
            self.outside[kind] = (calls + 1, total + seconds)

    def add_access(self, seconds: float) -> None:
        with self._lock:
            self.access_seconds += seconds

    def add_cache(self, hits: int = 0, misses: int = 0, evicted: int = 0, reason: str | None = None) -> None:
        with self._lock:
            self.cache_hits += hits
            self.cache_misses += misses
            self.cache_evicted += evicted
            if evicted and reason:
                self.cache_evict_reasons[reason] = self.cache_evict_reasons.get(reason, 0) + evicted

    def elapsed(self) -> float:
        return time.perf_counter() - self.started

    def header(self) -> str:
        """The ``Server-Timing`` value: milliseconds, and the counts in ``desc``."""
        ms = lambda seconds: f"{seconds * 1000:.1f}"  # noqa: E731
        return ", ".join(
            [
                f"total;dur={ms(self.elapsed())}",
                f"access;dur={ms(self.access_seconds)}",
                f'sql;dur={ms(self.sql_seconds)};desc="{self.sql_statements} statements"',
                f'cache;desc="hits={self.cache_hits} misses={self.cache_misses} evicted={self.cache_evicted}"',
                *(f'{kind};dur={ms(sec)};desc="{calls} calls"' for kind, (calls, sec) in sorted(self.outside.items())),
            ]
        )


_CURRENT: ContextVar[RequestTiming | None] = ContextVar("request_timing", default=None)


def _span_ended(kind: str, name: str, seconds: float) -> None:
    timing = _CURRENT.get()
    if timing is not None and kind in OUTSIDE:  # SQL is counted by ``sql_timer``, per statement
        timing.add_outside(kind, seconds)


telemetry.on_span_end(_span_ended)


def current() -> RequestTiming | None:
    return _CURRENT.get()


def record_cache(*, hits: int = 0, misses: int = 0, evicted: int = 0, reason: str | None = None) -> None:
    timing = _CURRENT.get()
    if timing is not None:
        timing.add_cache(hits, misses, evicted, reason)


@contextmanager
def sql_timer(statements: int = 1) -> Iterator[None]:
    """Count ``statements`` and the wall time of the block, also when it raises."""
    started = time.perf_counter()
    try:
        yield
    finally:
        timing = _CURRENT.get()
        if timing is not None:
            timing.add_sql(time.perf_counter() - started, statements)


@contextmanager
def access_timer() -> Iterator[None]:
    """The time resolving the session or checking access (it includes the SQL it runs)."""
    started = time.perf_counter()
    try:
        yield
    finally:
        timing = _CURRENT.get()
        if timing is not None:
            timing.add_access(time.perf_counter() - started)


def timed_sql(fn: Callable[..., Any]) -> Callable[..., Any]:
    """``fn`` (a query or an execute function taking one statement) counted as one statement per call."""

    def counted(*args: Any, **kwargs: Any) -> Any:
        with sql_timer():
            return fn(*args, **kwargs)

    counted.__wrapped__ = fn  # type: ignore[attr-defined]
    return counted


def _header(scope: dict, wanted: bytes) -> str | None:
    return next((value.decode("latin-1") for name, value in scope.get("headers", ()) if name == wanted), None)


def _route_template(scope: dict) -> str:
    """The route's path with its parameters in braces; a path no route matched is just ``unmatched``."""
    template = getattr(scope.get("route"), "path", None)
    return template if isinstance(template, str) and template else "unmatched"


class RequestTimingMiddleware:
    """Pure ASGI (no body buffering, streams untouched). Outermost, so it measures every other middleware too."""

    def __init__(self, app: Any, logger: logging.Logger = LOG, report: bool = True):
        self.app = app
        self.logger = logger
        self.report = report  # False: the trace context only, no header and no line

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        parent = _header(scope, b"traceparent")
        with telemetry.span("request", "request", parent=parent, new_trace=True, report_slow=False):
            if self.report:
                await self._timed(scope, receive, send)
            else:
                await self.app(scope, receive, send)

    async def _timed(self, scope: dict, receive: Any, send: Any) -> None:
        timing = RequestTiming()
        token = _CURRENT.set(timing)
        status = 500

        async def timed_send(message: dict) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = int(message["status"])
                timing.first_byte_seconds = timing.elapsed()
                headers = [*message.get("headers", ()), (HEADER.encode(), timing.header().encode())]
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, timed_send)
        finally:
            _CURRENT.reset(token)
            if str(scope.get("path", "")).startswith(LOGGED_PREFIXES):
                self._log(scope, timing, status)

    @staticmethod
    def _outside_ms(timing: RequestTiming, kind: str) -> float:
        return round(timing.outside.get(kind, (0, 0.0))[1] * 1000, 1)

    def _log(self, scope: dict, timing: RequestTiming, status: int) -> None:
        self.logger.info(
            "request_timing",
            extra={
                "kpi_name": "request_timing",
                "http_route": _route_template(scope),
                "http_method": scope.get("method", ""),
                "http_status": status,
                "ttfb_ms": round((timing.first_byte_seconds or timing.elapsed()) * 1000, 1),
                "total_ms": round(timing.elapsed() * 1000, 1),
                "access_ms": round(timing.access_seconds * 1000, 1),
                "sql_statements": timing.sql_statements,
                "sql_ms": round(timing.sql_seconds * 1000, 1),
                "cache_hits": timing.cache_hits,
                "cache_misses": timing.cache_misses,
                "cache_evicted": timing.cache_evicted,
                "cache_evict_reasons": ",".join(f"{r}={n}" for r, n in sorted(timing.cache_evict_reasons.items())),
                "connect_ms": self._outside_ms(timing, "db_connect"),
                "mlflow_calls": timing.outside.get("mlflow", (0, 0.0))[0],
                "mlflow_ms": self._outside_ms(timing, "mlflow"),
                "lakebase_ms": self._outside_ms(timing, "lakebase"),
                "gateway_ms": self._outside_ms(timing, "gateway"),
            },
        )
