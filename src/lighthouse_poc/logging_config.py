"""The one way to log (X-113, ADR-057): JSON lines in the OpenTelemetry log data model.

``get_logger(name)`` gives the logger; a call is a **fixed event name** and **named fields**::

    LOG.info("job_queued", extra={"job_id": job.job_id})

A field must be listed in ``FIELDS``. One that is not is left out of the line, its *name* is listed in
``lighthouse.dropped_fields`` and the test run fails (``tests/conftest.py``, ``tests/test_logging_rule.py``), so
nothing disappears without a sign. Never a field for prompt or answer text, SQL text, an e-mail address, a token or
a session ID: every value and every exception message is also masked. Lines of a request or job carry ``trace_id``
and ``span_id`` (``telemetry``). The API and the worker write through a queue (``queued=True``), so a slow output
never holds a request up.
"""

from __future__ import annotations

import atexit
import json
import logging
import os
import queue
import re
import sys
import threading
import traceback
from datetime import datetime, timezone
from typing import Any, TextIO

from . import __version__, telemetry

FIELDS = frozenset(
    """
    access_mode access_ms access_outcome access_rule action activity added addresses agent agent_id agents
    application_version approval_record asset attempt attempts base_version cache_evict_reasons cache_evicted
    cache_hits cache_misses call_kind call_name calls case_id catalog check checks cli_error complete
    completion_tokens config connect_ms corrected correlation_id count dashboard_created dashboard_id database
    dataset dataset_version detail dialect dimensions direction dropped duration_ms duration_s endpoint environment
    error_category error_code error_type errors event events events_sent exit_code expected experiment experiments
    failed faults file format from_revision gateway gateway_ms gateway_route home_org_id http_method http_route
    http_status illustrative index input_count invocations job_id job_kind judge_base_url judge_model
    judge_model_uri kinds kpi_name kpi_value lakebase_ms latency_ms left listening lookback_hours migration_run_id
    mlflow_calls mlflow_ms mode model model_alias model_key model_service models new_version org_count org_id
    org_ids owned passed path permission previous previous_version principal_id principal_ids prompt_name
    prompt_tokens prompt_version provider published purpose queries queue_job_id rates reason reasons recording
    records records_added records_at_risk records_removed records_updated reference register_id removed replaced replacement_key requested
    requested_by retry_s returned reused roles route rows rows_changed rows_inserted run_id scenario schedule
    schema scorer served_model shares space_id sql_ms sql_statements statements status step steps store strategies
    table target timeout_s title to_org_id to_revision tool tool_calls tool_statuses tools top_k total_ms trace_id
    traces ttfb_ms undo_failures unreadable upgrade_id use_case use_case_id vector_queries verdict version versions
    warehouse_id web_dist what
    """.split()
)
# OpenTelemetry's semantic names where one exists; our own under one prefix where none does.
SEMANTIC = {
    "http_method": "http.request.method",
    "http_route": "http.route",
    "http_status": "http.response.status_code",
    "error_type": "error.type",
    "environment": "deployment.environment.name",
    "trace_id": "lighthouse.mlflow.trace_id",  # MLflow's trace, not the line's OpenTelemetry one
}
MAX_TEXT = 2000
QUEUE_SIZE = 10_000
_LIBRARIES = ("mlflow", "sqlalchemy", "alembic", "uvicorn", "uvicorn.error", "py.warnings")

