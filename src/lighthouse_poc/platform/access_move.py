"""Copy the access tables of an existing workspace from the platform store to the operational store (PF8, ADR-047).

``lighthouse access store move`` runs this once per workspace, after ops revision ``ops_0004`` has made the tables and
**before** ``access.store`` is switched to ``ops``. It is a copy: the platform tables stay as they were (a way back is
switching the setting back, which also undoes what was changed in the operational store since: see the runbook), and
nothing is deleted from the source.

- **Compared by key, every row.** Source and target are read and compared row by row, by key. A row of the source that is
  not in the target is *missing*; a row in both that differs in a column (a person suspended or a role revoked in the
  platform store since the last copy) is *differing*; a row only in the target (a mapping removed in the platform store) is
  *extra*. Anything but zero fails the command, so a rehearsal that is out of date never reads as "every row arrived".
  ``--dry-run`` shows the same three counts and writes nothing.
- **Bringing the target up to date** is explicit: ``refresh`` writes the missing rows, overwrites the differing ones with
  the source's and removes the extra ones, so that the operational store equals the platform store again. Without it a
  row already in the target is never changed.
- **Never once the operational store is in use.** Once people sign in against it, it is the newer truth: copying again
  would bring back a suspension, a revoked role, a removed group mapping or a deleted invitation. The command refuses
  when the target holds a session or an audit line the source does not (nothing but the app writes those there), and
  the command line refuses when ``access.store`` is ``ops``.
- **Stop the app first**: rows written to the source after the copy are not in the target.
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
    """The copy could not run, or must not run."""


# a session and an audit line are written by the app only, so one the platform store does not have means that the
# operational store has been in use
IN_USE_TABLES = ("auth_session", "access_audit")


@dataclass(frozen=True)
class TableCopy:
    table: str
    source: int  # rows in the platform store
    target_before: int  # rows in the operational store before this run
    written: int  # rows this run added
    updated: int  # rows this run overwrote (refresh only)
    removed: int  # rows this run removed from the target (refresh only)
    missing: int  # source rows not in the target (after the run; before it on a dry run)
    differing: int  # rows in both that differ in a column (same)
    extra: int  # target rows the source does not have (same)

    @property
    def whole(self) -> bool:
        return self.missing == 0 and self.differing == 0 and self.extra == 0


@dataclass(frozen=True)
class MoveReport:
    tables: tuple[TableCopy, ...]
    dry_run: bool
    refresh: bool = False

    @property
    def whole(self) -> bool:
        return all(t.whole for t in self.tables)

    @property
    def pending(self) -> int:
        """Rows a run still has to write, overwrite or remove: 0 when the target equals the source."""
        return sum(t.missing + t.differing + t.extra for t in self.tables)

    def lines(self) -> list[str]:
        if self.dry_run:
            return [
                f"{t.table}: source {t.source}, target {t.target_before}, to copy {t.missing}, "
                f"to update {t.differing}, to remove {t.extra}"
                for t in self.tables
            ]
        return [
            f"{t.table}: source {t.source}, target before {t.target_before}, written {t.written}, "
            f"updated {t.updated}, removed {t.removed}; now missing {t.missing}, differing {t.differing}, "
            f"extra {t.extra}"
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

    def _rows(self, table: str, rows: Sequence[dict]) -> str:
        columns = self._tables[table][0]
        return ", ".join("(" + ", ".join(self._literal(r.get(c)) for c in columns) + ")" for r in rows)

    def _insert(self, table: str, rows: Sequence[dict], overwrite: bool = False) -> str:
        columns, keys = self._tables[table]
        sql = f"INSERT INTO {self._ts}.{table} ({', '.join(columns)}) VALUES {self._rows(table, rows)} "
        if not overwrite:
            return sql + "ON CONFLICT DO NOTHING"
        updates = ", ".join(f"{c} = EXCLUDED.{c}" for c in columns if c not in keys)
        return sql + f"ON CONFLICT ({', '.join(keys)}) DO UPDATE SET {updates}"

    def _delete(self, table: str, keys_: Sequence[tuple]) -> str:
        keys = self._tables[table][1]
        wanted = ", ".join("(" + ", ".join(self._literal(v) for v in key) + ")" for key in keys_)
        return f"DELETE FROM {self._ts}.{table} WHERE ({', '.join(keys)}) IN ({wanted})"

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

    def _key(self, table: str, row: dict) -> tuple:
        return tuple(row[k] for k in self._tables[table][1])

    def _diff(self, table: str, source: list[dict], target: list[dict]):
        """(missing source rows, differing source rows, extra target keys), compared by key."""
        columns = self._tables[table][0]
        found = {self._key(table, r): r for r in target}
        wanted = {self._key(table, r) for r in source}
        missing = [r for r in source if self._key(table, r) not in found]
        differing = [
            r
            for r in source
            if self._key(table, r) in found
            and any(_normal(r.get(c)) != _normal(found[self._key(table, r)].get(c)) for c in columns)
        ]
        extra = [k for k in found if k not in wanted]
        return missing, differing, extra

    def in_use(self) -> list[str]:
        """The tables whose rows only the app writes that hold a row the source does not have."""
        used = []
        for table in IN_USE_TABLES:
            if table in self._tables:
                source = self._read(self._sq, self._ss, table)
                if self._diff(table, source, self._read(self._tq, self._ts, table))[2]:
                    used.append(table)
        return used

    # ------------------------------------------------------------------ copy
    def move(self, dry_run: bool = False, refresh: bool = False) -> MoveReport:
        self.check_target()
        used = self.in_use()
        if used:
            raise AccessMoveError(
                "the operational store is in use (it holds sessions or audit lines the platform store does not have): "
                "copying again would bring back what people suspended, revoked or removed there, so nothing was "
                "changed. If it only holds the leftovers of a rehearsal, empty it before the switch: `lighthouse "
                "platform ops downgrade --to ops_0003`, then `lighthouse platform ops upgrade` (drops and makes the "
                "seven access tables again, and the prompt index, which the next check fills again), then copy"
            )
        copies = []
        for table in self._tables:
            source = self._read(self._sq, self._ss, table)
            before = self._read(self._tq, self._ts, table)
            missing, differing, extra = self._diff(table, source, before)
            written = updated = removed = 0
            if not dry_run:
                try:
                    if refresh:  # first, so that a unique index never refuses a row because of one that is going away
                        for start in range(0, len(extra), BATCH):
                            self._te(self._delete(table, extra[start : start + BATCH]))
                        removed = len(extra)
                        for start in range(0, len(differing), BATCH):
                            self._te(self._insert(table, differing[start : start + BATCH], overwrite=True))
                        updated = len(differing)
                    for start in range(0, len(missing), BATCH):
                        self._te(self._insert(table, missing[start : start + BATCH]))
                    written = len(missing)
                except Exception as exc:  # the driver's own error type depends on the store
                    raise AccessMoveError(
                        f"the operational store refused a write to {table} ({type(exc).__name__}); what was written "
                        "before it stays, nothing was removed from the platform store: fix the cause and run the "
                        "command again (it continues where it stopped)"
                    ) from exc
                missing, differing, extra = self._diff(table, source, self._read(self._tq, self._ts, table))
            copies.append(
                TableCopy(
                    table, len(source), len(before), written, updated, removed, len(missing), len(differing), len(extra)
                )
            )
        report = MoveReport(tuple(copies), dry_run, refresh)
        self._logger.info("access_store_move", extra={"count": len(copies), "rows": sum(t.source for t in copies)})
        return report

    def counts(self) -> dict[str, tuple[int | None, int | None]]:
        """(platform rows, operational rows) per table; ``None`` where a store cannot be read."""

        def n(query: Callable[[str], list[dict]], schema: str, table: str) -> int | None:
            try:
                return int(query(f"SELECT count(*) AS n FROM {schema}.{table}")[0]["n"])
            except Exception:  # a store that is not set up or not reachable
                return None

        return {t: (n(self._sq, self._ss, t), n(self._tq, self._ts, t)) for t in self._tables}
