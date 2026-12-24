"""Copy the access tables of an existing workspace from the platform store to the operational store (PF8, ADR-047).

``lighthouse access store move`` runs this once per workspace, after ops revision ``ops_0004`` has made the tables and
before ``access.store`` is switched to ``ops``. It is a copy, never a move of the source: the platform tables stay as
they were (a way back is switching the setting back), and nothing is deleted anywhere.

- **Every row, checked.** The rows of each table are read from the source, written in batches (one statement for many
  rows) with ``ON CONFLICT DO NOTHING`` so a second run copies only what is missing, and then read back from the target:
  a row that is missing there fails the move (a unique index on the target that refuses a row is a missing row), and
  rows that differ are counted and shown.
- **Re-runnable.** A run that stopped halfway is run again. A row already in the target is left as it is, so changes
  people made there since are never overwritten; a *difference* after the first copy is therefore reported, not repaired.
- **Stop the app first** (its sessions and audit lines change while it runs): rows written to the source after the copy
  are not in the target. ``--dry-run`` only counts.
- **Nothing printed but counts.** No e-mail, name, session or identifier appears in the result or the log.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Sequence

from ..exceptions import LighthouseError
from .dialect import PostgresDialect

BATCH = 500

# table -> (columns, key columns), as ops revision ops_0004 and the platform chain (to 0035) have them
TABLES: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "organization": (
        ("org_id", "slug", "name", "status", "created_by", "created_at", "self_approval", "name_key"),
        ("org_id",),
    ),
    "principal": (
        (
            "principal_id",
            "kind",
            "email",
            "display_name",
            "status",
            "home_org_id",
            "owner_principal_id",
            "created_at",
            "last_sign_in_at",
            "email_key",
        ),
        ("principal_id",),
    ),
    "principal_identity": (
        ("issuer", "subject", "principal_id", "provider", "first_seen_at", "last_seen_at"),
        ("issuer", "subject"),
    ),
    "role_binding": (
        (
            "binding_id",
            "principal_id",
            "role",
            "scope_type",
            "scope_id",
            "source",
            "granted_by",
            "granted_at",
            "expires_at",
            "revoked_at",
            "revoked_by",
        ),
        ("binding_id",),
    ),
    "idp_group_mapping": (
        ("mapping_id", "issuer", "idp_group", "org_id", "role", "created_by", "created_at"),
        ("mapping_id",),
    ),
    "auth_session": (
        (
            "session_hash",
            "principal_id",
            "active_org_id",
            "provider",
            "issued_at",
            "last_seen_at",
            "expires_at",
            "revoked_at",
        ),
        ("session_hash",),
    ),
    "access_audit": (
        (
            "event_id",
            "occurred_at",
            "actor_principal_id",
            "action",
            "org_id",
            "target_type",
            "target_id",
            "outcome",
            "reason",
            "request_id",
        ),
        ("event_id",),
    ),
}


class AccessMoveError(LighthouseError):
    """The copy could not run, or a row did not arrive."""


@dataclass(frozen=True)
class TableCopy:
    table: str
    source: int  # rows in the platform store
    target_before: int  # rows already in the operational store
    written: int  # rows this run added
    missing: int  # source rows not in the target afterwards (0 when the copy is whole)
    differing: int  # rows in both that differ in a column

    @property
    def whole(self) -> bool:
        return self.missing == 0


@dataclass(frozen=True)
class MoveReport:
    tables: tuple[TableCopy, ...]
    dry_run: bool

    @property
    def whole(self) -> bool:
        return all(t.whole for t in self.tables)

    def lines(self) -> list[str]:
        if self.dry_run:
            return [
                f"{t.table}: source {t.source}, target {t.target_before}, to copy {max(t.source - t.target_before, 0)}"
                for t in self.tables
            ]
        return [
            f"{t.table}: source {t.source}, target before {t.target_before}, written {t.written}, "
            f"missing {t.missing}, differing {t.differing}"
            for t in self.tables
        ]


def _normal(value: Any) -> Any:
    """Equal values compare equal across stores: a time is UTC, a flag is a bool, a number is an int."""
    if isinstance(value, datetime):
        return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
    if isinstance(value, str) and value in ("true", "false"):
        return value == "true"
    return value


class AccessStoreMover:
    """``source_query`` reads the platform tables of ``source_schema`` (``catalog.schema``); ``target_query`` and
    ``target_execute`` read and write the operational schema ``target_schema``."""

    def __init__(
        self,
        source_query: Callable[[str], list[dict]],
        source_schema: str,
        target_query: Callable[[str], list[dict]],
        target_execute: Callable[[str], Any],
        target_schema: str,
        logger: logging.Logger,
        tables: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] | None = None,
    ):
        self._sq, self._ss = source_query, source_schema
        self._tq, self._te, self._ts = target_query, target_execute, target_schema
        self._logger, self._tables = logger, tables or TABLES
        self._dialect = PostgresDialect()

    # ------------------------------------------------------------------ sql
    def _literal(self, value: Any) -> str:
        if isinstance(value, datetime):
            stamp = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
            return f"{self._dialect.string(stamp.isoformat())}::timestamptz"
        return self._dialect.literal(value)

    def _read(self, query: Callable[[str], list[dict]], schema: str, table: str) -> list[dict]:
        columns = ", ".join(self._tables[table][0])
        return query(f"SELECT {columns} FROM {schema}.{table}")

    def _insert(self, table: str, rows: Sequence[dict]) -> str:
        columns, keys = self._tables[table]
        values = ", ".join("(" + ", ".join(self._literal(r.get(c)) for c in columns) + ")" for r in rows)
        return f"INSERT INTO {self._ts}.{table} ({', '.join(columns)}) VALUES {values} ON CONFLICT DO NOTHING"

    # ----------------------------------------------------------------- check
    def check_target(self) -> None:
        """The tables exist (ops revision ops_0004 applied); otherwise say what to run."""
        for table in self._tables:
            try:
                self._tq(f"SELECT 1 FROM {self._ts}.{table} LIMIT 1")
            except Exception as exc:  # the driver's own error type depends on the store
                raise AccessMoveError(
                    f"the operational store has no table {table}: run `lighthouse platform ops upgrade` "
                    "(revision ops_0004) first"
                ) from exc

    # ------------------------------------------------------------------ copy
    def move(self, dry_run: bool = False) -> MoveReport:
        self.check_target()
        copies = []
        for table, (_columns, keys) in self._tables.items():
            source = self._read(self._sq, self._ss, table)
            before = self._read(self._tq, self._ts, table)
            written = 0
            if not dry_run:
                have = {tuple(r[k] for k in keys) for r in before}
                fresh = [r for r in source if tuple(r[k] for k in keys) not in have]
                for start in range(0, len(fresh), BATCH):
                    self._te(self._insert(table, fresh[start : start + BATCH]))
                written = len(fresh)
            copies.append(self._compare(table, source, before, written, dry_run))
        report = MoveReport(tuple(copies), dry_run)
        self._logger.info("access_store_move", extra={"tables": len(copies), "rows": sum(t.source for t in copies)})
        return report

    def _compare(self, table: str, source: list[dict], before: list[dict], written: int, dry_run: bool) -> TableCopy:
        columns, keys = self._tables[table]
        if dry_run:
            return TableCopy(table, len(source), len(before), 0, 0, 0)
        after = {tuple(r[k] for k in keys): r for r in self._read(self._tq, self._ts, table)}
        missing = differing = 0
        for row in source:
            found = after.get(tuple(row[k] for k in keys))
            if found is None:
                missing += 1
            elif any(_normal(row.get(c)) != _normal(found.get(c)) for c in columns):
                differing += 1
        return TableCopy(table, len(source), len(before), written, missing, differing)
