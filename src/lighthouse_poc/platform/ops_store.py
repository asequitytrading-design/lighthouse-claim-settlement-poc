"""Operational store for background jobs (ADR-048, spec-async-jobs QD-2, QD-9): Postgres only.

One schema (default ``lighthouse_ops``) holds our product tables ``job`` and ``job_event`` and PgQueuer's queue tables
(prefix ``lh_``). Two steps bring it to head, in this order, and both are idempotent so every deploy runs them:

1. our own Alembic chain ``platform/alembic_ops`` (revisions ``ops_0001`` ...; Postgres only, so it is separate from
   the platform chain, which stays one chain across dialects);
2. ``pgq upgrade`` for PgQueuer's objects, never applied by hand.

Where no store is configured (``ops_store.kind: none``) the capability check reports SKIPPED with the reason and jobs
run in the app process (QD-9): the Free Edition rule, skip with a reason and never fail.

Connections: ``postgres`` uses ``ops_store.url``; ``lakebase`` uses the database resource bound to the app (PGHOST,
PGDATABASE, PGUSER, PGPORT) and a short-lived OAuth token as the password, with ``sslmode=require``. The token is never
logged, printed or put in a URL; ``pgq`` gets it through ``PGPASSWORD``.
"""

from __future__ import annotations

import io
import logging
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping

from ..config import OpsStoreConfig
from ..exceptions import ConfigurationError, LighthouseError
from ..telemetry import instrument_engine

SCRIPT_LOCATION = Path(__file__).with_name("alembic_ops")
VERSION_TABLE = "ops_alembic_version"
_IDENTIFIER = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")

OK, SKIPPED, BEHIND, UNREACHABLE, NOT_BOUND = "OK", "SKIPPED", "BEHIND", "UNREACHABLE", "NOT_BOUND"


class OpsStoreError(LighthouseError):
    """The operational store could not be reached, migrated or checked."""


def identifier(name: str, what: str) -> str:
    """Schema and prefix go into DDL as identifiers: lower-case letters, digits and underscores only."""
    if not _IDENTIFIER.match(name or ""):
        raise ConfigurationError(f"ops_store.{what} must be lower-case letters, digits and underscores: {name!r}")
    return name


def plain_dsn(url: str) -> str:
    """A SQLAlchemy URL (``postgresql+psycopg://``) as the libpq URL psycopg and ``pgq`` take."""
    return re.sub(r"^postgres(ql)?\+psycopg://", "postgresql://", url)


def sqlalchemy_url(url: str) -> str:
    return re.sub(r"^postgres(ql)?(\+psycopg)?://", "postgresql+psycopg://", url)


def _lakebase_token(instance: str | None) -> Callable[[], str]:
    from ..sessions.postgres import _databricks_token  # same credential path as the session store

    return _databricks_token(instance)


@dataclass(frozen=True)
class OpsStatus:
    status: str  # OK | SKIPPED (no store configured) | NOT_BOUND | BEHIND | UNREACHABLE
    detail: str
    current: tuple[str, ...] = ()
    head: tuple[str, ...] = ()
    queue_ready: bool | None = None

    @property
    def usable(self) -> bool:
        return self.status == OK


# A Lakebase credential lives about an hour and is checked only when a connection opens (ADR-048): one is reused for
# new connections for this long, so a job's few short connections do not each ask Databricks for a new one (Q3b).
TOKEN_REUSE_SECONDS = 40 * 60


def pooled_host(host: str) -> bool:
    """Lakebase's pooled host (``<endpoint>-pooler.…``) runs a transaction pooler that drops LISTEN/NOTIFY (ADR-048)."""
    return host.split(".", 1)[0].endswith("-pooler")


