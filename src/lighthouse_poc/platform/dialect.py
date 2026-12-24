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
import re
from abc import ABC, abstractmethod
from datetime import date, datetime
from typing import Any

from ..exceptions import ConfigurationError
from .sql import literal as databricks_literal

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
        if isinstance(value, (list, tuple)):
            return self.array([self.literal(v) for v in value])
        return self.string(str(value))

    def write_literal(self, value: Any) -> str:
        """A literal in the statements that write settings and the model catalog."""
        return self.literal(value)

    # ------------------------------------------------------------ capabilities (what a vendor's store can do)
    double_type: str = "DOUBLE"
    supports_time_travel: bool = False  # older table versions, and commits made outside the app (Delta)
    supports_vector_search: bool = False  # a managed vector index over a table
    supports_catalogs: bool = False  # tables are catalog.schema.table, listed with SHOW CATALOGS
    supports_delta_merge: bool = False  # MERGE ... WHEN NOT MATCHED BY SOURCE, LEFT ANTI JOIN
    binds_views: bool = False  # a view holds its columns: replacing one means dropping its dependents first
    quick_reads: bool = False  # a small read is cheap: settings tables are read often, and waited for at start

    def load_migration_support(self) -> None:
        """Whatever the vendor's package must register before Alembic runs."""
        return None

    def upsert(self, table: str, key: tuple[str, ...], values: tuple[str, ...], stamp: str, rows: list[tuple]) -> str:
        """Insert each row (its ``key`` then ``values``), or update ``values`` where the key exists; ``stamp`` is
        set to now either way. The table's primary key is ``key``."""
        columns = ", ".join((*key, *values, stamp))
        rendered = ",\n  ".join(
            "(" + ", ".join([*(self.write_literal(v) for v in row), self.now()]) + ")" for row in rows
        )
        updated = ", ".join(f"{c} = EXCLUDED.{c}" for c in (*values, stamp))
        return f"INSERT INTO {table} ({columns}) VALUES\n  {rendered}\nON CONFLICT ({', '.join(key)}) DO UPDATE SET {updated}"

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

    def round(self, expr: str, digits: int) -> str:
        """round(x, n); Postgres has it for NUMERIC only."""
        return f"round({expr}, {int(digits)})"

    def page(self, limit: int, offset: int = 0) -> str:
        limit, offset = int(limit), int(offset)
        return f"LIMIT {limit}" + (f" OFFSET {offset}" if offset else "")

    def latest_per(self, columns: str, relation: str, partition: str, order: str, where: str = "") -> str:
        """One row per ``partition`` (the latest by ``order``): a window subquery, valid everywhere."""
        where_sql = f" WHERE {where}" if where else ""
        return (
            f"SELECT {columns} FROM (SELECT {columns}, row_number() OVER (PARTITION BY {partition} "
            f"ORDER BY {order}) AS lh_rn FROM {relation}{where_sql}) lh_latest WHERE lh_rn = 1"
        )

    def like_escape(self, prefix: str) -> str:
        """LIKE pattern for ``<prefix>_...`` with the underscore taken literally."""
        return self.string(prefix.replace("\\", "\\\\").replace("_", "\\_").replace("%", "\\%") + "\\_%")

    # ------------------------------------------------------------ writers (sync / upsert)
    def now(self) -> str:
        return "current_timestamp"

    def current_user(self) -> str:
        return "current_user"

    def values(self, rows: list[str], alias: str) -> str:
        """A relation of literal rows: ``rows`` are "(a, b)" strings, ``alias`` is "s(col1, col2)"."""
        return "SELECT * FROM (VALUES " + ",\n  ".join(rows) + f") AS {alias}"

    def array(self, items: list[str], element_type: str = "TEXT") -> str:
        return f"ARRAY[{', '.join(items)}]" if items else f"CAST(ARRAY[] AS {element_type}[])"

    def distinct(self, left: str, right: str) -> str:
        """Null-safe inequality."""
        return f"{left} IS DISTINCT FROM {right}"

    # ------------------------------------------------------------ catalog
    def tables_relation(self, catalog: str) -> str:
        """The information_schema tables relation for a catalog (database)."""
        return f"{catalog}.information_schema.tables"

    def columns_relation(self, catalog: str) -> str:
        return f"{catalog}.information_schema.columns"

    # ------------------------------------------------------------ migrations (R13 step 6)
    # Revisions are written once in the authoring dialect (Databricks SQL, a fixed subset: see
    # docs/portability.md "Dialect-aware migrations"); ddl() turns one authored statement into
    # this target's statements. Constructs a target cannot translate fail closed (UnsupportedSql)
    # and need an explicit per_dialect() variant in the revision.
    alembic_name: str = "default"  # SQLAlchemy/Alembic dialect name for offline SQL
    transactional_ddl: bool = False  # one revision = one transaction when True
    qualified_schemas: bool = True  # migration placeholders carry the catalog
    supports_restore_points: bool = False  # table versions (Delta) before a migration
    base_table_types: tuple[str, ...] = ("BASE TABLE",)

    def ddl(self, statement: str) -> list[str]:
        raise UnsupportedSql(
            f"Migrations are not available for the {self.name} dialect yet (R13 step 6 covers databricks and postgres)"
        )

    def offline_preamble(self, catalog: str) -> str:
        return ""


