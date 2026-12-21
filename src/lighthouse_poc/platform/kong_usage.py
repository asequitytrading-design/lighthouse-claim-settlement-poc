"""UsageSource ``kong_log`` (item B3, ADR-039): Kong's call log -> ``gateway_usage``.

Kong appends one JSON line per call to a file and never waits for us; this reads what is new since the last time, so
calls made while Nebula was down arrive later. Re-reading is harmless: a request ID is stored once.

Who called is taken from what Kong checked, not from what the caller says: an agent's key leads to its consumer, whose
tags name the agent and its organization. Only the platform's own consumer may attribute calls through headers
(``X-Lighthouse-Tags``). The prompt an agent reports (``X-Nebula-Prompt``) is stored as reported. Headers, prompts and
answers are never stored.
"""

from __future__ import annotations

import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from ..exceptions import ConfigurationError
from .gateway_admin import MANAGED_TAG
from .naming import PlatformNames
from .usage_source import UsageSource, UsageSyncResult

BATCH = 200
CHUNK_BYTES = 8 * 1024 * 1024  # one read; the next follows until the file's end
TEXT = (
    "gateway_request_id",
    "event_id",
    "use_case_id",
    "purpose",
    "environment",
    "activity",
    "prompt_version",
    "run_id",
    "model_key",
    "model_service",
    "destination_model",
    "api_type",
    "requester",
    "org_id",
    "agent_id",
    "prompt_name",
)
NUMBERS = {
    "status_code": "INT",
    "latency_ms": "BIGINT",
    "time_to_first_byte_ms": "BIGINT",
    "input_tokens": "BIGINT",
    "output_tokens": "BIGINT",
    "total_tokens": "BIGINT",
}
_PROMPT = re.compile(r"^\s*([\w.\-/]{1,300})@([\w.\-]{1,40})\s*$")


def row_of(line: dict) -> dict | None:
    """One log line as a gateway_usage row. None: not a model call, or a caller Kong did not know."""
    request, route = line.get("request") or {}, line.get("route") or {}
    consumer = line.get("consumer") or {}
    status = (line.get("response") or {}).get("status")
    if not request.get("id") or not route.get("name") or not consumer.get("username") or not line.get("started_at"):
        return None
    headers = {str(k).lower(): v for k, v in (request.get("headers") or {}).items()}
    tags = dict(t.split(":", 1) for t in consumer.get("tags") or () if ":" in t)
    ours = MANAGED_TAG in (consumer.get("tags") or ())
    said = {} if ours else _tags(headers.get("x-lighthouse-tags"))
    proxy = (line.get("ai") or {}).get("proxy") or {}
    usage, meta, times = proxy.get("usage") or {}, proxy.get("meta") or {}, line.get("latencies") or {}
    model = meta.get("response_model")
    model = model if model and model != "UNSPECIFIED" else None
    prompt = _PROMPT.match(_one(headers.get("x-nebula-prompt")) or "")
    row = {
        "gateway_request_id": str(request["id"]),
        "event_time": datetime.fromtimestamp(line["started_at"] / 1000, timezone.utc).replace(tzinfo=None),
        "event_id": said.get("lh_event_id"),
        "use_case_id": said.get("lh_use_case"),
        "purpose": "app" if ours else said.get("lh_purpose"),
        "environment": tags.get("nebula-env") if ours else said.get("lh_environment"),
        "activity": "agent" if ours else said.get("lh_activity"),
        "prompt_version": prompt[2] if prompt else said.get("lh_prompt_version"),
        "run_id": said.get("lh_run_id"),
        "model_key": said.get("lh_model_key") or route["name"],
        "model_service": route["name"],
        "destination_model": model,
        "api_type": "embeddings"
        if str(request.get("uri") or "").split("?")[0].endswith("/embeddings")
        else "chat/completions",
        "requester": consumer["username"],
        "org_id": tags.get("org") if ours else (said.get("lh_org") or _one(headers.get("x-lighthouse-org"))),
        "agent_id": tags.get("agent") if ours else None,
        "prompt_name": prompt[1] if prompt else None,
        "status_code": _int(status),
        "latency_ms": _int(times.get("request")),
        "time_to_first_byte_ms": _int(times.get("proxy")),
        "input_tokens": _int(usage.get("prompt_tokens")) or 0,
        "output_tokens": _int(usage.get("completion_tokens")) or 0,
        "total_tokens": _int(usage.get("total_tokens")) or 0,
    }
    return {c: v.replace("\x00", "") if isinstance(v, str) else v for c, v in row.items()}  # Postgres takes no NUL


def _one(value: Any) -> str | None:
    """A header sent twice is a list in Kong's log; the first counts."""
    value = value[0] if isinstance(value, list) and value else value
    return str(value)[:300] if isinstance(value, (str, int)) else None


def _tags(value: Any) -> dict[str, str]:
    value = value[0] if isinstance(value, list) and value else value
    try:
        parsed = json.loads(value) if isinstance(value, str) else {}
    except ValueError:
        return {}
    return {str(k): str(v)[:300] for k, v in parsed.items()} if isinstance(parsed, dict) else {}


def _int(value: Any) -> int | None:
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0 else None


