"""Chat sessions for the demo app: conversations, messages and per-message metadata.

Backends (selected by LIGHTHOUSE_SESSION_STORE, see api/settings.py):
  sqlite    local development and testing on Databricks Apps (the app disk is ephemeral there:
            history is lost on restart, which is fine for testing)
  postgres  local Postgres + pgvector, or Lakebase for the demo (phase 5, same SQL)

Each conversation belongs to one agent of the Agent Registry (``agent_id``; conversations from
before the registry belong to the default agent, the Claims Copilot).

Stored: message text the user typed and the assistant's final answer, plus metadata (tool names,
statuses, citations, usage). Synthetic data only; no secrets.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol


DEFAULT_AGENT = "claims_copilot"  # the registry's default entry (revision 0009)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class Message:
    role: str  # user | assistant
    content: str
    created_at: str
    meta: dict = field(default_factory=dict)


@dataclass
class Session:
    session_id: str
    title: str
    created_at: str
    updated_at: str
    model: str | None = None
    messages: list[Message] = field(default_factory=list)
    agent_id: str = DEFAULT_AGENT
    principal_id: str | None = None  # who started it (ADR-028, AC10); None: before sign-in
    org_id: str | None = None  # the organization it belongs to; None: Platform Team

    def visible_to(self, principal_id: str | None, org_id: str | None) -> bool:
        """A conversation is private to the person who started it; older ones (no owner) stay with
        their organization."""
        if principal_id is None:
            return True  # nobody signed in (access off)
        if self.principal_id:
            return self.principal_id == principal_id
        return (self.org_id or "agenticplatform") == (org_id or "agenticplatform")


TURN_OPEN = ("queued", "running")  # a turn not yet ended (Q11)


@dataclass
class Turn:
    """An agent turn run as a ``chat.turn`` job (Q11): the job's ID, its conversation, how it stands and the events
    it produced so far (``seq`` from 1). Kept with the conversation, so the page can stream it and show it again
    after the person comes back; deleted with the conversation."""

    turn_id: str
    session_id: str
    status: str  # queued | running | done | stopped | failed
    created_at: str
    updated_at: str
    events: list[dict] = field(default_factory=list)  # each with its ``seq``

    @property
    def open(self) -> bool:
        return self.status in TURN_OPEN


class SessionStore(Protocol):
    def create(
        self,
        title: str,
        model: str | None = None,
        agent_id: str = DEFAULT_AGENT,
        principal_id: str | None = None,
        org_id: str | None = None,
    ) -> Session: ...
    def get(self, session_id: str) -> Session | None: ...
    def list(
        self, limit: int = 50, agent_id: str | None = None, principal_id: str | None = None, org_id: str | None = None
    ) -> list[Session]: ...
    def append(self, session_id: str, message: Message) -> None: ...
    def delete(self, session_id: str) -> None: ...
    def describe(self) -> str: ...
    # Q11: a turn in progress, written by the worker and read by the page
    def start_turn(self, session_id: str, turn_id: str, status: str = "queued", fresh: bool = True) -> None: ...
    def add_turn_event(self, turn_id: str, event: dict) -> int: ...
    def set_turn_status(self, turn_id: str, status: str) -> None: ...
    def turn(self, turn_id: str, after: int = 0) -> Turn | None: ...
    def open_turn(self, session_id: str) -> Turn | None: ...

    def end_open_turns(self, status: str) -> list[str]: ...


class SqliteSessionStore:
    def __init__(self, path: str | Path):
        self._path = str(path)
        if self._path != ":memory:":
            Path(self._path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self._path, check_same_thread=False)
        self._lock = threading.Lock()
        with self._lock:
            self._conn.executescript("""
                CREATE TABLE IF NOT EXISTS chat_session (
                    session_id TEXT PRIMARY KEY, title TEXT NOT NULL, model TEXT,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS chat_message (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL,
                    role TEXT NOT NULL, content TEXT NOT NULL, meta TEXT, created_at TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS chat_message_session ON chat_message(session_id, id);
                CREATE TABLE IF NOT EXISTS chat_turn (
                    turn_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, status TEXT NOT NULL,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS chat_turn_session ON chat_turn(session_id, created_at);
                CREATE TABLE IF NOT EXISTS chat_turn_event (
                    turn_id TEXT NOT NULL, seq INTEGER NOT NULL, event TEXT NOT NULL, PRIMARY KEY (turn_id, seq));""")
            columns = {row[1] for row in self._conn.execute("PRAGMA table_info(chat_session)")}
            if "agent_id" not in columns:  # stores created before the Agent Registry
                self._conn.execute(
                    f"ALTER TABLE chat_session ADD COLUMN agent_id TEXT NOT NULL DEFAULT '{DEFAULT_AGENT}'"
                )
            for column in ("principal_id", "org_id"):  # stores created before access control (AC10)
                if column not in columns:
                    self._conn.execute(f"ALTER TABLE chat_session ADD COLUMN {column} TEXT")
            self._conn.execute("CREATE INDEX IF NOT EXISTS chat_session_agent ON chat_session(agent_id, updated_at)")
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS chat_session_owner ON chat_session(principal_id, updated_at)"
            )
            self._conn.commit()

    def describe(self) -> str:
        return f"sqlite:{self._path}"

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
        with self._lock:
            self._conn.execute(
                "INSERT INTO chat_session (session_id, title, model, created_at, updated_at, agent_id, "
                "principal_id, org_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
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
            self._conn.commit()
        return session

    def get(self, session_id: str) -> Session | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT session_id, title, model, created_at, updated_at, agent_id, principal_id, "
                "org_id FROM chat_session WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            if row is None:
                return None
            messages = self._conn.execute(
                "SELECT role, content, created_at, meta FROM chat_message WHERE session_id = ? ORDER BY id",
                (session_id,),
            ).fetchall()
        return Session(
            row[0],
            row[1],
            row[3],
            row[4],
            row[2],
            [Message(m[0], m[1], m[2], json.loads(m[3] or "{}")) for m in messages],
            row[5],
            principal_id=row[6],
            org_id=row[7],
        )

    def list(
        self, limit: int = 50, agent_id: str | None = None, principal_id: str | None = None, org_id: str | None = None
    ) -> list[Session]:
        where, args = owner_filter(agent_id, principal_id, org_id, "?")
        with self._lock:
            rows = self._conn.execute(
                "SELECT session_id, title, model, created_at, updated_at, agent_id, principal_id, "
                f"org_id FROM chat_session {where}ORDER BY updated_at DESC LIMIT ?",
                (*args, limit),
            ).fetchall()
        return [Session(r[0], r[1], r[3], r[4], r[2], agent_id=r[5], principal_id=r[6], org_id=r[7]) for r in rows]

    def append(self, session_id: str, message: Message) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO chat_message (session_id, role, content, meta, created_at) VALUES (?, ?, ?, ?, ?)",
                (session_id, message.role, message.content, json.dumps(message.meta, default=str), message.created_at),
            )
            self._conn.execute(
                "UPDATE chat_session SET updated_at = ? WHERE session_id = ?", (message.created_at, session_id)
            )
            self._conn.commit()

    def delete(self, session_id: str) -> None:
        with self._lock:
            self._conn.execute(
                "DELETE FROM chat_turn_event WHERE turn_id IN (SELECT turn_id FROM chat_turn WHERE session_id = ?)",
                (session_id,),
            )
            self._conn.execute("DELETE FROM chat_turn WHERE session_id = ?", (session_id,))
            self._conn.execute("DELETE FROM chat_message WHERE session_id = ?", (session_id,))
            self._conn.execute("DELETE FROM chat_session WHERE session_id = ?", (session_id,))
            self._conn.commit()

    # ------------------------------------------------------------ turns (Q11)
    def start_turn(self, session_id: str, turn_id: str, status: str = "queued", fresh: bool = True) -> None:
        """A turn begins, or begins again (a worker that stopped handed it on): its earlier events go. ``fresh``
        False (the API, after queuing): only if the worker has not started it yet, never resetting it."""
        now = _now()
        conflict = "DO UPDATE SET status = excluded.status, updated_at = excluded.updated_at" if fresh else "DO NOTHING"
        with self._lock:
            if fresh:
                self._conn.execute("DELETE FROM chat_turn_event WHERE turn_id = ?", (turn_id,))
            self._conn.execute(
                "INSERT INTO chat_turn (turn_id, session_id, status, created_at, updated_at) VALUES (?, ?, ?, ?, ?) "
                f"ON CONFLICT(turn_id) {conflict}",
                (turn_id, session_id, status, now, now),
            )
            self._conn.commit()

    def add_turn_event(self, turn_id: str, event: dict) -> int:
        with self._lock:
            seq = self._conn.execute(
                "SELECT COALESCE(MAX(seq), 0) + 1 FROM chat_turn_event WHERE turn_id = ?", (turn_id,)
            ).fetchone()[0]
            self._conn.execute(
                "INSERT INTO chat_turn_event (turn_id, seq, event) VALUES (?, ?, ?)",
                (turn_id, seq, json.dumps(event, default=str)),
            )
            self._conn.execute("UPDATE chat_turn SET updated_at = ? WHERE turn_id = ?", (_now(), turn_id))
            self._conn.commit()
        return seq

    def set_turn_status(self, turn_id: str, status: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE chat_turn SET status = ?, updated_at = ? WHERE turn_id = ?", (status, _now(), turn_id)
            )
            self._conn.commit()

    def turn(self, turn_id: str, after: int = 0) -> Turn | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT turn_id, session_id, status, created_at, updated_at FROM chat_turn WHERE turn_id = ?",
                (turn_id,),
            ).fetchone()
            if row is None:
                return None
            events = self._conn.execute(
                "SELECT seq, event FROM chat_turn_event WHERE turn_id = ? AND seq > ? ORDER BY seq", (turn_id, after)
            ).fetchall()
        return Turn(*row, events=[{**json.loads(e), "seq": s} for s, e in events])

    def end_open_turns(self, status: str) -> list[str]:
        """Every turn not yet ended gets ``status`` (the process that ran them stopped); their IDs."""
        with self._lock:
            ids = [
                r[0] for r in self._conn.execute("SELECT turn_id FROM chat_turn WHERE status IN ('queued', 'running')")
            ]
            self._conn.execute(
                "UPDATE chat_turn SET status = ?, updated_at = ? WHERE status IN ('queued', 'running')",
                (status, _now()),
            )
            self._conn.commit()
        return ids

    def open_turn(self, session_id: str) -> Turn | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT turn_id FROM chat_turn WHERE session_id = ? AND status IN ('queued', 'running') "
                "ORDER BY created_at DESC LIMIT 1",
                (session_id,),
            ).fetchone()
        return self.turn(row[0]) if row else None


def owner_filter(agent_id: str | None, principal_id: str | None, org_id: str | None, mark: str) -> tuple[str, tuple]:
    """WHERE clause for one agent's and one person's conversations (their own, plus their
    organization's conversations from before sign-in)."""
    clauses, args = [], []
    if agent_id:
        clauses.append(f"agent_id = {mark}")
        args.append(agent_id)
    if principal_id:
        org = org_id or "agenticplatform"
        clauses.append(
            f"(principal_id = {mark} OR (principal_id IS NULL AND COALESCE(org_id, 'agenticplatform') = {mark}))"
        )
        args += [principal_id, org]
    return (f"WHERE {' AND '.join(clauses)} " if clauses else ""), tuple(args)


def history_for_agent(session: Session, max_messages: int = 12) -> list[dict]:
    """Recent user/assistant turns as chat messages (text only) for the agent's context."""
    return [
        {"role": m.role, "content": m.content}
        for m in session.messages[-max_messages:]
        if m.role in ("user", "assistant") and m.content
    ]