class DatabricksDialect(SqlDialect):
    """Databricks SQL (Delta, Unity Catalog): backslash string escapes, percentile_approx, max_by."""

    name = "databricks"
    supports_time_travel = True
    supports_vector_search = True
    supports_catalogs = True
    supports_delta_merge = True

    def write_literal(self, value: Any) -> str:
        return databricks_literal(value)

    def load_migration_support(self) -> None:
        import databricks.sqlalchemy  # noqa: F401  registers the "databricks" Alembic impl

    def upsert(self, table: str, key: tuple[str, ...], values: tuple[str, ...], stamp: str, rows: list[tuple]) -> str:
        columns, given = (*key, *values, stamp), (*key, *values)
        rendered = ",\n  ".join("(" + ", ".join(self.write_literal(v) for v in row) + ")" for row in rows)
        matched = ", ".join(f"t.{c} = s.{c}" for c in values)
        return (
            f"MERGE INTO {table} t USING (SELECT * FROM VALUES\n  {rendered}\n"
            f"  AS v({', '.join(given)})) s\n"
            f"ON {' AND '.join(f't.{c} = s.{c}' for c in key)}\n"
            f"WHEN MATCHED THEN UPDATE SET {matched}, "
            f"t.{stamp} = current_timestamp()\n"
            f"WHEN NOT MATCHED THEN INSERT ({', '.join(columns)}) "
            f"VALUES ({', '.join(f's.{c}' for c in given)}, current_timestamp())"
        )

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

    def now(self) -> str:
        return "current_timestamp()"

    def current_user(self) -> str:
        return "current_user()"

    def values(self, rows: list[str], alias: str) -> str:
        return "SELECT * FROM VALUES " + ",\n  ".join(rows) + f" AS {alias}"

    def array(self, items: list[str], element_type: str = "STRING") -> str:
        return "array(" + ", ".join(items) + ")"

    def distinct(self, left: str, right: str) -> str:
        return f"NOT ({left} <=> {right})"

    alembic_name = "databricks"
    supports_restore_points = True
    base_table_types = ("MANAGED", "EXTERNAL")

    def ddl(self, statement: str) -> list[str]:
        return [statement]  # the authoring dialect: revisions run as written

    def offline_preamble(self, catalog: str) -> str:
        return f"USE CATALOG {catalog};\n"


class PostgresDialect(SqlDialect):
    """PostgreSQL (RDS/Aurora, Lakebase): standard quoting, exact percentiles, DISTINCT ON-free arg max."""

    name = "postgres"
    double_type = "DOUBLE PRECISION"
    binds_views = True
    quick_reads = True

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
        return "information_schema.tables"  # one database per connection

    def round(self, expr: str, digits: int) -> str:
        return f"round(CAST({expr} AS NUMERIC), {int(digits)})"

    def columns_relation(self, catalog: str) -> str:
        return "information_schema.columns"

    alembic_name = "postgresql"
    transactional_ddl = True  # a failed revision leaves nothing behind
    qualified_schemas = False  # CREATE SCHEMA takes no database name

    def ddl(self, statement: str) -> list[str]:
        return PostgresDdl(self).translate(statement)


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