class OpsStore:
    """Where the operational store is and how to connect to it. On Lakebase the credential is kept in memory only, for
    new connections within ``TOKEN_REUSE_SECONDS``; it is never logged or written anywhere."""

    def __init__(
        self,
        config: OpsStoreConfig,
        env: Mapping[str, str] | None = None,
        token_provider: Callable[[], str] | None = None,
        resolve: Callable[[str, str], str] | None = None,
    ):
        if config.kind not in ("postgres", "lakebase"):
            raise ConfigurationError(f"ops_store.kind {config.kind!r} has no store to connect to")
        self.config = config
        self.schema = identifier(config.schema, "schema")
        self.prefix = identifier(config.prefix, "prefix")
        self._env = os.environ if env is None else env
        self._token_provider = token_provider
        self._resolve = resolve  # tests: (project, branch) -> host in place of the workspace API
        self._token: tuple[str, float] | None = None
        self._token_lock = threading.Lock()

    @classmethod
    def configured(cls, config: OpsStoreConfig, **kwargs) -> "OpsStore | None":
        return None if config.kind == "none" else cls(config, **kwargs)

    # ------------------------------------------------------------------ connection details
    def _lakebase(self) -> dict[str, Any]:
        """Profile values first (ops_store.host/database/user: a laptop, notebook or job), then the database resource
        the app is bound to (PGHOST, PGDATABASE, PGUSER, PGPORT), then the Lakebase project's endpoint found by name
        (``LIGHTHOUSE_LAKEBASE_INSTANCE``/``_BRANCH``, PF7: an autoscaling project gives the app no PGHOST); that
        lookup returns the direct host, which the worker needs for NOTIFY."""
        config, env = self.config, self._env
        host = config.host or env.get("PGHOST")
        if not host and (config.lakebase_instance or env.get("LIGHTHOUSE_LAKEBASE_INSTANCE")):
            from ..sessions.postgres import lakebase_target

            found = {
                **env,
                "LIGHTHOUSE_LAKEBASE_INSTANCE": config.lakebase_instance or env["LIGHTHOUSE_LAKEBASE_INSTANCE"],
            }
            host = lakebase_target(found, self._resolve).host
        if host and pooled_host(host):
            raise ConfigurationError(
                "ops_store.kind lakebase: the pooled host drops LISTEN/NOTIFY, which the worker needs; set "
                "ops_store.host (LIGHTHOUSE_OPS_PGHOST) to the endpoint's direct host (ADR-048)"
            )
        if not host:
            raise ConfigurationError(
                "ops_store.kind lakebase: no host. In the app, bind a Lakebase database resource "
                "(PGHOST) or name the project (LIGHTHOUSE_LAKEBASE_INSTANCE); elsewhere set ops_store.host (LIGHTHOUSE_OPS_PGHOST) and "
                "ops_store.user (LIGHTHOUSE_OPS_PGUSER)"
            )
        user = config.user or env.get("PGUSER") or env.get("DATABRICKS_CLIENT_ID")
        if not user:
            raise ConfigurationError(
                "ops_store.kind lakebase: no user (ops_store.user, PGUSER or the app's DATABRICKS_CLIENT_ID)"
            )
        return {
            "host": host,
            "port": int(env.get("PGPORT") or 5432),
            "dbname": config.database
            or env.get("PGDATABASE")
            or env.get("LIGHTHOUSE_LAKEBASE_DATABASE")
            or "databricks_postgres",
            "user": user,
        }

    @contextmanager
    def _forget_token_on_failure(self) -> Iterator[None]:
        """A refused connection may be an expired or revoked credential: the next attempt asks for a new one."""
        try:
            yield
        except Exception:
            with self._token_lock:
                self._token = None
            raise

    def _password(self) -> str:
        with self._token_lock:
            if self._token is not None and self._token[1] > time.monotonic():
                return self._token[0]
            provider = self._token_provider or _lakebase_token(self.config.lakebase_instance)
            token = provider()
            self._token = (token, time.monotonic() + TOKEN_REUSE_SECONDS)
            return token

    def describe(self) -> str:
        """Where the store is, without credentials (for logs and the CLI)."""
        if self.config.kind == "postgres":
            tail = plain_dsn(self.config.url or "").split("@")[-1].split("?")[0]
            return f"postgres:{tail}/{self.schema}"
        try:
            target = self._lakebase()
            return f"lakebase:{target['host']}/{target['dbname']}/{self.schema}"
        except ConfigurationError:
            return f"lakebase:(not bound)/{self.schema}"

    def engine(self, pre_ping: bool = True, autocommit: bool = False):
        """SQLAlchemy engine; on Lakebase every new connection gets a current token. ``pre_ping=False`` is for a store
        read on every request (the access store, PF8): a connection is tested only after it sat unused, not before
        each read, which would cost every read a second round trip. ``autocommit=True`` sends no BEGIN and no ROLLBACK
        around a statement (one round trip per read, like the platform store's Postgres engine); the access store
        writes one statement at a time and needs no transaction."""
        from sqlalchemy import create_engine

        options = {"isolation_level": "AUTOCOMMIT"} if autocommit else {}

        def finish(engine):
            if not pre_ping:
                from .connection import PING_AFTER_IDLE_SECONDS, ping_idle_connections

                ping_idle_connections(engine, PING_AFTER_IDLE_SECONDS)
            return instrument_engine(engine)

        if self.config.kind == "postgres":
            return finish(create_engine(sqlalchemy_url(self.config.url or ""), pool_pre_ping=pre_ping, **options))
        target = self._lakebase()

        def connect():
            import psycopg

            with self._forget_token_on_failure():
                return psycopg.connect(**target, password=self._password(), sslmode="require")

        return finish(create_engine("postgresql+psycopg://", creator=connect, pool_pre_ping=pre_ping, **options))

    def connect(self):
        """A psycopg connection in autocommit (PgQueuer's driver requires it); a transaction is opened explicitly
        with ``connection.transaction()``. The caller closes it. On Lakebase it carries a current token."""
        import psycopg

        if self.config.kind == "postgres":
            return psycopg.connect(plain_dsn(self.config.url or ""), autocommit=True)
        target = self._lakebase()
        with self._forget_token_on_failure():
            return psycopg.connect(**target, password=self._password(), sslmode="require", autocommit=True)

    async def connect_async(self):
        """An async psycopg connection in autocommit for PgQueuer's worker; on Lakebase always the direct host and a
        current token, so a reconnect after a suspend or an expired token works (ADR-048)."""
        import psycopg

        if self.config.kind == "postgres":
            return await psycopg.AsyncConnection.connect(plain_dsn(self.config.url or ""), autocommit=True)
        target = self._lakebase()
        with self._forget_token_on_failure():
            return await psycopg.AsyncConnection.connect(
                **target, password=self._password(), sslmode="require", autocommit=True
            )

    def pgq_env(self) -> dict[str, str]:
        """Environment for the ``pgq`` command: DSN without the password; on Lakebase the token in PGPASSWORD."""
        env = {k: v for k, v in os.environ.items() if not k.startswith("PGQUEUER_")}
        if self.config.kind == "postgres":
            env["PGQUEUER_DSN"] = plain_dsn(self.config.url or "")
        else:
            target = self._lakebase()
            env["PGQUEUER_DSN"] = (
                f"host={target['host']} port={target['port']} dbname={target['dbname']} "
                f"user={target['user']} sslmode=require"
            )
            env["PGPASSWORD"] = self._password()
        env["PGQUEUER_SCHEMA"], env["PGQUEUER_PREFIX"] = self.schema, self.prefix
        return env


