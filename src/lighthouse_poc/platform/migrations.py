"""Schema migrations for the AI Marketplace data platform: Alembic on the platform's SQL store.

Why Alembic (ADR-012): versioned revisions with upgrade/downgrade, a revision graph, history and
offline SQL rendering, in Python like the rest of the POC.

Dialects (R13 step 6, ADR-021): revisions are written once in the authoring dialect (Databricks
SQL, a fixed subset) and ``run_sql`` turns each statement into the target's SQL through the
profile's dialect (``platform/dialect.py``: Databricks runs it as written, Postgres translates).
A statement a target cannot translate fails closed; the revision then gives an explicit
``per_dialect(...)`` variant (or ``None`` = not applicable there, with the reason).

Databricks specifics:
- DDL is not transactional on Delta. Each revision runs on its own and its statements are
  written to be re-runnable (IF NOT EXISTS / IF EXISTS), so a revision that failed half-way can
  simply be applied again. (Postgres: each revision is one transaction.)
- Restore points: before an upgrade or downgrade the runner records every platform table's
  current Delta version in `schema_migration_audit`; `restore_statements()` returns the
  `RESTORE TABLE ... TO VERSION AS OF` commands that undo a data migration. Targets without
  table versions report the restore points as SKIPPED (use the database's backups / PITR).
- Revisions use placeholders ({catalog}, {mkt}, {obs}, {kn}, {clm}) so one revision serves every
  environment and personal dev prefix.
- Concurrency: run migrations from one place at a time (the setup notebook or a job with
  max_concurrent_runs: 1); Delta has no advisory locks.
"""

from __future__ import annotations

import io
import logging
import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

from ..exceptions import ConfigurationError, LighthouseError
from ..logging_config import get_logger
from .dialect import DatabricksDialect, SqlDialect
from .naming import PlatformNames

SCRIPT_LOCATION = Path(__file__).with_name("alembic")
VERSION_TABLE = "alembic_version"
_MISSING = object()


class MigrationError(LighthouseError):
    """A schema migration could not be applied or inspected."""


@dataclass(frozen=True)
class PerDialect:
    """A statement written per dialect. A missing dialect fails closed; ``None`` = not applicable
    there (``reason`` is logged and shown in offline SQL)."""

    variants: Mapping[str, str | Sequence[str] | None]
    reason: str = ""


def per_dialect(reason: str = "", **variants: str | Sequence[str] | None) -> PerDialect:
    return PerDialect(dict(variants), reason)


def render(statement: str, names: PlatformNames, dialect: SqlDialect | None = None) -> str:
    """Fill the {catalog}/{mkt}/{obs}/{kn}/{clm} placeholders of a revision statement."""
    qualified = (dialect or DatabricksDialect()).qualified_schemas
    try:
        return statement.format(**names.sql_names(qualified=qualified))
    except (KeyError, IndexError) as exc:
        raise ConfigurationError(f"Unknown placeholder in migration SQL: {exc}") from exc


def statements_for(statement: str | PerDialect, names: PlatformNames, dialect: SqlDialect) -> list[str]:
    """The target SQL of one authored statement (rendered and translated, or the explicit variant)."""
    if isinstance(statement, PerDialect):
        variant = statement.variants.get(dialect.name, _MISSING)
        if variant is _MISSING:
            raise ConfigurationError(
                f"Migration statement has no {dialect.name} variant ({sorted(statement.variants)})"
            )
        if variant is None:
            return []
        items = [variant] if isinstance(variant, str) else list(variant)
        return [render(item, names, dialect) for item in items]
    return dialect.ddl(render(statement, names, dialect))


def _context():
    from alembic import context

    attributes = context.config.attributes
    return context, attributes["platform_names"], attributes.get("dialect") or DatabricksDialect()


