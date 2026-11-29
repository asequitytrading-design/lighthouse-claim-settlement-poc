"""SQL dialects of the PlatformStore port (R13, ADR-021, docs/portability.md port 4).

Every vendor-specific SQL construct the platform queries need is one method here, so the named
queries (``platform/queries.py``) stay ANSI and a new target (Postgres, Snowflake) is one new
subclass instead of edits across services. Chosen by ``platform.dialect`` in the profile
(default ``databricks``); code never branches on the vendor itself.

Only repository-controlled identifiers and validated values reach these methods; user text
goes through :meth:`SqlDialect.string`.
"""
from __future__ import annotations

import math
from abc import ABC, abstractmethod
from datetime import date, datetime
from typing import Any

from ..exceptions import ConfigurationError

_UNITS = {"HOURS": "hour", "DAYS": "day"}


class SqlDialect(ABC):
    """Vendor differences of the platform SQL, one method per construct."""

    name: str = "abstract"

    # ------------------------------------------------------------ literals
    @abstractmethod
    def string(self, value: str) -> str:
        """A string literal (escaping rules differ per vendor)."""

    def literal(self, value: Any) -> str:
        if value is None:
            return "NULL"
        if isinstance(value, bool):
            return "TRUE" if value else "FALSE"
        if isinstance(value, int):
            return str(value)
        if isinstance(value, float):
            if math.isnan(value) or math.isinf(value):
                raise ValueError("NaN/inf cannot be stored as a SQL literal")
            return repr(value)
        if isinstance(value, datetime):
            return f"TIMESTAMP {self.string(value.isoformat())}"
        if isinstance(value, date):
            return f"DATE {self.string(value.isoformat())}"
        return self.string(str(value))

    # ------------------------------------------------------------ expressions
    @abstractmethod
    def percentile(self, expr: str, q: float) -> str:
        """Approximate (or exact) percentile aggregate."""

    @abstractmethod
    def since(self, column: str, amount: int, unit: str) -> str:
        """Predicate: column within the last ``amount`` HOURS or DAYS."""

    @abstractmethod
    def arg_max(self, value: str, order: str) -> str:
        """Aggregate: value of the row with the largest ``order`` in the group."""

    def page(self, limit: int, offset: int = 0) -> str:
        limit, offset = int(limit), int(offset)
        return f"LIMIT {limit}" + (f" OFFSET {offset}" if offset else "")

    def latest_per(self, columns: str, relation: str, partition: str, order: str, where: str = "") -> str:
        """One row per ``partition`` (the latest by ``order``): a window subquery, valid everywhere."""
        where_sql = f" WHERE {where}" if where else ""
        return (f"SELECT {columns} FROM (SELECT {columns}, row_number() OVER (PARTITION BY {partition} "
                f"ORDER BY {order}) AS lh_rn FROM {relation}{where_sql}) lh_latest WHERE lh_rn = 1")

    def like_escape(self, prefix: str) -> str:
        """LIKE pattern for ``<prefix>_...`` with the underscore taken literally."""
        return self.string(prefix.replace("\\", "\\\\").replace("_", "\\_").replace("%", "\\%") + "\\_%")

    # ------------------------------------------------------------ catalog
    def tables_relation(self, catalog: str) -> str:
        """The information_schema tables relation for a catalog (database)."""
        return f"{catalog}.information_schema.tables"


class DatabricksDialect(SqlDialect):
    """Databricks SQL (Delta, Unity Catalog): backslash string escapes, percentile_approx, max_by."""

    name = "databricks"

    def string(self, value: str) -> str:
        return "'" + str(value).replace("\\", "\\\\").replace("'", "\\'") + "'"

    def percentile(self, expr: str, q: float) -> str:
        return f"percentile_approx({expr}, {float(q)})"

    def since(self, column: str, amount: int, unit: str) -> str:
        if unit not in _UNITS:
            raise ValueError(f"unit must be one of {sorted(_UNITS)}")
        return f"{column} >= current_timestamp() - INTERVAL {int(amount)} {unit}"

    def arg_max(self, value: str, order: str) -> str:
        return f"max_by({value}, {order})"


class PostgresDialect(SqlDialect):
    """PostgreSQL (RDS/Aurora, Lakebase): standard quoting, exact percentiles, DISTINCT ON-free arg max."""

    name = "postgres"

    def string(self, value: str) -> str:
        return "'" + str(value).replace("'", "''") + "'"

    def percentile(self, expr: str, q: float) -> str:
        return f"percentile_cont({float(q)}) WITHIN GROUP (ORDER BY {expr})"

    def since(self, column: str, amount: int, unit: str) -> str:
        if unit not in _UNITS:
            raise ValueError(f"unit must be one of {sorted(_UNITS)}")
        return f"{column} >= now() - interval '{int(amount)} {_UNITS[unit]}s'"

    def arg_max(self, value: str, order: str) -> str:
        return f"(array_agg({value} ORDER BY {order} DESC))[1]"

    def tables_relation(self, catalog: str) -> str:
        return "information_schema.tables"           # one database per connection


class SnowflakeDialect(SqlDialect):
    """Snowflake SQL: standard quoting, APPROX_PERCENTILE, MAX_BY, DATEADD."""

    name = "snowflake"

    def string(self, value: str) -> str:
        return "'" + str(value).replace("\\", "\\\\").replace("'", "''") + "'"

    def percentile(self, expr: str, q: float) -> str:
        return f"approx_percentile({expr}, {float(q)})"

    def since(self, column: str, amount: int, unit: str) -> str:
        if unit not in _UNITS:
            raise ValueError(f"unit must be one of {sorted(_UNITS)}")
        return f"{column} >= dateadd({_UNITS[unit]}, -{int(amount)}, current_timestamp())"

    def arg_max(self, value: str, order: str) -> str:
        return f"max_by({value}, {order})"


DIALECTS: dict[str, type[SqlDialect]] = {d.name: d for d in (DatabricksDialect, PostgresDialect, SnowflakeDialect)}


def dialect_named(name: str | None) -> SqlDialect:
    key = (name or "databricks").lower()
    if key not in DIALECTS:
        raise ConfigurationError(f"platform.dialect must be one of {sorted(DIALECTS)} (got {name!r})")
    return DIALECTS[key]()


def dialect_for(profile) -> SqlDialect:
    """The profile's dialect (``platform.dialect``; Databricks when unset)."""
    platform = getattr(profile, "platform", None)
    return dialect_named(getattr(platform, "dialect", None))