_MASKS = [
    (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}"), r"\1 ***"),
    # key = value, "key": "value" and 'key': 'value' (X-88): the key may be part of a longer name (access_token),
    # quotes may be escaped (JSON inside JSON), and a message cut off inside the value is masked to its end
    (
        re.compile(
            r"(?is)((?:password|passwd|pwd|secret|token|api[_-]?key)(?:\\*[\"'])?\s*[=:]\s*)"
            r"(\\*[\"'])((?:(?!\2)(?:\\.|\\$|[^\\]))*)(\2|$)"
        ),
        r"\1\2***\4",
    ),
    (
        re.compile(
            r"(?i)((?:password|passwd|pwd|secret|token|api[_-]?key)(?:\\*[\"'])?\s*[=:]\s*)"
            # a bracket or brace is part of the value; only the ones that close the surrounding JSON are kept
            r"(?!\\*[\"']|\*\*\*(?![^\s&,;'\"}\]]))([^\s&,;'\"]*[^\s&,;'\"}\]])"
        ),
        r"\1***",
    ),
    (re.compile(r"(://[^:/\s]+:)[^@/\s]+@"), r"\1***@"),
    # starts only where a run of address characters starts: with \b instead, a long run was tried again at every
    # position (a minute for one long message)
    (re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), "<e-mail>"),
    (re.compile(r"\bdapi[0-9a-f]{20,}\b"), "<token>"),
]
# What a library puts into its error message that must not reach a log: the statement, its values, the input.
_STATEMENTS = re.compile(r"(?s)(\[SQL:|\[parameters:|\nLINE \d+:|== SQL ==|== SQL \().*")
_INPUT_VALUES = re.compile(r"input_value=.*?(?=, input_type=|\n|$)")


def mask(text: str) -> str:
    for pattern, replacement in _MASKS:
        text = pattern.sub(replacement, text)
    return text[:MAX_TEXT]


def scrub(message: str) -> str:
    """An exception's or a library's message without SQL text or input values, masked and bounded."""
    message = _STATEMENTS.sub("[statement left out]", message)
    return mask(_INPUT_VALUES.sub("input_value=***", message))


def _clean(value: Any) -> Any:
    if isinstance(value, (bool, int, float)) or value is None:
        return value
    if isinstance(value, str):
        return scrub(value)
    if isinstance(value, dict):
        return {str(k): _clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_clean(v) for v in value]
    return scrub(str(value))


_STANDARD = set(logging.LogRecord("", 0, "", 0, "", (), None).__dict__) | {"message", "asctime", "taskName"}


def unknown_fields(record: logging.LogRecord) -> list[str]:
    return sorted(k for k in record.__dict__ if k not in _STANDARD and k not in FIELDS and not k.startswith("_"))


def _exception(info: Any) -> dict[str, Any]:
    """Type, message and frames of the whole causal chain; source lines and values are left out."""
    frames: list[str] = []
    seen: set[int] = set()
    exc = info[1]
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        frames.append(f"{type(exc).__name__}: {scrub(str(exc))}")
        walked = traceback.StackSummary.extract(traceback.walk_tb(exc.__traceback__), lookup_lines=False)
        frames += [f"  {frame.filename}:{frame.lineno} {frame.name}" for frame in walked[-20:]]
        exc = exc.__cause__ or (None if exc.__suppress_context__ else exc.__context__)
    return {
        "exception.type": info[0].__name__,
        "exception.message": scrub(str(info[1])),
        "exception.stacktrace": "\n".join(frames)[: MAX_TEXT * 4],
    }


class JsonFormatter(logging.Formatter):
    """One record as one line of the OpenTelemetry log data model."""

    service = "lighthouse"

    def format(self, record: logging.LogRecord) -> str:
        ours = record.name.startswith(("lighthouse", "test"))
        attributes: dict[str, Any] = {}
        for name, value in record.__dict__.items():
            if name in FIELDS and name not in _STANDARD:
                attributes[SEMANTIC.get(name, f"lighthouse.{name}")] = _clean(value)
        if ours and (dropped := unknown_fields(record)):
            attributes["lighthouse.dropped_fields"] = dropped
        if record.exc_info and record.exc_info[0] is not None:
            attributes.update(_exception(record.exc_info))
        severity = {"DEBUG": 5, "INFO": 9, "WARNING": 13, "ERROR": 17, "CRITICAL": 21}
        line: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
            "severity_text": record.levelname,
            "severity_number": severity.get(record.levelname, 0),
            "body": record.getMessage() if ours else scrub(record.getMessage()),
            "scope": record.name,
        }
        if ids := telemetry.current_ids():
            line["trace_id"], line["span_id"] = ids
        line["resource"] = {"service.name": self.service, "service.version": __version__}
        line["attributes"] = attributes
        return json.dumps(line, ensure_ascii=False, default=str)


