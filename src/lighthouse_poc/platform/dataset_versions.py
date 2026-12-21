"""Dataset version content (DatasetStore port, R13 step 1; docs/portability.md port 5).

What a dataset looked like at a version, and which versions exist, without depending on a vendor's
table history. Two implementations:

  SqlSnapshotStore     portable: every version saved from the app writes its full record set to
                       ``<mkt>.eval_dataset_snapshot`` (Alembic 0008); reading a version is a SELECT.
  DeltaTimeTravel      Databricks only and optional: Delta ``DESCRIBE HISTORY`` / ``VERSION AS OF``
                       for versions saved before 0008 and for commits made outside the app.

Version references (``ref``) name where a version's content comes from: ``v3`` is the app's logical
version 3 read from our snapshot table, ``d12`` is Delta table version 12. A bare integer is a Delta
version (the API's earlier contract).

Snapshots are written best effort: a missing table (0008 not applied) is reported as SKIPPED and
never fails the save, because the dataset change itself already succeeded.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Callable, Iterable

from ..exceptions import ConfigurationError
from .dialect import DatabricksDialect, SqlDialect

_REF = re.compile(r"^(?:(v|d)(\d+)|(\d+))$")


@dataclass(frozen=True)
class VersionRef:
    kind: str  # "app" (own snapshot) | "delta" (vendor time travel)
    number: int

    @classmethod
    def parse(cls, value) -> "VersionRef":
        match = _REF.match(str(value).strip())
        if not match:
            raise ConfigurationError(f"invalid dataset version reference {str(value)[:20]!r} (use v<n> or d<n>)")
        prefix, number, bare = match.groups()
        if bare is not None:
            return cls("delta", int(bare))
        return cls("app" if prefix == "v" else "delta", int(number))

    def __str__(self) -> str:
        return f"{'v' if self.kind == 'app' else 'd'}{self.number}"


def record_key(record: dict) -> str:
    """Stable key of a record across versions: tags.case_id, else a hash of the inputs."""
    case_id = (record.get("tags") or {}).get("case_id")
    if case_id:
        return str(case_id)
    return "h:" + hashlib.sha256(json.dumps(record.get("inputs") or {}, sort_keys=True).encode()).hexdigest()[:16]


class DatasetVersionStore(ABC):
    """Port: the record content of each logical dataset version."""

    @abstractmethod
    def save(self, name: str, version: int, records: list[dict]) -> str:
        """Store the full record set of ``version``; returns "written" or "skipped: <reason>"."""

    @abstractmethod
    def load(self, name: str, version: int) -> list[dict] | None:
        """Records of ``version``, or None when no snapshot exists for it."""

    @abstractmethod
    def versions(self, name: str) -> set[int]:
        """Logical versions of ``name`` that have a snapshot."""


class NoSnapshots(DatasetVersionStore):
    """No snapshot table configured (no writer, or a profile without the platform)."""

    def save(self, name: str, version: int, records: list[dict]) -> str:
        return "skipped: no snapshot store configured"

    def load(self, name: str, version: int) -> list[dict] | None:
        return None

    def versions(self, name: str) -> set[int]:
        return set()


class SqlSnapshotStore(DatasetVersionStore):
    """Snapshots in ``<mkt>.eval_dataset_snapshot`` through any SQL warehouse (ANSI SQL + dialect literals)."""

    def __init__(
        self,
        table: str,
        query: Callable[[str], list[dict]],
        execute: Callable[[str], None],
        logger: logging.Logger,
        dialect: SqlDialect | None = None,
        clock: Callable[[], object] | None = None,
        batch_size: int = 200,
    ):
        from datetime import datetime, timezone

        self.table, self._query, self._execute, self.logger = table, query, execute, logger
        self.dialect = dialect or DatabricksDialect()
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self.batch_size = batch_size

    def save(self, name: str, version: int, records: list[dict]) -> str:
        lit = self.dialect.literal
        now = self._clock()
        seen: dict[str, dict] = {}
        for record in records:  # one row per key (the dataset's own rule)
            seen[record_key(record)] = record
        rows = [
            f"({lit(name)}, {lit(int(version))}, {lit(key)}, {lit(r.get('dataset_record_id'))}, "
            f"{lit(json.dumps(r.get('inputs') or {}, sort_keys=True))}, "
            f"{lit(json.dumps(r.get('expectations') or {}, sort_keys=True))}, "
            f"{lit(json.dumps(r.get('tags') or {}, sort_keys=True))}, {lit(now)})"
            for key, r in seen.items()
        ]
        try:
            self._execute(
                f"DELETE FROM {self.table} WHERE dataset_name = {lit(name)} AND dataset_version = {lit(int(version))}"
            )
            for start in range(0, len(rows), self.batch_size):
                self._execute(
                    f"INSERT INTO {self.table} (dataset_name, dataset_version, record_key, dataset_record_id, "
                    f"inputs_json, expectations_json, tags_json, captured_at) VALUES "
                    + ", ".join(rows[start : start + self.batch_size])
                )
        except Exception as exc:
            reason = f"snapshot table unavailable ({type(exc).__name__}); apply migration 0008"
            self.logger.warning(
                "dataset_snapshot_skipped",
                extra={
                    "dataset": name,
                    "dataset_version": version,
                    "error_type": type(exc).__name__,
                    "error_category": "dataset_snapshot",
                },
            )
            return f"skipped: {reason}"
        self.logger.info(
            "dataset_snapshot_written",
            extra={
                "dataset": name,
                "dataset_version": version,
                "records": len(rows),
                "kpi_name": "dataset_versions_with_own_snapshot",
                "kpi_value": 1,
            },
        )
        return "written"

    def load(self, name: str, version: int) -> list[dict] | None:
        lit = self.dialect.literal
        try:
            rows = self._query(
                f"SELECT record_key, dataset_record_id, inputs_json, expectations_json, tags_json "
                f"FROM {self.table} WHERE dataset_name = {lit(name)} AND dataset_version = {lit(int(version))} "
                f"ORDER BY record_key"
            )
        except Exception as exc:
            self.logger.warning(
                "dataset_snapshot_read_failed", extra={"dataset": name, "error_type": type(exc).__name__}
            )
            return None
        if not rows:
            return None
        return [
            {
                "dataset_record_id": r.get("dataset_record_id"),
                "inputs": _json(r.get("inputs_json")),
                "expectations": _json(r.get("expectations_json")),
                "tags": _json(r.get("tags_json")),
            }
            for r in rows
        ]

    def versions(self, name: str) -> set[int]:
        try:
            rows = self._query(
                f"SELECT DISTINCT dataset_version FROM {self.table} WHERE dataset_name = {self.dialect.literal(name)}"
            )
        except Exception:
            return set()  # table missing: no snapshots yet
        return {int(r["dataset_version"]) for r in rows}


class DeltaTimeTravel:
    """Databricks-only, optional: Delta table history for versions without an own snapshot."""

    def __init__(self, query: Callable[[str], list[dict]]):
        self._query = query

    def history(self, table: str) -> list[dict]:
        rows = self._query(f"DESCRIBE HISTORY {table}")
        return [
            {
                "delta_version": int(r["version"]),
                "timestamp": r.get("timestamp"),
                "operation": r.get("operation"),
                "user": r.get("userName"),
            }
            for r in rows
        ]

    def rows_at(self, table: str, delta_version: int) -> list[dict]:
        return self._query(
            f"SELECT dataset_record_id, inputs, expectations, tags FROM {table} VERSION AS OF {int(delta_version)}"
        )


def _json(value) -> dict:
    if value is None or value == "":
        return {}
    if isinstance(value, dict):
        return value
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def diff_records(before: Iterable[dict], after: Iterable[dict]) -> dict:
    """Records added, removed and changed between two record sets (matched by record_key)."""
    strip = lambda r: {k: r.get(k) or {} for k in ("inputs", "expectations", "tags")}
    old = {record_key(r): strip(r) for r in before}
    new = {record_key(r): strip(r) for r in after}
    common = old.keys() & new.keys()
    changed = [{"key": k, "before": old[k], "after": new[k]} for k in sorted(common) if old[k] != new[k]]
    return {
        "added": [dict(new[k], key=k) for k in sorted(new.keys() - old.keys())],
        "removed": [dict(old[k], key=k) for k in sorted(old.keys() - new.keys())],
        "changed": changed,
        "unchanged": len(common) - len(changed),
    }