class UnsupportedSql(ConfigurationError):
    """An authored migration statement this dialect cannot translate (needs a per_dialect variant)."""


_LITERAL = r"'(?:[^'\\]|\\.|'')*'"
# Databricks-only constructs that must not survive a translation (checked outside string literals)
_LEFTOVERS = {
    r"\bSTRING\b": "STRING type",
    r"TBLPROPERTIES": "TBLPROPERTIES",
    r"\bCLUSTER\s+BY\b": "CLUSTER BY",
    r"\b(ARRAY|MAP|STRUCT)\s*<": "complex type",
    r"percentile_approx": "percentile_approx",
    r"\bMERGE\s+INTO\b": "MERGE",
    r"\bsystem\.": "system tables",
    r"named_struct|collect_list|to_json": "Spark functions",
    r"\w\['": "map access",
    r"\bDESCRIBE\b|VERSION\s+AS\s+OF|\bRESTORE\b": "Delta time travel",
    r"\bUSE\s+CATALOG\b": "USE CATALOG",
    r"\bmax_by\b|\bmin_by\b": "max_by/min_by",
    r"ADD\s+COLUMNS|DROP\s+COLUMNS": "ADD/DROP COLUMNS",
}
_TYPES = [
    (r"^ARRAY<\s*STRING\s*>$", "TEXT[]"),
    (r"^ARRAY<\s*FLOAT\s*>$", "REAL[]"),
    (r"^ARRAY<\s*DOUBLE\s*>$", "DOUBLE PRECISION[]"),
    (r"^STRING$", "TEXT"),
    (r"^DOUBLE$", "DOUBLE PRECISION"),
    (r"^FLOAT$", "REAL"),
    (r"^TIMESTAMP$", "TIMESTAMPTZ"),
    (r"^(INT|BIGINT|SMALLINT|BOOLEAN|DATE)$", None),
]


def _scan(text: str, start: int = 0):
    """Yield (index, char) outside string literals ('..', with '' and backslash escapes)."""
    quote, i = False, start
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == "\\":
                i += 1
            elif ch == "'":
                if i + 1 < len(text) and text[i + 1] == "'":
                    i += 1
                else:
                    quote = False
        elif ch == "'":
            quote = True
        else:
            yield i, ch
        i += 1


def _split_top(text: str, sep: str = ",", angle: bool = False) -> list[str]:
    """Split on ``sep`` outside parentheses (and ``<>`` for types when ``angle``) and literals."""
    opens, closes = ("(<", ")>") if angle else ("(", ")")
    parts, depth, start = [], 0, 0
    for i, ch in _scan(text):
        if ch in opens:
            depth += 1
        elif ch in closes:
            depth -= 1
        elif ch == sep and depth == 0:
            parts.append(text[start:i])
            start = i + 1
    parts.append(text[start:])
    return [p.strip() for p in parts if p.strip()]


def _closing(text: str, open_at: int) -> int:
    """Index of the parenthesis closing the one at ``open_at``."""
    depth = 0
    for i, ch in _scan(text, open_at):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i
    raise UnsupportedSql("Unbalanced parentheses in migration SQL")


