"""The app's access to Lakebase (X-71).

An app's service principal reaches Lakebase only as a Postgres role of its own. Databricks makes that role where the
database is bound to the app as a resource (for an autoscaling project: ``postgres``, X-104); an app that is not bound
has none until this module makes it. Without it the app's conversation store falls back to SQLite ("password authentication failed") and conversations are lost at every restart. This module
works out, and with ``apply`` does, what the app needs, run once per workspace as a person who may manage the project:

- the app's role (``databricks_create_role``, extension ``databricks_auth``);
- ``CONNECT`` and ``CREATE`` on the database (the app creates its own schema when it is missing);
- the conversation schema (``lighthouse_app``) owned by the app: the app creates and changes its tables itself, so a
  schema someone made before (a laptop test, notebook 08) is handed over with what is in it;
- the job schema (``lighthouse_ops``), when it exists, read and write grants only (Q3b: whoever runs the migrations
  keeps the structure; ``lighthouse platform ops grant``).

Nothing here names a person: objects another person owns are counted, never named.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from ..exceptions import ConfigurationError
from .ops_store import ops_grant_statements

APP_SCHEMA = "lighthouse_app"
OPS_SCHEMA = "lighthouse_ops"
_ROLE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@-]{0,127}$")
_KINDS = {"r": "TABLE", "p": "TABLE", "v": "VIEW", "m": "MATERIALIZED VIEW", "S": "SEQUENCE"}


@dataclass(frozen=True)
class SchemaState:
    exists: bool
    owned_by_app: bool = False
    mine: tuple[tuple[str, str], ...] = ()  # (kind, name) owned by the person running this, to hand over
    others: int = 0  # objects owned by a third role: counted, never named


@dataclass(frozen=True)
class AccessState:
    role_exists: bool
    app_schema: SchemaState
    ops_schema: SchemaState
    vector: bool = True  # the pgvector extension (the semantic cache needs it)


@dataclass
class Plan:
    steps: list[tuple[str, list[str]]] = field(default_factory=list)  # (what, statements)
    notes: list[str] = field(default_factory=list)

    @property
    def statements(self) -> list[str]:
        return [sql for _, sqls in self.steps for sql in sqls]


def check_role(role: str) -> str:
    if not role or not _ROLE.match(role):
        raise ConfigurationError("lakebase grant-app: the app's role is its service principal's application ID")
    return role


def plan(
    state: AccessState, role: str, database: str, app_schema: str = APP_SCHEMA, ops_schema: str = OPS_SCHEMA
) -> Plan:
    """What the app still needs, given what the database holds now. Re-runnable: a done step is left out."""
    who, result = f'"{check_role(role)}"', Plan()
    if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", database):
        raise ConfigurationError(f"lakebase grant-app: database {database!r} is not a plain name")
    if not state.role_exists:
        result.steps.append(
            (
                "create the app's Lakebase role",
                [
                    "CREATE EXTENSION IF NOT EXISTS databricks_auth",
                    f"SELECT databricks_create_role('{role}', 'SERVICE_PRINCIPAL')",
                ],
            )
        )
    result.steps.append(
        ("let it connect and create its schema", [f'GRANT CONNECT, CREATE ON DATABASE "{database}" TO {who}'])
    )
    app = state.app_schema
    if not app.exists:
        result.notes.append(f"{app_schema}: not there yet; the app creates it at its first start")
    elif not app.owned_by_app or app.mine:
        handover = [f"GRANT {who} TO CURRENT_USER"]  # needed to give objects to that role
        if not app.owned_by_app:
            handover.append(f"ALTER SCHEMA {app_schema} OWNER TO {who}")
        handover += [f'ALTER {_KINDS[kind]} {app_schema}."{name}" OWNER TO {who}' for kind, name in app.mine]
        handover.append(f"REVOKE {who} FROM CURRENT_USER")
        result.steps.append((f"hand {app_schema} and its {len(app.mine)} objects to the app", handover))
    if app.others:
        result.notes.append(
            f"{app_schema}: {app.others} objects belong to another person; they run this command too, or drop them"
        )
    if not state.vector:
        result.notes.append(
            "vector: the extension is not installed (the semantic cache runs in memory); the project's owner runs "
            "`CREATE EXTENSION vector` once in this database"
        )
    ops = state.ops_schema
    if ops.exists:
        result.steps.append((f"let the app run jobs in {ops_schema}", ops_grant_statements(ops_schema, role)))
    else:
        result.notes.append(
            f"{ops_schema}: not there (jobs stay in the app's memory); with lakebase.ops_store: lakebase run "
            "`lighthouse platform ops upgrade`, then this command again"
        )
    return result


def read_state(connection: Any, role: str, app_schema: str = APP_SCHEMA, ops_schema: str = OPS_SCHEMA) -> AccessState:
    """Read-only: the role, and who owns the two schemas and what is in them (psycopg connection)."""

    def schema(name: str) -> SchemaState:
        row = connection.execute(
            "SELECT pg_get_userbyid(nspowner) FROM pg_namespace WHERE nspname = %s", (name,)
        ).fetchone()
        if row is None:
            return SchemaState(exists=False)
        objects = connection.execute(
            """SELECT c.relkind, c.relname, pg_get_userbyid(c.relowner) = %s, pg_get_userbyid(c.relowner) = current_user,
                      EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = c.oid AND d.deptype IN ('a', 'i'))
               FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
               WHERE n.nspname = %s AND c.relkind IN ('r', 'p', 'v', 'm', 'S')""",
            (role, name),
        ).fetchall()
        # a sequence that belongs to a table column follows its table; it is never handed over on its own
        mine = tuple(
            (kind, rel) for kind, rel, app, me, linked in objects if me and not app and not (kind == "S" and linked)
        )
        others = sum(1 for kind, rel, app, me, linked in objects if not app and not me and not (kind == "S" and linked))
        return SchemaState(exists=True, owned_by_app=row[0] == role, mine=mine, others=others)

    exists = connection.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone() is not None
    vector = connection.execute("SELECT 1 FROM pg_extension WHERE extname = 'vector'").fetchone() is not None
    return AccessState(role_exists=exists, app_schema=schema(app_schema), ops_schema=schema(ops_schema), vector=vector)


class LakebaseAccess:
    """Report (read-only) or apply what ``plan`` says, on one connection as the person running it."""

    def __init__(
        self, connect: Callable[[], Any], logger: Any, app_schema: str = APP_SCHEMA, ops_schema: str = OPS_SCHEMA
    ):
        self._connect, self._logger = connect, logger
        self._schemas = (app_schema, ops_schema)

    def report(self, role: str, database: str) -> Plan:
        with self._connect() as connection:
            return plan(read_state(connection, check_role(role), *self._schemas), role, database, *self._schemas)

    def apply(self, role: str, database: str) -> Plan:
        with self._connect() as connection:
            result = plan(read_state(connection, check_role(role), *self._schemas), role, database, *self._schemas)
            with connection.transaction():
                for sql in result.statements:
                    connection.execute(sql)
            after = plan(read_state(connection, role, *self._schemas), role, database, *self._schemas)
        self._logger.info(
            "lakebase app access given",
            extra={"steps": len(result.steps), "statements": len(result.statements), "left": len(after.steps) - 1},
        )
        return result


def lakebase_connector(project: str, branch: str, database: str) -> Callable[[], Any]:
    """A connection to the project's read-write endpoint (direct host) as the person signed in to the Databricks
    CLI or notebook, with a database credential for that endpoint."""

    def connect():
        import psycopg
        from databricks.sdk import WorkspaceClient

        from ..sessions.lakebase import read_write_endpoint

        client = WorkspaceClient()
        endpoint = read_write_endpoint(project, branch, client)
        token = client.postgres.generate_database_credential(endpoint=endpoint.name).token
        return psycopg.connect(
            host=endpoint.host,
            dbname=database,
            user=client.current_user.me().user_name,
            password=token,
            sslmode="require",
            autocommit=True,
        )

    return connect