def run_sql(*statements: str | PerDialect) -> None:
    """Execute statements inside an Alembic revision (online) or emit them (offline --sql)."""
    from alembic import op
    from sqlalchemy import text

    context, names, dialect = _context()
    for statement in statements:
        if isinstance(statement, PerDialect) and statement.variants.get(dialect.name, _MISSING) is None:
            note = f"-- SKIPPED on {dialect.name}: {statement.reason or 'not applicable'}"
            if context.is_offline_mode():
                context.get_context().impl.static_output(note)
            else:
                get_logger(__name__).info(
                    "migration_statement_skipped", extra={"dialect": dialect.name, "reason": statement.reason}
                )
            continue
        for sql in statements_for(statement, names, dialect):
            if (
                dialect.name == "postgres"
                and not context.is_offline_mode()
                and re.match(r"\s*CREATE\s+OR\s+REPLACE\s+VIEW\b", sql, re.IGNORECASE)
            ):
                _replace_view_postgres(op.get_bind(), sql, context.config.attributes)
                continue
            # text(): escape ":" so time literals or comments are never read as bind parameters
            op.execute(text(sql.replace(":", "\\:")))


# ---------------------------------------------------------------- Postgres views
# Postgres binds views to their columns: CREATE OR REPLACE VIEW cannot drop or reorder columns,
# and a view cannot be dropped while others depend on it (Databricks views are late-bound). When a
# replacement changes the columns, the dependent views are captured, the view is dropped with
# CASCADE and created again, and at the end of the revision every captured view the revision did
# not create itself is restored from its captured definition (fails the revision if it no longer
# fits, which is a real incompatibility).
_DEPENDENTS = """
WITH RECURSIVE deps(oid) AS (
    SELECT DISTINCT r.ev_class FROM pg_depend d JOIN pg_rewrite r ON r.oid = d.objid
    WHERE d.refobjid = CAST(:view AS regclass) AND r.ev_class <> CAST(:view AS regclass)
    UNION
    SELECT DISTINCT r.ev_class FROM pg_depend d JOIN pg_rewrite r ON r.oid = d.objid
    JOIN deps ON d.refobjid = deps.oid WHERE r.ev_class <> deps.oid
)
SELECT n.nspname, c.relname, pg_get_viewdef(c.oid), obj_description(c.oid, 'pg_class')
FROM deps JOIN pg_class c ON c.oid = deps.oid JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind = 'v' ORDER BY c.oid"""


def _replace_view_postgres(connection, sql: str, attributes) -> None:
    from sqlalchemy import text

    name = re.match(r"\s*CREATE\s+OR\s+REPLACE\s+VIEW\s+(\S+)", sql, re.IGNORECASE).group(1)
    statement = text(sql.replace(":", "\\:"))
    try:
        with connection.begin_nested():
            connection.execute(statement)
        return
    except Exception:  # columns changed: drop with dependents, recreate
        pass
    exists = connection.execute(text("SELECT to_regclass(:v) IS NOT NULL"), {"v": name}).scalar()
    if exists:
        rows = connection.execute(text(_DEPENDENTS), {"view": name}).fetchall()
        attributes.setdefault("pending_views", []).extend(tuple(r) for r in rows)
        connection.execute(text(f"DROP VIEW {name} CASCADE"))
    connection.execute(statement)


def restore_pending_views(connection, attributes) -> None:
    """End of a revision (Postgres): recreate dependent views the revision dropped but did not recreate."""
    from sqlalchemy import text

    pending = attributes.pop("pending_views", [])
    seen = set()
    for schema, view, definition, comment in pending:
        qualified = f"{schema}.{view}"
        if qualified in seen:
            continue
        seen.add(qualified)
        if connection.execute(text("SELECT to_regclass(:v) IS NOT NULL"), {"v": qualified}).scalar():
            continue  # the revision created it again itself
        try:
            connection.execute(text(f"CREATE VIEW {qualified} AS {definition}".replace(":", "\\:")))
            if comment:  # COMMENT ON takes no bind parameters
                from .dialect import PostgresDialect

                literal = PostgresDialect().string(comment).replace(":", "\\:")
                connection.execute(text(f"COMMENT ON VIEW {qualified} IS {literal}"))
        except Exception as exc:
            raise MigrationError(
                f"View {qualified} depends on a view this revision changed and no "
                "longer fits it; update the revision to recreate it"
            ) from exc


