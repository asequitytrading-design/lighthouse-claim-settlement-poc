"""Postgres backend for chat sessions and the semantic cache: local Postgres or Lakebase.

Same SQL everywhere (pgvector for the cache). Connections:
  local     LIGHTHOUSE_PG_DSN, e.g. postgresql://lighthouse:...@localhost:5434/lighthouse_demo
  Lakebase  LIGHTHOUSE_SESSION_STORE=lakebase: host/database/user from the app's database resource
            (PGHOST, PGDATABASE, PGUSER, PGPORT). Without a bound database (PF7):
            the host is then LIGHTHOUSE_LAKEBASE_HOST, or
            found from the project (LIGHTHOUSE_LAKEBASE_INSTANCE, branch LIGHTHOUSE_LAKEBASE_BRANCH) through
            the workspace API; the database is PGDATABASE, LIGHTHOUSE_LAKEBASE_DATABASE or databricks_postgres.
            The password is a short-lived OAuth token from Databricks (refreshed before it expires),
            sslmode=require.
One connection per operation (the demo is low-traffic; tokens rotate without a pool to drain).
"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from contextlib import contextmanager
from typing import Any, Callable, Iterator

from ..exceptions import ConfigurationError
from .lakebase import LakebaseError, credential, read_write_endpoint, token_refused
from .store import DEFAULT_AGENT, Message, Session, Turn, _now, owner_filter
from .. import telemetry

SCHEMA = """
CREATE TABLE IF NOT EXISTS chat_session (
    session_id TEXT PRIMARY KEY, title TEXT NOT NULL, model TEXT,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS chat_message (
    id BIGSERIAL PRIMARY KEY, session_id TEXT NOT NULL REFERENCES chat_session ON DELETE CASCADE,
    role TEXT NOT NULL, content TEXT NOT NULL, meta JSONB, created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS chat_message_session ON chat_message(session_id, id);
ALTER TABLE chat_session ADD COLUMN IF NOT EXISTS agent_id TEXT NOT NULL DEFAULT 'claims_copilot';
CREATE INDEX IF NOT EXISTS chat_session_agent ON chat_session(agent_id, updated_at);
ALTER TABLE chat_session ADD COLUMN IF NOT EXISTS principal_id TEXT;
ALTER TABLE chat_session ADD COLUMN IF NOT EXISTS org_id TEXT;
CREATE INDEX IF NOT EXISTS chat_session_owner ON chat_session(principal_id, updated_at);
CREATE TABLE IF NOT EXISTS chat_turn (
    turn_id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES chat_session ON DELETE CASCADE,
    status TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS chat_turn_session ON chat_turn(session_id, created_at);
CREATE TABLE IF NOT EXISTS chat_turn_event (
    turn_id TEXT NOT NULL REFERENCES chat_turn ON DELETE CASCADE, seq INTEGER NOT NULL, event JSONB NOT NULL,
    PRIMARY KEY (turn_id, seq));
"""

CACHE_SCHEMA = """
CREATE TABLE IF NOT EXISTS semantic_cache (
    id TEXT PRIMARY KEY, namespace TEXT NOT NULL, embedding vector({dim}) NOT NULL,
    payload JSONB NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    hits INTEGER NOT NULL DEFAULT 0, last_hit_at TIMESTAMPTZ);
CREATE INDEX IF NOT EXISTS semantic_cache_ns ON semantic_cache(namespace);
"""


class Connector:
    """psycopg connections from a DSN, or to Lakebase with a refreshed OAuth token."""

    def __init__(
        self,
        dsn: str | None = None,
        lakebase: dict | None = None,
        token_provider: Callable[[], str] | None = None,
        schema: str = "lighthouse_app",
    ):
        """schema: the app's own Postgres schema (an app identity may not create in public);
        the pgvector type is found through search_path (extension installed in public)."""
        if not dsn and not lakebase:
            raise ConfigurationError("Postgres store needs LIGHTHOUSE_PG_DSN or a Lakebase database")
        if not schema.replace("_", "").isalnum():
            raise ConfigurationError(f"Invalid Postgres schema {schema!r}")
        self._dsn, self._lakebase, self._token_provider = dsn, lakebase, token_provider
        self.schema = schema
        self._schema_ready = False
        self._token: tuple[str, float] | None = None
        self._lock = threading.Lock()

    @classmethod
    def from_env(cls, mode: str, env: dict | None = None) -> "Connector":
        env = os.environ if env is None else env
        if mode == "postgres":
            return cls(dsn=env.get("LIGHTHOUSE_PG_DSN"))
        target = lakebase_target(env)
        return cls(
            lakebase={
                "host": target.host,
                "port": int(env.get("PGPORT", "5432")),
                "dbname": target.database,
                "user": env.get("PGUSER") or env.get("DATABRICKS_CLIENT_ID"),
                "instance": env.get("LIGHTHOUSE_LAKEBASE_INSTANCE"),
                "branch": env.get("LIGHTHOUSE_LAKEBASE_BRANCH"),
                "connect_timeout": 30,  # long enough for a compute that sleeps, never for ever (the Doctor waits)
            },
            token_provider=None,
        )

    def _password(self) -> str:
        with self._lock:
            if self._token and self._token[1] > time.monotonic():
                return self._token[0]
            provider = self._token_provider or _databricks_token(
                self._lakebase.get("instance"), self._lakebase.get("branch")
            )
            token = provider()
            self._token = (token, time.monotonic() + 40 * 60)  # tokens live ~1 h
            return token

    def _dsn_parts(self) -> dict:
        """The DSN read by libpq's own rules: health shows names from it, and it holds the password."""
        import psycopg
        from psycopg.conninfo import conninfo_to_dict

        try:
            return conninfo_to_dict(self._dsn)
        except psycopg.Error:
            return {}

    @property
    def database(self) -> str | None:
        """The database's name (health says it: a deploy that passed none ends in the default one)."""
        if self._dsn:
            return self._dsn_parts().get("dbname")
        return self._lakebase["dbname"]

    @property
    def is_lakebase(self) -> bool:
        return not self._dsn

    def _open(self) -> Any:
        with telemetry.span("db_connect", "lakebase connection"):
            return self._open_connection()

    def _open_connection(self) -> Any:
        import psycopg

        if self._dsn:
            return psycopg.connect(self._dsn, autocommit=True)
        cfg = {k: v for k, v in self._lakebase.items() if k not in ("instance", "branch")}
        reused = self._token is not None
        try:
            return psycopg.connect(**cfg, password=self._password(), sslmode="require", autocommit=True)
        except psycopg.OperationalError as exc:
            if not (reused and token_refused(exc)):
                raise
            self._token = None  # expired or revoked before its time: one new token, one more try
            return psycopg.connect(**cfg, password=self._password(), sslmode="require", autocommit=True)

    @contextmanager
    def open(self) -> Iterator[Any]:
        """A connection that sets nothing up (the Doctor's read-only look)."""
        connection = self._open()
        try:
            yield connection
        finally:
            connection.close()

    @contextmanager
    def connect(self) -> Iterator[Any]:
        connection = self._open()
        try:
            if not self._schema_ready:
                connection.execute(f"CREATE SCHEMA IF NOT EXISTS {self.schema}")
                self._schema_ready = True
            connection.execute(f"SET search_path TO {self.schema}, public")
            with telemetry.span("lakebase", "sessions"):
                yield connection
        finally:
            connection.close()

    def describe(self) -> str:
        if self._dsn:  # host, port and database only, never the rest of the DSN
            parts = self._dsn_parts()
            port = f":{parts['port']}" if parts.get("port") else ""
            database = f"/{parts['dbname']}" if parts.get("dbname") else ""
            return f"postgres:{parts.get('host', '')}{port}{database}"
        return f"lakebase:{self._lakebase['host']}/{self._lakebase['dbname']}"


class LakebaseTarget:
    """Where the conversation store connects, and how that was decided (health and the Doctor say it, PF7)."""

    def __init__(self, host: str, database: str, host_from: str):
        self.host, self.database, self.host_from = host, database, host_from


def _endpoint_host(project: str, branch: str) -> str:
    """The read-write host of an autoscaling project (the direct host, never the pooled one)."""
    return read_write_endpoint(project, branch).host


def lakebase_target(env: dict | Any, resolve: Callable[[str, str], str] | None = None) -> LakebaseTarget:
    """PGHOST (a bound database resource) > LIGHTHOUSE_LAKEBASE_HOST > the project's endpoint, found by name."""
    database = env.get("PGDATABASE") or env.get("LIGHTHOUSE_LAKEBASE_DATABASE") or "databricks_postgres"
    if env.get("PGHOST"):
        return LakebaseTarget(env["PGHOST"], database, "PGHOST")
    if env.get("LIGHTHOUSE_LAKEBASE_HOST"):
        return LakebaseTarget(env["LIGHTHOUSE_LAKEBASE_HOST"], database, "LIGHTHOUSE_LAKEBASE_HOST")
    project = env.get("LIGHTHOUSE_LAKEBASE_INSTANCE")
    if not project:
        raise ConfigurationError(
            "Lakebase: no host. Bind a database resource to the app (PGHOST), set LIGHTHOUSE_LAKEBASE_HOST, "
            "or name the project in LIGHTHOUSE_LAKEBASE_INSTANCE"
        )
    branch = env.get("LIGHTHOUSE_LAKEBASE_BRANCH") or "production"
    return LakebaseTarget((resolve or _endpoint_host)(project, branch), database, f"project {project}")


def _databricks_token(name: str | None, branch: str | None = None) -> Callable[[], str]:
    """``name``: the autoscaling project or provisioned instance (``LIGHTHOUSE_LAKEBASE_INSTANCE``)."""

    def token() -> str:
        return credential(name, branch or os.environ.get("LIGHTHOUSE_LAKEBASE_BRANCH") or "production")

    return token


class PostgresSessionStore:
    def __init__(self, connector: Connector):
        self._connector = connector
        with connector.connect() as connection:
            connection.execute(SCHEMA)

    def describe(self) -> str:
        return self._connector.describe()

    @property
    def database(self) -> str | None:
        return self._connector.database

    def probe(self) -> dict:
        """Connection facts for the Lakebase status card: names and counts only, never message text."""
        with self._connector.connect() as c:
            database, user = c.execute("SELECT current_database(), current_user").fetchone()
            vector = c.execute("SELECT 1 FROM pg_extension WHERE extname = 'vector'").fetchone() is not None
            counts = {}
            for table in ("chat_session", "chat_message", "semantic_cache"):
                exists = c.execute("SELECT to_regclass(%s)", (table,)).fetchone()[0]
                counts[table] = int(c.execute(f"SELECT count(*) FROM {table}").fetchone()[0]) if exists else None
        return {
            "database": database,
            "user": user,
            "schema": self._connector.schema,
            "pgvector": vector,
            "tables": counts,
        }

    def create(
        self,
        title: str,
        model: str | None = None,
        agent_id: str = DEFAULT_AGENT,
        principal_id: str | None = None,
        org_id: str | None = None,
    ) -> Session:
        session = Session(
            uuid.uuid4().hex,
            title[:80] or "New chat",
            _now(),
            _now(),
            model,
            agent_id=agent_id,
            principal_id=principal_id,
            org_id=org_id,
        )
        with self._connector.connect() as c:
            c.execute(
                "INSERT INTO chat_session (session_id, title, model, created_at, updated_at, agent_id, "
                "principal_id, org_id) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    session.session_id,
                    session.title,
                    model,
                    session.created_at,
                    session.updated_at,
                    agent_id,
                    principal_id,
                    org_id,
                ),
            )
        return session

    def get(self, session_id: str) -> Session | None:
        with self._connector.connect() as c:
            row = c.execute(
                "SELECT session_id, title, model, created_at, updated_at, agent_id, principal_id, org_id "
                "FROM chat_session WHERE session_id = %s",
                (session_id,),
            ).fetchone()
            if row is None:
                return None
            messages = c.execute(
                "SELECT role, content, created_at, meta FROM chat_message WHERE session_id = %s ORDER BY id",
                (session_id,),
            ).fetchall()
        return Session(
            row[0],
            row[1],
            row[3],
            row[4],
            row[2],
            [Message(m[0], m[1], m[2], m[3] or {}) for m in messages],
            row[5],
            principal_id=row[6],
            org_id=row[7],
        )

    def list(
        self, limit: int = 50, agent_id: str | None = None, principal_id: str | None = None, org_id: str | None = None
    ) -> list[Session]:
        where, args = owner_filter(agent_id, principal_id, org_id, "%s")
        with self._connector.connect() as c:
            rows = c.execute(
                "SELECT session_id, title, model, created_at, updated_at, agent_id, principal_id, org_id "
                f"FROM chat_session {where}ORDER BY updated_at DESC LIMIT %s",
                (*args, limit),
            ).fetchall()
        return [Session(r[0], r[1], r[3], r[4], r[2], agent_id=r[5], principal_id=r[6], org_id=r[7]) for r in rows]

    def append(self, session_id: str, message: Message) -> None:
        with self._connector.connect() as c:
            c.execute(
                "INSERT INTO chat_message (session_id, role, content, meta, created_at) VALUES (%s, %s, %s, %s, %s)",
                (session_id, message.role, message.content, json.dumps(message.meta, default=str), message.created_at),
            )
            c.execute("UPDATE chat_session SET updated_at = %s WHERE session_id = %s", (message.created_at, session_id))

    def delete(self, session_id: str) -> None:
        with self._connector.connect() as c:
            c.execute("DELETE FROM chat_session WHERE session_id = %s", (session_id,))  # turns go with it (cascade)

    # ------------------------------------------------------------ turns (Q11)
    def start_turn(self, session_id: str, turn_id: str, status: str = "queued", fresh: bool = True) -> None:
        now = _now()
        conflict = "DO UPDATE SET status = EXCLUDED.status, updated_at = EXCLUDED.updated_at" if fresh else "DO NOTHING"
        with self._connector.connect() as c:
            if fresh:
                c.execute("DELETE FROM chat_turn_event WHERE turn_id = %s", (turn_id,))
            c.execute(
                "INSERT INTO chat_turn (turn_id, session_id, status, created_at, updated_at) "
                f"VALUES (%s, %s, %s, %s, %s) ON CONFLICT (turn_id) {conflict}",
                (turn_id, session_id, status, now, now),
            )

    def add_turn_event(self, turn_id: str, event: dict) -> int:
        with self._connector.connect() as c:  # one writer per turn (its job): the next number is safe to take
            seq = c.execute(
                "INSERT INTO chat_turn_event (turn_id, seq, event) SELECT %s, COALESCE(MAX(seq), 0) + 1, %s "
                "FROM chat_turn_event WHERE turn_id = %s RETURNING seq",
                (turn_id, json.dumps(event, default=str), turn_id),
            ).fetchone()[0]
            c.execute("UPDATE chat_turn SET updated_at = %s WHERE turn_id = %s", (_now(), turn_id))
        return int(seq)

    def set_turn_status(self, turn_id: str, status: str) -> None:
        with self._connector.connect() as c:
            c.execute("UPDATE chat_turn SET status = %s, updated_at = %s WHERE turn_id = %s", (status, _now(), turn_id))

    def turn(self, turn_id: str, after: int = 0) -> Turn | None:
        with self._connector.connect() as c:
            row = c.execute(
                "SELECT turn_id, session_id, status, created_at, updated_at FROM chat_turn WHERE turn_id = %s",
                (turn_id,),
            ).fetchone()
            if row is None:
                return None
            events = c.execute(
                "SELECT seq, event FROM chat_turn_event WHERE turn_id = %s AND seq > %s ORDER BY seq", (turn_id, after)
            ).fetchall()
        return Turn(*row, events=[{**(e if isinstance(e, dict) else json.loads(e)), "seq": s} for s, e in events])

    def end_open_turns(self, status: str) -> list[str]:
        """Every turn not yet ended gets ``status``; their IDs. Shared by every process, so the app does not call it
        at start (another process may be running them)."""
        with self._connector.connect() as c:
            rows = c.execute(
                "UPDATE chat_turn SET status = %s, updated_at = %s WHERE status IN ('queued', 'running') RETURNING turn_id",
                (status, _now()),
            ).fetchall()
        return [r[0] for r in rows]

    def open_turn(self, session_id: str) -> Turn | None:
        with self._connector.connect() as c:
            row = c.execute(
                "SELECT turn_id FROM chat_turn WHERE session_id = %s AND status IN ('queued', 'running') "
                "ORDER BY created_at DESC LIMIT 1",
                (session_id,),
            ).fetchone()
        return self.turn(row[0]) if row else None


class PgSemanticCache:
    """pgvector cache: nearest entry in a namespace with cosine similarity >= threshold."""

    def __init__(self, connector: Connector, dim: int = 1024, ttl_hours: int = 24):
        self._connector, self._ttl = connector, ttl_hours
        with connector.connect() as connection:
            has_vector = connection.execute("SELECT 1 FROM pg_extension WHERE extname = 'vector'").fetchone()
            if not has_vector:  # needs owner rights: on Lakebase the project's owner creates it once
                self._create_extension(connection)
            connection.execute(CACHE_SCHEMA.format(dim=int(dim)))

    def _create_extension(self, connection: Any) -> None:
        import psycopg

        try:
            connection.execute("CREATE EXTENSION IF NOT EXISTS vector")
        except psycopg.Error as exc:
            if not self._connector.is_lakebase:
                raise
            raise LakebaseError(
                "extension",
                "the vector extension is missing and the app may not create it; "
                "the project's owner runs CREATE EXTENSION vector once",
            ) from exc

    def describe(self) -> str:
        return "pgvector:" + self._connector.describe()

    def lookup(self, namespace: str, vector: list[float], threshold: float) -> dict | None:
        literal = "[" + ",".join(f"{v:.7f}" for v in vector) + "]"
        with self._connector.connect() as c:
            row = c.execute(
                "SELECT id, payload, 1 - (embedding <=> %s::vector) AS similarity FROM semantic_cache "
                "WHERE namespace = %s AND created_at > now() - make_interval(hours => %s) "
                "ORDER BY embedding <=> %s::vector LIMIT 1",
                (literal, namespace, self._ttl, literal),
            ).fetchone()
            if row is None or row[2] < threshold:
                return None
            c.execute("UPDATE semantic_cache SET hits = hits + 1, last_hit_at = now() WHERE id = %s", (row[0],))
        return {"payload": row[1], "similarity": float(row[2])}

    def store(self, namespace: str, vector: list[float], payload: dict) -> None:
        literal = "[" + ",".join(f"{v:.7f}" for v in vector) + "]"
        with self._connector.connect() as c:
            c.execute(
                "INSERT INTO semantic_cache (id, namespace, embedding, payload) VALUES (%s, %s, %s::vector, %s)",
                (uuid.uuid4().hex, namespace, literal, json.dumps(payload, default=str)),
            )

    def stats(self) -> dict:
        with self._connector.connect() as c:
            row = c.execute("SELECT count(*), coalesce(sum(hits), 0) FROM semantic_cache").fetchone()
        return {"entries": int(row[0]), "hits": int(row[1]), "backend": self.describe()}

    def clear(self, namespace: str | None = None) -> int:
        with self._connector.connect() as c:
            cursor = c.execute(
                "DELETE FROM semantic_cache" + (" WHERE namespace = %s" if namespace else ""),
                (namespace,) if namespace else None,
            )
            return cursor.rowcount