class OpsMigrator:
    """Our Alembic chain on the store, then PgQueuer's own upgrade. Postgres DDL: one transaction per revision."""

    def __init__(
        self,
        store: OpsStore | None,
        logger: logging.Logger,
        schema: str = "lighthouse_ops",
        run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
    ):
        self._store, self._logger, self._run = store, logger, run
        self.schema = store.schema if store else identifier(schema, "schema")

    def _config(self, connection: Any = None, output: io.StringIO | None = None):
        from alembic.config import Config

        config = Config(output_buffer=output) if output is not None else Config()
        config.set_main_option("script_location", str(SCRIPT_LOCATION))
        config.attributes["ops_schema"] = self.schema
        if connection is not None:
            config.attributes["connection"] = connection
        return config

    def _require_store(self) -> OpsStore:
        if self._store is None:
            raise ConfigurationError("No operational store configured (ops_store.kind none)")
        return self._store

    # ------------------------------------------------------------------ inspection (offline)
    def revisions(self) -> list[tuple[str, str | None, str]]:
        from alembic.script import ScriptDirectory

        script = ScriptDirectory.from_config(self._config())
        items = [
            (
                r.revision,
                r.down_revision if isinstance(r.down_revision, str) else None,
                (r.doc or "").strip().splitlines()[0],
            )
            for r in script.walk_revisions()
        ]
        return list(reversed(items))

    def heads(self) -> list[str]:
        from alembic.script import ScriptDirectory

        return list(ScriptDirectory.from_config(self._config()).get_heads())

    def offline_sql(self, target: str = "head") -> str:
        from alembic import command

        buffer = io.StringIO()
        buffer.write(f"CREATE SCHEMA IF NOT EXISTS {self.schema};\n")
        command.upgrade(self._config(output=buffer), target, sql=True)
        buffer.write(f"-- then: pgq upgrade (PGQUEUER_SCHEMA={self.schema}) applies PgQueuer's own tables\n")
        return buffer.getvalue()

    # ------------------------------------------------------------------ online
    def current(self, engine=None) -> list[str]:
        from alembic.runtime.migration import MigrationContext
        from sqlalchemy import text

        owned = engine is None
        engine = engine or self._require_store().engine()
        try:
            with engine.connect() as connection:
                exists = connection.execute(
                    text("SELECT 1 FROM information_schema.tables WHERE table_schema = :s AND table_name = :t"),
                    {"s": self.schema, "t": VERSION_TABLE},
                ).first()
                if not exists:
                    return []
                context = MigrationContext.configure(
                    connection, opts={"version_table": VERSION_TABLE, "version_table_schema": self.schema}
                )
                return list(context.get_current_heads())
        finally:
            if owned:
                engine.dispose()

    def upgrade(self, target: str = "head", *, queue: bool = True) -> str:
        """Our revisions to ``target``; at head also ``pgq upgrade`` (skip with ``queue=False``)."""
        run_id = self._apply("upgrade", target)
        if queue and self.reaches_head(target):
            self.queue_upgrade()
        return run_id

    def reaches_head(self, target: str) -> bool:
        return target == "head" or target in self.heads()

    def grant_statements(self, role: str) -> list[str]:
        """What a role needs to run jobs here (the app's or the worker's identity; Q3b): use the schema, read and write
        every table and sequence, also those a later revision or ``pgq upgrade`` adds. Not ownership: only the
        identity that runs the migrations changes the structure."""
        return ops_grant_statements(self.schema, role)

    def grant(self, role: str) -> int:
        """Run ``grant_statements`` as the identity that owns the schema; re-runnable."""
        statements = self.grant_statements(role)
        with self._require_store().connect() as connection, connection.transaction():
            for sql in statements:
                connection.execute(sql)
        self._logger.info("ops store grants given", extra={"statements": len(statements)})
        return len(statements)

    def downgrade(self, target: str) -> str:
        """Our revisions only; PgQueuer's tables stay (they hold no product data and the next upgrade reuses them)."""
        return self._apply("downgrade", target)

    def _apply(self, direction: str, target: str) -> str:
        from alembic import command
        from sqlalchemy import text

        run_id = str(uuid.uuid4())
        try:
            engine = self._require_store().engine()
        except ConfigurationError as exc:
            raise OpsStoreError(f"Operational store {direction} to {target} cannot start: {exc}") from exc
        before: list[str] = []
        try:
            with engine.connect() as connection:
                connection.execute(text(f"CREATE SCHEMA IF NOT EXISTS {self.schema}"))
                connection.commit()
            before = self.current(engine)
            with engine.connect() as connection:
                getattr(command, direction)(self._config(connection=connection), target)
                connection.commit()
            after = self.current(engine)
        except Exception as exc:
            self._logger.error(
                "ops_migration_failed",
                extra={
                    "direction": direction,
                    "target": target,
                    "migration_run_id": run_id,
                    "from_revision": ",".join(before) or "base",
                    "error_type": type(exc).__name__,
                    "error_category": "migration",
                },
            )
            raise OpsStoreError(
                f"Operational store {direction} to {target} failed (run {run_id}): "
                f"{type(exc).__name__}; each revision is one transaction, fix the cause and "
                "run it again"
            ) from exc
        finally:
            engine.dispose()
        self._logger.info(
            "ops_migration_completed",
            extra={
                "direction": direction,
                "target": target,
                "migration_run_id": run_id,
                "from_revision": ",".join(before) or "base",
                "to_revision": ",".join(after) or "base",
                "kpi_name": "ops_migrations_applied",
                "kpi_value": 1,
            },
        )
        return run_id

    # ------------------------------------------------------------------ PgQueuer's own schema
    def _pgq(self, *args: str) -> subprocess.CompletedProcess:
        exe = Path(sys.executable).with_name("pgq")
        if not exe.exists():
            raise OpsStoreError(
                "PgQueuer is not installed: install the package with the extra 'jobs' (pip install -e '.[jobs]')"
            )
        try:
            return self._run(
                [str(exe), *args],
                env=self._require_store().pgq_env(),
                capture_output=True,
                text=True,
                timeout=300,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise OpsStoreError(f"pgq {args[0]} did not finish within 300 s") from exc

    def queue_upgrade(self) -> None:
        """``pgq upgrade``: diffs and converges PgQueuer's objects in our schema (idempotent)."""
        result = self._pgq("upgrade")
        if result.returncode != 0:
            self._logger.error(
                "ops_queue_upgrade_failed", extra={"error_category": "migration", "exit_code": result.returncode}
            )
            raise OpsStoreError(f"pgq upgrade failed (exit {result.returncode}): {_tail(result.stderr)}")
        self._logger.info("ops_queue_upgrade_completed", extra={"schema": self.schema})

    def queue_ready(self) -> bool:
        """``pgq verify --expect present``: PgQueuer's tables exist and match this version."""
        return self._pgq("verify", "--expect", "present").returncode == 0


def _tail(text: str | None, chars: int = 600) -> str:
    return (text or "").strip()[-chars:] or "(no output)"


def ops_status(
    config: OpsStoreConfig,
    logger: logging.Logger,
    migrator_factory: Callable[[OpsStore], OpsMigrator] | None = None,
    **store_kwargs,
) -> OpsStatus:
    """Capability check (QD-9): SKIPPED without a store, never an exception for a store that is not there."""
    if config.kind == "none":
        return OpsStatus(
            SKIPPED, "no operational store configured (ops_store.kind none): background work runs in the app process"
        )
    try:
        store = OpsStore(config, **store_kwargs)
        migrator = (migrator_factory or (lambda s: OpsMigrator(s, logger)))(store)
        head = tuple(migrator.heads())
        current = tuple(migrator.current())
    except ConfigurationError as exc:  # configured, but not where it can connect: a setup fault
        return OpsStatus(NOT_BOUND, f"operational store configured ({config.kind}) but not usable here: {exc}")
    except Exception as exc:  # report, never hide: the check says what is wrong
        logger.warning(
            "ops_store_unreachable", extra={"error_type": type(exc).__name__, "error_category": "dependency"}
        )
        return OpsStatus(UNREACHABLE, f"{store.describe()} not reachable ({type(exc).__name__})")
    if current != head:
        return OpsStatus(
            BEHIND,
            f"{store.describe()} at {', '.join(current) or 'base'}, head {', '.join(head)}: "
            "run lighthouse platform ops upgrade",
            current,
            head,
        )
    try:
        ready = migrator.queue_ready()
    except OpsStoreError as exc:
        return OpsStatus(BEHIND, f"{store.describe()} at head; queue tables not checked: {exc}", current, head)
    if not ready:
        return OpsStatus(
            BEHIND,
            f"{store.describe()} at head; PgQueuer's tables missing or old: run lighthouse platform ops upgrade",
            current,
            head,
            False,
        )
    return OpsStatus(OK, f"{store.describe()} at head {', '.join(head)}; queue tables present", current, head, True)


def ops_grant_statements(schema: str, role: str) -> list[str]:
    """What a role needs to run jobs in ``schema`` (the app's or the worker's identity; Q3b, X-71): use the schema, read
    and write every table and sequence, also those a later revision or ``pgq upgrade`` adds. Not ownership: only the
    identity that runs the migrations changes the structure."""
    if not role or '"' in role or "\x00" in role:
        raise ConfigurationError("ops grant: the role is a principal's name or ID, without quotes")
    who = f'"{role}"'
    return [
        f"GRANT USAGE ON SCHEMA {schema} TO {who}",
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA {schema} TO {who}",
        f"GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA {schema} TO {who}",
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA {schema} GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {who}",
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA {schema} GRANT USAGE, SELECT, UPDATE ON SEQUENCES TO {who}",
    ]