def column_exists(schema_key: str, table: str, column: str) -> bool:
    """Inside a revision: does the column exist? Offline (--sql) always False, so the DDL is shown.

    Delta DDL is not transactional; checking first keeps ADD COLUMNS re-runnable after a
    partial failure. schema_key is one of "mkt", "obs", "kn", "clm".
    """
    from alembic import op
    from sqlalchemy import text

    context, names, dialect = _context()
    if context.is_offline_mode():
        return False
    schema = {"mkt": names.marketplace, "obs": names.observability, "kn": names.knowledge, "clm": names.claims}[
        schema_key
    ]
    row = (
        op.get_bind()
        .execute(
            text(
                f"SELECT count(*) FROM {dialect.columns_relation(names.catalog)} "
                "WHERE table_schema = :schema AND table_name = :table AND column_name = :column"
            ),
            {"schema": schema, "table": table, "column": column},
        )
        .fetchone()
    )
    return bool(row and row[0])


@dataclass(frozen=True)
class Revision:
    revision: str
    down_revision: str | None
    message: str


class SchemaMigrator:
    """Applies and inspects revisions for one environment (catalog + schema prefix)."""

    def __init__(
        self, names: PlatformNames, logger: logging.Logger, engine: Any = None, dialect: SqlDialect | None = None
    ):
        self._names, self._logger, self._engine = names, logger, engine
        self._dialect = dialect or DatabricksDialect()

    @property
    def dialect(self) -> SqlDialect:
        return self._dialect

    def _require_migrations(self) -> None:
        """Fail clearly when the dialect has no migration support (before Alembic is involved)."""
        if self._dialect.alembic_name == "default":
            self._dialect.ddl("SELECT 1")  # raises UnsupportedSql with the reason

    # ------------------------------------------------------------------ alembic plumbing
    def _config(self, connection: Any = None, output: io.StringIO | None = None):
        from alembic.config import Config

        if self._dialect.name == "databricks":
            import databricks.sqlalchemy  # noqa: F401  registers the "databricks" Alembic impl
        config = Config(output_buffer=output) if output is not None else Config()
        config.set_main_option("script_location", str(SCRIPT_LOCATION))
        config.attributes["platform_names"] = self._names
        config.attributes["dialect"] = self._dialect
        if connection is not None:
            config.attributes["connection"] = connection
        return config

    def _require_engine(self):
        if self._engine is None:
            raise ConfigurationError("SchemaMigrator needs a SQL warehouse engine for this action")
        return self._engine

    def _bootstrap(self, connection) -> None:
        """The version table lives in the marketplace schema, so that schema must exist first."""
        from sqlalchemy import text

        for sql in self._bootstrap_sql():
            connection.execute(text(sql))
        if hasattr(connection, "commit") and self._dialect.transactional_ddl:
            connection.commit()

    def _bootstrap_sql(self) -> list[str]:
        return statements_for(
            "CREATE SCHEMA IF NOT EXISTS {mkt} COMMENT 'AI Marketplace: governed reference data, "
            "migration history (Lighthouse POC, synthetic data only)'",
            self._names,
            self._dialect,
        )

    # ------------------------------------------------------------------ inspection
    def revisions(self) -> list[Revision]:
        """All revisions, oldest first (works offline)."""
        from alembic.script import ScriptDirectory

        script = ScriptDirectory.from_config(self._config())
        items = [
            Revision(r.revision, r.down_revision if isinstance(r.down_revision, str) else None, (r.doc or "").strip())
            for r in script.walk_revisions()
        ]
        return list(reversed(items))

    def heads(self) -> list[str]:
        from alembic.script import ScriptDirectory

        return list(ScriptDirectory.from_config(self._config()).get_heads())

    def current(self) -> list[str]:
        """Applied revision(s); empty when the platform has not been migrated yet."""
        from alembic.runtime.migration import MigrationContext

        with self._require_engine().connect() as connection:
            context = MigrationContext.configure(
                connection, opts={"version_table": VERSION_TABLE, "version_table_schema": self._names.marketplace}
            )
            return list(context.get_current_heads())

    def offline_sql(self, target: str = "head", start: str | None = None) -> str:
        """The SQL an upgrade would run, without a connection (review / change tickets)."""
        from alembic import command

        self._require_migrations()
        buffer = io.StringIO()
        buffer.write(self._dialect.offline_preamble(self._names.catalog))
        buffer.write(render("CREATE SCHEMA IF NOT EXISTS {mkt};\n", self._names, self._dialect))
        span = f"{start}:{target}" if start else target
        command.upgrade(self._config(output=buffer), span, sql=True)
        return buffer.getvalue()

    # ------------------------------------------------------------------ changes
    def upgrade(self, target: str = "head") -> str:
        return self._apply("upgrade", target)

    def downgrade(self, target: str) -> str:
        return self._apply("downgrade", target)

    def _apply(self, direction: str, target: str) -> str:
        from alembic import command

        self._require_migrations()
        run_id = str(uuid.uuid4())
        engine = self._require_engine()
        if self._dialect.transactional_ddl:  # one transaction per revision, even on an autocommit engine
            engine = engine.execution_options(isolation_level="READ COMMITTED")
        with engine.connect() as connection:
            self._bootstrap(connection)
        before = self.current()
        with engine.connect() as connection:
            self.record_restore_points(connection, run_id, before, f"{direction}:{target}")
            config = self._config(connection=connection)
            try:
                getattr(command, direction)(config, target)
                if self._dialect.transactional_ddl:
                    connection.commit()  # SQLAlchemy 2: end the outer transaction
            except Exception as exc:
                self._logger.error(
                    "schema_migration_failed",
                    extra={
                        "direction": direction,
                        "target": target,
                        "migration_run_id": run_id,
                        "from_revision": ",".join(before) or "base",
                        "error_type": type(exc).__name__,
                        "error_category": "migration",
                    },
                )
                raise MigrationError(
                    f"Schema {direction} to {target} failed (run {run_id}); "
                    "fix the cause and re-run: revisions are re-runnable, and "
                    "restore points are in schema_migration_audit"
                ) from exc
        after = self.current()
        self._logger.info(
            "schema_migration_completed",
            extra={
                "direction": direction,
                "target": target,
                "migration_run_id": run_id,
                "from_revision": ",".join(before) or "base",
                "to_revision": ",".join(after) or "base",
                "kpi_name": "schema_migrations_applied",
                "kpi_value": 1,
            },
        )
        return run_id

    # ------------------------------------------------------------------ restore points
    def platform_tables(self, connection) -> list[str]:
        from sqlalchemy import text

        schemas = ", ".join(f"'{s}'" for s in self._names.schemas)
        types = ", ".join(f"'{t}'" for t in self._dialect.base_table_types)
        rows = connection.execute(
            text(
                f"SELECT table_schema, table_name FROM {self._dialect.tables_relation(self._names.catalog)} "
                f"WHERE table_schema IN ({schemas}) AND table_type IN ({types}) "
                f"AND table_name <> '{VERSION_TABLE}' ORDER BY 1, 2"
            )
        ).fetchall()
        return [self._names.fq(r[0], r[1]) for r in rows]

    def record_restore_points(self, connection, run_id: str, before: list[str], intent: str) -> int:
        """Store each platform table's current Delta version before a change."""
        from sqlalchemy import text

        if not self._dialect.supports_restore_points:
            self._logger.info(
                "restore_points_skipped",
                extra={
                    "dialect": self._dialect.name,
                    "migration_run_id": run_id,
                    "status": "SKIPPED",
                    "reason": "no table versions on this target: rely on the database's backups / PITR",
                },
            )
            return 0
        tables = self.platform_tables(connection)
        audit = self._names.table("schema_migration_audit")
        if audit not in tables:
            return 0  # first run: nothing to protect yet
        values = []
        for table in tables:
            version = connection.execute(text(f"DESCRIBE HISTORY {table} LIMIT 1")).fetchone()[0]
            values.append(
                f"('{run_id}', '{','.join(before) or 'base'}', '{intent}', "
                f"'{table}', {int(version)}, current_timestamp(), current_user())"
            )
        connection.execute(
            text(
                f"INSERT INTO {audit} (migration_run_id, from_revision, intent, table_name, "
                f"delta_version, recorded_at, recorded_by) VALUES " + ", ".join(values)
            )
        )
        return len(values)

    def restore_statements(self, run_id: str) -> list[str]:
        """RESTORE commands that return every table to its state before migration run `run_id`."""
        from sqlalchemy import text

        if not self._dialect.supports_restore_points:
            return []
        audit = self._names.table("schema_migration_audit")
        with self._require_engine().connect() as connection:
            rows = connection.execute(
                text(
                    f"SELECT table_name, delta_version FROM {audit} WHERE migration_run_id = :run "
                    f"AND table_name <> '{audit}'"
                ),
                {"run": run_id},
            ).fetchall()
        return [f"RESTORE TABLE {t} TO VERSION AS OF {v}" for t, v in rows]