class PostgresDdl:
    """Databricks DDL/DML subset -> PostgreSQL (see docs/portability.md "Dialect-aware migrations")."""

    def __init__(self, dialect: "PostgresDialect"):
        self._d = dialect

    # ------------------------------------------------------------ helpers
    def _lit(self, literal: str) -> str:
        """A Databricks string literal ('..' with backslash escapes) as a Postgres literal."""
        body = literal[1:-1]
        out, i = [], 0
        while i < len(body):
            if body[i] == "\\" and i + 1 < len(body):
                out.append(body[i + 1])
                i += 2
            elif body[i] == "'" and i + 1 < len(body) and body[i + 1] == "'":
                out.append("'")
                i += 2
            else:
                out.append(body[i])
                i += 1
        return self._d.string("".join(out))

    def _strip_literals(self, sql: str) -> str:
        return re.sub(_LITERAL, "''", sql)

    def _check(self, statements: list[str], original: str) -> list[str]:
        for statement in statements:
            bare = self._strip_literals(statement)
            for pattern, label in _LEFTOVERS.items():
                if re.search(pattern, bare, flags=re.IGNORECASE):
                    raise UnsupportedSql(
                        f"postgres cannot run this migration statement ({label}); add a "
                        f"per_dialect(postgres=...) variant: {original.strip()[:120]}..."
                    )
        return statements

    def _type(self, type_sql: str) -> str:
        t = re.sub(r"\s+", " ", type_sql.strip()).upper()
        for pattern, target in _TYPES:
            if re.match(pattern, t):
                return target or t
        raise UnsupportedSql(f"postgres: no mapping for column type {type_sql!r}")

    def expression(self, sql: str) -> str:
        """Functions inside queries: percentile_approx, current_timestamp()/current_user()/current_date()."""
        sql = re.sub(r"\b(current_timestamp|current_user|current_date)\(\)", r"\1", sql, flags=re.IGNORECASE)
        out, pos = [], 0
        for m in re.finditer(r"\bpercentile_approx\s*\(", sql, flags=re.IGNORECASE):
            if m.start() < pos:
                continue
            close = _closing(sql, m.end() - 1)
            args = _split_top(sql[m.end() : close])
            if len(args) != 2:
                raise UnsupportedSql("percentile_approx with accuracy argument is not supported")
            out.append(sql[pos : m.start()])
            out.append(self._d.percentile(self.expression(args[0]), float(args[1])))
            pos = close + 1
        out.append(sql[pos:])
        return "".join(out)

    def _column(self, table: str, item: str) -> tuple[str, list[str]]:
        """One column definition -> (Postgres definition, COMMENT ON statements)."""
        comments = []
        m = re.search(rf"\s+COMMENT\s+({_LITERAL})\s*$", item, flags=re.IGNORECASE | re.DOTALL)
        if m:
            item = item[: m.start()]
        name, _, rest = item.strip().partition(" ")
        if m:
            comments.append(f"COMMENT ON COLUMN {table}.{name} IS {self._lit(m.group(1))}")
        generated = ""
        g = re.search(r"\s*GENERATED\s+ALWAYS\s+AS\s*\((.*)\)\s*$", rest, flags=re.IGNORECASE | re.DOTALL)
        if g:
            rest = rest[: g.start()]
            expr = g.group(1).strip()
            cast = re.fullmatch(r"CAST\((\w+)\s+AS\s+DATE\)", expr, flags=re.IGNORECASE)
            if not cast:
                raise UnsupportedSql(f"postgres: generated column expression {expr!r} needs a variant")
            # a stored generated column must be immutable: the date of the UTC instant
            generated = f" GENERATED ALWAYS AS (CAST(({cast.group(1)} AT TIME ZONE 'UTC') AS DATE)) STORED"
        not_null = ""
        n = re.search(r"\s+NOT\s+NULL\s*$", rest, flags=re.IGNORECASE)
        if n:
            rest, not_null = rest[: n.start()], " NOT NULL"
        return f"{name} {self._type(rest)}{not_null}{generated}", comments

    # ------------------------------------------------------------ statements
    def translate(self, statement: str) -> list[str]:
        s = statement.strip().rstrip(";")
        flags = re.IGNORECASE | re.DOTALL
        if m := re.fullmatch(rf"CREATE\s+SCHEMA\s+IF\s+NOT\s+EXISTS\s+(\S+)(?:\s+COMMENT\s+({_LITERAL}))?", s, flags):
            out = [f"CREATE SCHEMA IF NOT EXISTS {m.group(1)}"]
            if m.group(2):
                out.append(f"COMMENT ON SCHEMA {m.group(1)} IS {self._lit(m.group(2))}")
            return self._check(out, statement)
        if re.match(r"CREATE\s+(TABLE)\s+IF\s+NOT\s+EXISTS\s+", s, flags):
            return self._check(self._create_table(s), statement)
        if m := re.fullmatch(
            rf"CREATE\s+OR\s+REPLACE\s+VIEW\s+(\S+)(?:\s+COMMENT\s+({_LITERAL}))?\s+AS\s+(.*)", s, flags
        ):
            out = [f"CREATE OR REPLACE VIEW {m.group(1)} AS\n{self.expression(m.group(3))}"]
            if m.group(2):
                out.append(f"COMMENT ON VIEW {m.group(1)} IS {self._lit(m.group(2))}")
            return self._check(out, statement)
        if m := re.fullmatch(r"ALTER\s+TABLE\s+(\S+)\s+ADD\s+COLUMNS\s*\((.*)\)", s, flags):
            out = []
            for item in _split_top(m.group(2), angle=True):
                column, comments = self._column(m.group(1), item)
                out.append(f"ALTER TABLE {m.group(1)} ADD COLUMN IF NOT EXISTS {column}")
                out.extend(comments)
            return self._check(out, statement)
        if m := re.fullmatch(r"ALTER\s+TABLE\s+(\S+)\s+DROP\s+COLUMNS\s+IF\s+EXISTS\s*\((.*)\)", s, flags):
            return self._check(
                [f"ALTER TABLE {m.group(1)} DROP COLUMN IF EXISTS {c}" for c in _split_top(m.group(2))], statement
            )
        if re.match(r"(DROP\s+(TABLE|VIEW|SCHEMA|FUNCTION)|UPDATE|INSERT\s+INTO|DELETE\s+FROM)\b", s, flags):
            return self._check([self.expression(s)], statement)
        raise UnsupportedSql(
            f"postgres: no translation for this migration statement; add a "
            f"per_dialect(postgres=...) variant: {s[:120]}..."
        )

    def _create_table(self, s: str) -> list[str]:
        m = re.match(r"CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+(\S+)\s*\(", s, re.IGNORECASE)
        table = m.group(1)
        close = _closing(s, m.end() - 1)
        body, tail = s[m.end() : close], s[close + 1 :].strip()
        columns, after = [], []
        for item in _split_top(body, angle=True):
            if re.match(r"CONSTRAINT\b", item, re.IGNORECASE):
                columns.append(re.sub(r"\s+", " ", item))
                continue
            column, comments = self._column(table, item)
            columns.append(column)
            after.extend(comments)
        cluster = re.search(r"CLUSTER\s+BY\s*\(([^)]*)\)", tail, re.IGNORECASE)
        comment = re.search(rf"COMMENT\s+({_LITERAL})", tail, re.IGNORECASE | re.DOTALL)
        rest = tail
        for part in (cluster, comment):
            if part:
                rest = rest.replace(part.group(0), "", 1)
        rest = re.sub(r"TBLPROPERTIES\s*\((?:[^()']|" + _LITERAL + r")*\)", "", rest, flags=re.IGNORECASE).strip()
        if rest:
            raise UnsupportedSql(f"postgres: unsupported table option {rest[:80]!r} on {table}")
        out = [f"CREATE TABLE IF NOT EXISTS {table} (\n    " + ",\n    ".join(columns) + "\n)"]
        if comment:
            out.append(f"COMMENT ON TABLE {table} IS {self._lit(comment.group(1))}")
        out.extend(after)
        if cluster:
            # Liquid clustering columns are the dashboards' filters: an index serves the same reads
            cols = [c.strip() for c in cluster.group(1).split(",")]
            short = table.split(".")[-1]
            out.append(f"CREATE INDEX IF NOT EXISTS {short}_{'_'.join(cols)}_idx ON {table} ({', '.join(cols)})")
        return out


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


def changed_rows(result: Any) -> int | None:
    """How many rows a write changed, from its SQLAlchemy result; ``None`` when the database does not say.

    Postgres counts them on the result; a Databricks SQL warehouse answers a DML statement with a row of counts.
    """
    if getattr(result, "returns_rows", False):
        row = result.mappings().first()
        value = row.get("num_affected_rows") if row else None
        return None if value is None else int(value)
    count = getattr(result, "rowcount", -1)
    return count if count >= 0 else None
