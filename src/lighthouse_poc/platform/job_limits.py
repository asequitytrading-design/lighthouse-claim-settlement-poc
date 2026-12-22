"""Background-job limits set by superadmins in the app (revision 0037, ADR-051, item X-68).

The profile's ``jobs`` section and ``worker.max_concurrent`` give the first limits; a saved limit replaces one value for
one kind (or, on the row ``*``, for every kind) in the API and in every worker within seconds, without a restart. An
empty value goes back to the profile. ``worker.max_concurrent`` applies when a worker next starts: a running worker
cannot resize its pool.
"""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Mapping

from .live import Live

TABLE = "job_limit"
ALL = "*"  # the row for every kind
VALUES = ("per_person", "per_org", "queued_per_person", "max_concurrent")
COLUMNS = ("kind", *VALUES, "updated_by", "updated_at")
# what a superadmin may set: a typo must not stop a platform (0) or open it to thousands of runs at once
RANGES: dict[str, tuple[int, int]] = {
    "per_person": (1, 100),
    "per_org": (1, 1000),
    "queued_per_person": (1, 1000),
    "max_concurrent": (1, 256),
}


class LimitsInvalid(ValueError):
    """Values that cannot be saved; ``fields`` says what is wrong with each (no value is saved)."""

    def __init__(self, fields: dict[str, str]):
        super().__init__("; ".join(f"{k}: {v}" for k, v in fields.items()))
        self.fields = fields


@dataclass(frozen=True)
class Limit:
    """Values saved for one kind; None: the profile's."""

    per_person: int | None = None
    per_org: int | None = None
    queued_per_person: int | None = None
    max_concurrent: int | None = None

    @property
    def empty(self) -> bool:
        return all(v is None for v in asdict(self).values())

    def as_dict(self) -> dict[str, int | None]:
        return asdict(self)


def parse_limit(kind: str, raw: Mapping[str, Any]) -> Limit:
    """Check entered values: whole numbers in ``RANGES``, empty for the profile's, ``max_concurrent`` only on ``*``."""
    wrong: dict[str, str] = {}
    values: dict[str, int | None] = {}
    unknown = sorted(set(raw) - set(VALUES))
    if unknown:
        wrong.update({name: "not a limit that can be set" for name in unknown})
    for name in VALUES:
        value = raw.get(name)
        if value is None or value == "":
            values[name] = None
            continue
        if isinstance(value, bool) or not (
            isinstance(value, int) or (isinstance(value, str) and value.strip().isdigit())
        ):
            wrong[name] = "a whole number, or empty for the deployment's value"
            continue
        number, (low, high) = int(value), RANGES[name]
        if not low <= number <= high:
            wrong[name] = f"between {low} and {high}"
            continue
        values[name] = number
    if kind != ALL and values.get("max_concurrent") is not None:
        wrong["max_concurrent"] = "set for every kind only: it is the size of a worker"
    if wrong:
        raise LimitsInvalid(wrong)
    return Limit(**values)


def _int(value: Any) -> int | None:
    return None if value is None else int(value)


class LiveJobLimits(Live):
    """The saved limits, by kind (``*``: every kind), read from the platform tables with a time to live."""

    def __init__(
        self,
        query: Callable[[str], list[dict]],
        table: Callable[[str], str],
        dialect: Any,
        logger: logging.Logger,
        **options: Any,
    ):
        self._query, self._table, self._dialect = query, table, dialect
        self.rows: dict[str, dict] = {}
        super().__init__(self._load, {}, logger, "job_limit", **options)

    def _load(self) -> dict[str, Limit]:
        rows = self._query(f"SELECT {', '.join(COLUMNS)} FROM {self._table(TABLE)}")
        self.rows = {r["kind"]: r for r in rows}
        return {r["kind"]: Limit(**{v: _int(r[v]) for v in VALUES}) for r in rows}

    def overrides(self) -> dict[str, dict[str, int]]:
        """``FairUse.overrides``: kind -> the values saved for it (empty ones left out)."""
        return {kind: {k: v for k, v in limit.as_dict().items() if v is not None} for kind, limit in self.get().items()}

    def statements(self, kind: str, limit: Limit, actor: str) -> list[str]:
        """Save one kind's values (every value empty: the row goes, back to the profile). Re-runnable."""
        table, q = self._table(TABLE), self._dialect.literal
        delete = f"DELETE FROM {table} WHERE kind = {q(kind)}"
        if limit.empty:
            return [delete]
        values = {**limit.as_dict(), "updated_by": actor, "updated_at": datetime.now(timezone.utc)}
        return [
            delete,
            f"INSERT INTO {table} (kind, {', '.join(values)}) VALUES ({q(kind)}, {', '.join(q(v) for v in values.values())})",
        ]


def live_job_limits(profile: Any, logger: logging.Logger, sql: tuple | None = None) -> LiveJobLimits | None:
    """The limits saved in the app, for a profile with platform tables; None without (the profile's values only)."""
    if getattr(profile, "platform", None) is None:
        return None
    from .dialect import dialect_for
    from .runtime import platform_names, platform_sql

    query = (sql or platform_sql(profile, logger))[0]
    quick = profile.platform.dialect == "postgres"
    # Never wait: the job service reads the limits while it holds a job's lock (claim, enqueue), so a slow or
    # unreachable platform store must not hold up a job. Readers get the last value; the table is read again in the
    # background. A save refreshes at once (``refresh``), and a worker reads it once when it starts (its size).
    return LiveJobLimits(
        query, platform_names(profile).table, dialect_for(profile), logger, ttl=15.0 if quick else 600.0, wait=False
    )
