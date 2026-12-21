"""Slowly changing dimension, type 2, on a main table (ADR-037): ``agent`` and ``org_resource``.

A change never updates a row in place. The current row is copied as the next row with the new values
(``valid_from`` = the change time), then one UPDATE makes that row current and closes the previous one
(``valid_to``), so a reader filtering ``is_current = TRUE`` sees exactly one row at every moment, also on a
warehouse without transactions. Retiring is such a change: ``status = 'retired'``, ``is_active = FALSE``,
``retired_at`` and ``retired_by`` set. Nothing is ever deleted.

Columns every SCD2 table carries (revision 0019): ``created_at``, ``updated_at``, ``retired_at``,
``retired_by``, ``is_active``, ``valid_from``, ``valid_to``, ``is_current``.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Sequence

SCD2_COLUMNS = ("is_active", "retired_at", "retired_by", "valid_from", "valid_to", "is_current")
CURRENT = "is_current = TRUE"
RETIRED = "retired"


def change_time() -> datetime:
    """The change's ``valid_from``: a Python time (not the database's now()), so both statements name the same row."""
    return datetime.now(timezone.utc)


class Scd2Change:
    """The two statements of one change to the current row of ``table`` identified by ``key``.

    ``columns`` are every column of the table; ``values`` the ones that change (literals are built here with the
    dialect's ``literal``); every other column is copied from the current row."""

    def __init__(self, table: str, key: Mapping[str, Any], columns: Sequence[str], literal: Callable[[Any], str]):
        self.table, self.key, self.columns, self.lit = table, dict(key), list(columns), literal

    def _where(self) -> str:
        return " AND ".join(f"{k} = {self.lit(v)}" for k, v in self.key.items())

    def statements(self, values: Mapping[str, Any], at: datetime, only_if: str | None = None) -> list[str]:
        """``only_if``: a condition on the current row (e.g. "some column differs"); without a match nothing changes."""
        stamp = self.lit(at)
        fixed = {"valid_from": stamp, "valid_to": "NULL", "is_current": "FALSE"}
        select = [fixed[c] if c in fixed else self.lit(values[c]) if c in values else c for c in self.columns]
        condition = f"{self._where()} AND {CURRENT}" + (f" AND ({only_if})" if only_if else "")
        copy = (
            f"INSERT INTO {self.table} ({', '.join(self.columns)})\n"
            f"SELECT {', '.join(select)} FROM {self.table} WHERE {condition}"
        )
        return [copy, self.flip(at)]

    def flip(self, at: datetime) -> str:
        """Make the row written at ``at`` current and close the one before it; nothing happens without that row."""
        stamp = self.lit(at)
        return (
            f"UPDATE {self.table} SET is_current = CASE WHEN valid_from = {stamp} THEN TRUE ELSE FALSE END, "
            f"valid_to = CASE WHEN valid_from = {stamp} THEN NULL ELSE {stamp} END\n"
            f"WHERE {self._where()} AND (is_current = TRUE OR valid_from = {stamp}) "
            f"AND EXISTS (SELECT 1 FROM {self.table} n WHERE {self._where_on('n')} AND n.valid_from = {stamp})"
        )

    def _where_on(self, alias: str) -> str:
        return " AND ".join(f"{alias}.{k} = {self.lit(v)}" for k, v in self.key.items())


def retire_values(actor: str | None, at: datetime) -> dict[str, Any]:
    return {
        "status": RETIRED,
        "is_active": False,
        "retired_at": at,
        "retired_by": (actor or "")[:200] or None,
        "updated_at": at,
    }


def new_row(at: datetime, status: str) -> dict[str, Any]:
    """The SCD2 columns of a first row."""
    retired = status == RETIRED
    return {
        "is_active": not retired,
        "retired_at": at if retired else None,
        "retired_by": None,
        "valid_from": at,
        "valid_to": None,
        "is_current": True,
    }


def bulk_change(
    table: str,
    key_columns: Sequence[str],
    columns: Sequence[str],
    scope: Callable[[str], str],
    values: Mapping[str, Any],
    at: datetime,
    literal: Callable[[Any], str],
) -> list[str]:
    """The same change to every current row ``scope`` selects (e.g. all releases of one agent), each keyed by
    ``key_columns``: one copy and one switch for all of them. The switch touches only the keys that got a new row,
    whatever ``scope`` said (the new rows may no longer match it). ``scope(prefix)`` writes the condition with its
    columns prefixed."""
    stamp = literal(at)
    fixed = {"valid_from": stamp, "valid_to": "NULL", "is_current": "FALSE"}
    select = [fixed[c] if c in fixed else literal(values[c]) if c in values else c for c in columns]
    copy = (
        f"INSERT INTO {table} ({', '.join(columns)})\n"
        f"SELECT {', '.join(select)} FROM {table} WHERE ({scope('')}) AND {CURRENT}"
    )
    same = " AND ".join(f"n.{k} = t.{k}" for k in key_columns)
    flip = (
        f"UPDATE {table} t SET is_current = CASE WHEN t.valid_from = {stamp} THEN TRUE ELSE FALSE END, "
        f"valid_to = CASE WHEN t.valid_from = {stamp} THEN NULL ELSE {stamp} END\n"
        f"WHERE (t.is_current = TRUE OR t.valid_from = {stamp}) "  # only keys that got a new row (below)
        f"AND EXISTS (SELECT 1 FROM {table} n WHERE {same} AND n.valid_from = {stamp})"
    )
    return [copy, flip]
