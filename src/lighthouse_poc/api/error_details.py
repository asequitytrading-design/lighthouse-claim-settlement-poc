"""Admin error details behind a notice (ADR-023 with ADR-028, item AC7).

A failure reaches people as a catalogued notice with a reference. Behind it the server keeps, for a
limited time and in memory only, what an administrator needs to act: the actual error (type and
message of each cause), the last traceback lines and the log lines of the same request. Only a person
holding ``error.details.view`` for the organization the request ran in (superadmins: every one) can
open them, also when access control only audits; with access control off they stay in the server log.

Nothing here is written to a table. Secrets are masked before anything is kept (bearer tokens,
``password=``/``secret=``/``token=`` values, connection-string passwords, e-mail addresses).
"""

from __future__ import annotations

import contextvars
import logging
import re
import threading
import traceback
from collections import OrderedDict
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone

MAX_ENTRIES = 500
MAX_LOG_LINES = 50
MAX_TRACE_LINES = 40
MAX_TEXT = 2000
TTL = timedelta(hours=24)

_MASKS = [
    (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}"), r"\1 ***"),
    (
        re.compile(r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key|client[_-]?secret)(\s*[=:]\s*)([^\s&,;'\"]+)"),
        r"\1\2***",
    ),
    (re.compile(r"(://[^:/\s]+:)[^@/\s]+@"), r"\1***@"),
    (re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), "<e-mail>"),
    (re.compile(r"\bdapi[0-9a-f]{20,}\b"), "<token>"),
]
_SKIP_EXTRA = {
    "args",
    "msg",
    "levelname",
    "levelno",
    "pathname",
    "filename",
    "module",
    "exc_info",
    "exc_text",
    "stack_info",
    "lineno",
    "funcName",
    "created",
    "msecs",
    "relativeCreated",
    "thread",
    "threadName",
    "processName",
    "process",
    "name",
    "message",
    "taskName",
    "asctime",
}
_SENSITIVE_KEYS = re.compile(r"(?i)(email|token|secret|password|prompt|response|content|body|cookie|authorization)")


def mask(text: str) -> str:
    for pattern, replacement in _MASKS:
        text = pattern.sub(replacement, text)
    return text[:MAX_TEXT]


# The log lines of the request being served (a fresh list per request, see RequestLogCapture).
_lines: contextvars.ContextVar[list[str] | None] = contextvars.ContextVar("lighthouse_request_log", default=None)


class RequestLogHandler(logging.Handler):
    """Copies every log record of the current request into its list (masked, bounded)."""

    def emit(self, record: logging.LogRecord) -> None:
        lines = _lines.get()
        if lines is None or len(lines) >= MAX_LOG_LINES:
            return
        try:
            extras = " ".join(
                f"{k}={v}"
                for k, v in record.__dict__.items()
                if k not in _SKIP_EXTRA
                and not k.startswith("_")
                and not _SENSITIVE_KEYS.search(k)
                and isinstance(v, (str, int, float, bool))
            )
            when = datetime.fromtimestamp(record.created, timezone.utc).strftime("%H:%M:%S.%f")[:-3]
            lines.append(mask(f"{when} {record.levelname} {record.name} {record.getMessage()} {extras}".strip()))
        except Exception:  # a log line must never break the request
            self.handleError(record)


class RequestLogCapture:
    """Pure ASGI middleware, installed outermost: a new log list for each HTTP request."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") == "http":
            _lines.set([])
        await self.app(scope, receive, send)


@dataclass(frozen=True)
class ErrorDetail:
    reference: str
    occurred_at: str
    code: str
    status: int
    method: str
    path: str
    org_id: str | None
    principal_id: str | None
    error: list[str] = field(default_factory=list)  # "Type: message" for the error and each cause
    traceback: list[str] = field(default_factory=list)
    log_lines: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return asdict(self)


def _causes(exc: BaseException | None) -> list[str]:
    seen, out = set(), []
    while exc is not None and id(exc) not in seen and len(out) < 6:
        seen.add(id(exc))
        out.append(mask(f"{type(exc).__module__}.{type(exc).__name__}: {exc}"))
        exc = exc.__cause__ or exc.__context__
    return out


class ErrorDetailsStore:
    """Bounded, time-limited, in-memory store of details by reference (per app process)."""

    def __init__(self, max_entries: int = MAX_ENTRIES, ttl: timedelta = TTL):
        self.max_entries, self.ttl = max_entries, ttl
        self._items: OrderedDict[str, tuple[datetime, ErrorDetail]] = OrderedDict()
        self._lock = threading.Lock()

    def record(
        self,
        reference: str,
        exc: BaseException | None,
        *,
        code: str,
        status: int,
        method: str,
        path: str,
        org_id: str | None,
        principal_id: str | None,
        with_traceback: bool = True,
    ) -> ErrorDetail:
        trace: list[str] = []
        if exc is not None and with_traceback:
            lines = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)).splitlines()
            trace = [mask(line) for line in lines[-MAX_TRACE_LINES:]]
        now = datetime.now(timezone.utc)
        detail = ErrorDetail(
            reference,
            now.isoformat(timespec="seconds"),
            code,
            status,
            method,
            path,
            org_id,
            principal_id,
            _causes(exc),
            trace,
            list(_lines.get() or []),
        )
        with self._lock:
            self._items[reference] = (now, detail)
            self._items.move_to_end(reference)
            while len(self._items) > self.max_entries:
                self._items.popitem(last=False)
        return detail

    def get(self, reference: str) -> ErrorDetail | None:
        with self._lock:
            item = self._items.get(reference)
            if item is None:
                return None
            if datetime.now(timezone.utc) - item[0] > self.ttl:
                del self._items[reference]
                return None
            return item[1]

    def __len__(self) -> int:
        return len(self._items)


def install_request_log_capture(app, store: ErrorDetailsStore) -> None:
    """Call last in create_app, so the capture wraps every other middleware."""
    # "lighthouse_poc" does not propagate (logging_config), so it gets its own copy of the handler
    for logger in (logging.getLogger(), logging.getLogger("lighthouse_poc")):
        if not any(isinstance(h, RequestLogHandler) for h in logger.handlers):
            logger.addHandler(RequestLogHandler(level=logging.INFO))
    app.add_middleware(RequestLogCapture)
    app.state.error_details = store