class LineHandler(logging.Handler):
    """Writes formatted lines to ``stream`` (the current ``sys.stderr`` when none). Queued: the line is built by the
    caller (where the trace context is) and written by one thread; a full queue drops lines and says how many."""

    def __init__(self, stream: TextIO | None = None, queued: bool = False, size: int = QUEUE_SIZE):
        super().__init__()
        self._stream = stream
        self.dropped = 0
        self._queue: queue.Queue[str | None] | None = queue.Queue(size) if queued else None
        self._writer: threading.Thread | None = None
        if queued:
            self._writer = threading.Thread(target=self._drain, name="log-writer", daemon=True)
            self._writer.start()

    def emit(self, record: logging.LogRecord) -> None:
        try:
            line = self.format(record)
            if self._queue is None or not (self._writer and self._writer.is_alive()):
                self._write(line)
                return
            try:
                self._queue.put_nowait(line)
            except queue.Full:
                self.dropped += 1
        except Exception:  # a log line must never break its caller
            self.handleError(record)

    def _write(self, line: str) -> None:
        stream = self._stream or sys.stderr
        stream.write(line + "\n")
        stream.flush()

    def _drain(self) -> None:
        assert self._queue is not None
        while True:
            line = self._queue.get()
            try:
                if line is None:
                    return
                if self.dropped:
                    count, self.dropped = self.dropped, 0
                    self._write(json.dumps({"severity_text": "WARNING", "body": "log_lines_dropped", "count": count}))
                self._write(line)
            except Exception:  # the output is gone: nothing left to tell it to
                pass
            finally:
                self._queue.task_done()

    def flush_lines(self) -> None:
        if self._queue is not None and self._writer and self._writer.is_alive():
            self._queue.join()

    def close(self) -> None:
        """Lines still waiting are written first (``logging.shutdown`` calls this at exit)."""
        if self._queue is not None and self._writer and self._writer.is_alive():
            self._queue.put(None)
            self._writer.join(timeout=5)
        super().close()


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)


def _ours(logger: logging.Logger) -> LineHandler | None:
    return next((h for h in logger.handlers if isinstance(h, LineHandler)), None)


def configure_logging(level: int = logging.INFO, *, queued: bool = False, service: str | None = None) -> logging.Logger:
    """The ``lighthouse_poc`` logger writing our format. ``queued`` is for the long-running processes (API, worker),
    which also send their libraries' messages through the same format."""
    telemetry.keep_mlflow_traces_apart()
    if os.environ.get("LIGHTHOUSE_LOG_SYNC"):
        queued = False
    JsonFormatter.service = service or os.environ.get("OTEL_SERVICE_NAME") or JsonFormatter.service
    logger = logging.getLogger("lighthouse_poc")
    logger.setLevel(level)
    handler = _ours(logger)
    if handler is None or (queued and handler._queue is None):
        if handler is not None:
            logger.removeHandler(handler)
        handler = LineHandler(queued=queued)
        handler.setFormatter(JsonFormatter())
        logger.addHandler(handler)
        if queued:
            atexit.register(handler.flush_lines)
    logger.propagate = False
    if queued:
        for name in _LIBRARIES:
            library = logging.getLogger(name)
            library.handlers = [h for h in library.handlers if not isinstance(h, logging.StreamHandler)]
            library.addHandler(handler)
            library.propagate = False
        access = logging.getLogger("uvicorn.access")  # paths with IDs and query strings; request_timing covers it
        access.handlers, access.propagate = [], False
        logging.captureWarnings(True)
    return logger


def flush_logs() -> None:
    handler = _ours(logging.getLogger("lighthouse_poc"))
    if handler is not None:
        handler.flush_lines()
