"""Traces and spans in the OpenTelemetry standard (X-113, ADR-057). Only this module imports ``opentelemetry``.

The trace context is kept in our own context variable and is **never attached to OpenTelemetry's global context**,
and the tracer provider is our own: MLflow's traces hold prompt and answer text and stay apart, neither nested under
our spans nor sent wherever ours go. A span carries names and durations only: no SQL text, address, prompt or
identity.

One span per request (``request``), per job (``job``) and per outside call: ``sql``, ``db_connect``, ``lakebase``,
``mlflow``, ``gateway``. A call above ``LIGHTHOUSE_SLOW_CALL_MS`` (1000) is written as one ``slow_call`` line.
Sending spans to a tool is not built: ``add_span_processor`` is the one place where an exporter is added.
"""

from __future__ import annotations

import logging
import os
import re
import time
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Callable, Iterator

from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.sdk.trace import SpanProcessor, TracerProvider
from opentelemetry.trace import NonRecordingSpan, SpanContext, Status, StatusCode, TraceFlags

_LOG = logging.getLogger("lighthouse_poc.telemetry")
_provider = TracerProvider(shutdown_on_exit=False)
_tracer = _provider.get_tracer("lighthouse")
_current: ContextVar[SpanContext | None] = ContextVar("lighthouse_span", default=None)
_observers: list[Callable[[str, str, float], None]] = []
_TRACEPARENT = re.compile(r"^00-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})$")


def add_span_processor(processor: SpanProcessor) -> None:
    """Where an exporter is plugged in later (with its address and token as a secret)."""
    _provider.add_span_processor(processor)


def on_span_end(observer: Callable[[str, str, float], None]) -> None:
    """``observer(kind, name, seconds)`` for every span that ends (the request timing adds them up)."""
    if observer not in _observers:
        _observers.append(observer)


def slow_call_ms() -> float:
    try:
        return float(os.environ.get("LIGHTHOUSE_SLOW_CALL_MS", "1000"))
    except ValueError:
        return 1000.0


def current_ids() -> tuple[str, str] | None:
    """``(trace_id, span_id)`` in hexadecimal, or None outside any request or job."""
    context = _current.get()
    if context is None:
        return None
    return format(context.trace_id, "032x"), format(context.span_id, "016x")


def traceparent() -> str | None:
    """The W3C ``traceparent`` of the current span, to pass on (a job's queue entry, an outgoing request)."""
    context = _current.get()
    if context is None:
        return None
    return f"00-{context.trace_id:032x}-{context.span_id:016x}-{int(context.trace_flags):02x}"


def _parent(header: str | None) -> SpanContext | None:
    found = _TRACEPARENT.match((header or "").strip().lower())
    if not found or int(found[1], 16) == 0 or int(found[2], 16) == 0:
        return None
    return SpanContext(int(found[1], 16), int(found[2], 16), is_remote=True, trace_flags=TraceFlags(int(found[3], 16)))


@contextmanager
def span(
    kind: str, name: str, *, parent: str | None = None, new_trace: bool = False, report_slow: bool = True
) -> Iterator[None]:
    """One timed operation. ``parent`` is a received ``traceparent``; ``new_trace`` starts afresh without one."""
    above = _parent(parent) or (None if new_trace else _current.get())
    context = trace.set_span_in_context(NonRecordingSpan(above), Context()) if above else Context()
    otel = _tracer.start_span(name, context=context, attributes={"lighthouse.call.kind": kind})
    token = _current.set(otel.get_span_context())
    started = time.perf_counter()
    try:
        yield
    except BaseException as exc:
        otel.set_status(Status(StatusCode.ERROR))
        otel.set_attribute("error.type", type(exc).__name__)
        raise
    finally:
        seconds = time.perf_counter() - started
        otel.end()
        for observer in _observers:
            observer(kind, name, seconds)
        if report_slow and seconds * 1000 >= slow_call_ms():
            _LOG.warning(
                "slow_call",
                extra={"call_kind": kind, "call_name": name, "duration_ms": round(seconds * 1000, 1)},
            )
        _current.reset(token)


_SQL_LITERALS = re.compile(r"'(?:[^'\\]|\\.|'')*'")
_SQL_TARGET = re.compile(
    r"(?i)\b(?:from|into|update|table|join|view|schema)\s+(?:if\s+(?:not\s+)?exists\s+)?([\w.`\"]+)"
)


def sql_name(statement: str) -> str:
    """What a statement does, for its span: the operation and the first table, never its text or values."""
    text = _SQL_LITERALS.sub("?", statement or "")
    words = text.split(None, 1)
    operation = words[0].upper() if words and words[0].isalpha() else "SQL"
    target = _SQL_TARGET.search(text)
    return f"{operation} {target[1].replace('`', '').replace(chr(34), '')}" if target else operation


def instrument_engine(engine: Any) -> Any:
    """A span for each statement an SQLAlchemy engine runs, in every process that uses the engine."""
    from sqlalchemy import event
    from sqlalchemy.exc import InvalidRequestError

    def before(conn, cursor, statement, parameters, context, executemany):
        running = span("sql", sql_name(statement))
        running.__enter__()
        conn.info.setdefault("lh_spans", []).append(running)

    def after(conn, *_: Any):
        if conn.info.get("lh_spans"):
            conn.info["lh_spans"].pop().__exit__(None, None, None)

    def failed(error):
        connection = error.connection
        if connection is not None and connection.info.get("lh_spans"):
            exc = error.original_exception
            try:
                connection.info["lh_spans"].pop().__exit__(type(exc), exc, None)
            except BaseException:  # noqa: B036 (the span hands the error back; SQLAlchemy raises it)
                pass

    try:
        event.listen(engine, "before_cursor_execute", before)
        event.listen(engine, "after_cursor_execute", after)
        event.listen(engine, "handle_error", failed)
    except InvalidRequestError:  # not an SQLAlchemy engine (an injected builder)
        pass
    return engine


def keep_mlflow_traces_apart() -> None:
    """MLflow also exports its traces to ``OTEL_EXPORTER_OTLP_TRACES_ENDPOINT`` when that is set. They hold prompt
    and answer text, so that exporter is always off, whatever the environment says."""
    os.environ["MLFLOW_ENABLE_OTLP_EXPORTER"] = "false"


def _mlflow_call_name(endpoint: str) -> str:
    """``/api/2.0/mlflow/model-versions/search``: the API's own path, without anything that could name an object."""
    path = str(endpoint).split("?", 1)[0]
    found = re.match(r"^/(?:ajax-)?api/\d\.\d/mlflow((?:/[a-zA-Z_-]+){1,3})", path)
    return f"mlflow{found[1]}" if found else "mlflow"


def instrument_mlflow() -> bool:
    """A span for each HTTP call MLflow makes to its tracking server or registry (none with a local database).
    False when this MLflow version has no such function: the calls are then not timed."""
    from mlflow.utils import rest_utils

    send = getattr(rest_utils, "_get_http_response_with_retries", None)
    if send is None:
        _LOG.warning("mlflow_calls_not_timed")
        return False
    if getattr(send, "_lh_timed", False):
        return True

    def timed(method: str, url: str, *args: Any, **kwargs: Any) -> Any:
        from urllib.parse import urlsplit

        with span("mlflow", _mlflow_call_name(urlsplit(url).path)):
            return send(method, url, *args, **kwargs)

    timed._lh_timed = True  # type: ignore[attr-defined]
    rest_utils._get_http_response_with_retries = timed
    return True