class LogFile:
    """The lines added since the last read. A rotated or emptied file is read from its start."""

    def __init__(self, path: Path):
        self.path = path
        self._offset, self._next, self._file = 0, 0, None

    def read(self) -> list[bytes]:
        with self.path.open("rb") as handle:
            found = os.fstat(handle.fileno())
            if found.st_ino != self._file or found.st_size < self._offset:
                self._offset, self._file = 0, found.st_ino
            handle.seek(self._offset)
            data = handle.read(CHUNK_BYTES)
        end = data.rfind(b"\n") + 1  # an unfinished last line waits for the next read
        if not end and len(data) == CHUNK_BYTES:
            end = len(data)  # one line longer than a whole read: never stuck on it
        self._next = self._offset + end
        return data[:end].split(b"\n") if end else []

    def done(self) -> None:
        """The lines of the last read are stored."""
        self._offset = self._next


class KongLogUsage(UsageSource):
    key, label = "kong_log", "Kong's call log"

    def __init__(
        self,
        names: PlatformNames,
        logger: logging.Logger,
        lookback_hours: int = 48,
        path: str | None = None,
        dialect: str = "postgres",
    ):
        super().__init__(names, logger, lookback_hours)
        if not path:
            raise ConfigurationError("platform.usage_log is required when platform.usage_source is kong_log")
        from .dialect import dialect_named

        self.log, self.dialect = LogFile(Path(path)), dialect_named(dialect)

    def insert_sql(self, rows: list[dict]) -> str:
        q, columns = self.dialect.literal, ("event_time", *TEXT, *NUMBERS)
        values = [f"({', '.join(q(r[c]) for c in columns)})" for r in rows]
        typed = [
            "CAST(s.event_time AS TIMESTAMP)",
            *(f"s.{c}" for c in TEXT),
            *(f"CAST(s.{c} AS {kind})" for c, kind in NUMBERS.items()),
        ]
        typed[columns.index("use_case_id")] = "coalesce(s.use_case_id, a.use_case_id)"
        return (
            f"INSERT INTO {self.target} ({', '.join(columns)}, synced_at)\n"
            f"SELECT {', '.join(typed)}, {self.dialect.now()}\n"
            f"FROM ({self.dialect.values(values, 's(' + ', '.join(columns) + ')')}) s\n"
            f"LEFT JOIN {self.names.table('agent')} a ON a.agent_id = s.agent_id AND a.is_current = TRUE\n"
            f"WHERE NOT EXISTS (SELECT 1 FROM {self.target} g WHERE g.gateway_request_id = s.gateway_request_id)"
        )

    def sync(self, engine: Any) -> UsageSyncResult:
        if not self.log.path.exists():
            detail = f"SKIPPED: {self.label} is not there yet ({self.log.path})"
            self.logger.info("gateway_usage_sync_skipped", extra={"reason": detail})
            return UsageSyncResult("skipped", 0, detail)
        stored = unreadable = unknown = 0
        newest = None
        while True:
            lines = self.log.read()
            if not lines:
                break
            rows: dict[str, dict] = {}
            for raw in lines:
                try:
                    line = json.loads(raw)
                    row = row_of(line)
                except (ValueError, TypeError, AttributeError, OverflowError, OSError):
                    unreadable += bool(raw.strip())
                    continue
                if row is None:
                    unknown += 1
                else:
                    rows[row["gateway_request_id"]] = row
            stored += self._store(engine, list(rows.values()))
            self.log.done()  # only after they are stored: a failure reads them again
            newest = max((r["event_time"] for r in rows.values()), default=newest)
        if stored or unreadable:
            delay = (datetime.now(timezone.utc).replace(tzinfo=None) - newest).total_seconds() if newest else None
            self.logger.info(
                "gateway_usage_synced",
                extra={
                    "reason": f"{stored} stored, {unknown} without a known caller, {unreadable} unreadable lines",
                    "kpi_name": "gateway_log_delay",
                    "kpi_value": round(delay, 1) if delay is not None else None,
                },
            )
        return UsageSyncResult(
            "synced",
            stored,
            f"{self.label} -> {self.target}: {stored} new rows"
            + (f", {unreadable} unreadable lines" if unreadable else ""),
        )

    def _store(self, engine: Any, rows: list[dict]) -> int:
        from sqlalchemy import text

        if not rows:
            return 0
        stored = 0
        with engine.connect() as connection:
            newest = connection.execute(text(f"SELECT max(event_time) FROM {self.target}")).scalar()
            if newest is not None:  # after a restart the whole file is read: skip the old part
                oldest = newest.replace(tzinfo=None) - timedelta(hours=self.lookback_hours)
                rows = [r for r in rows if r["event_time"] >= oldest]
            for at in range(0, len(rows), BATCH):
                result = connection.execute(text(self.insert_sql(rows[at : at + BATCH]).replace(":", "\\:")))
                stored += max(int(getattr(result, "rowcount", 0) or 0), 0)
        return stored


def collect_every(source: UsageSource, engine: Callable[[], Any], seconds: float, logger: logging.Logger, stop=None):
    """Read the log on a background thread; a failure is logged once per kind and tried again."""
    import threading

    stop = stop or threading.Event()

    def loop():
        failing = None
        while True:
            try:
                source.sync(engine())
                failing = None
            except Exception as exc:
                if type(exc).__name__ != failing:
                    failing = type(exc).__name__
                    logger.warning("gateway_usage_sync_failed", extra={"error_type": failing})
            if stop.wait(seconds):
                return

    thread = threading.Thread(target=loop, name="usage-collect", daemon=True)
    thread.start()
    return thread
