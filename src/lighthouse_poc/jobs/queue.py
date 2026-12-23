"""The ``JobQueue`` port (spec-async-jobs QD-3, portability map port 18): the engine that hands jobs to workers.

The product never reads the engine: our ``job`` rows are the record. Q2 needs only *enqueue on the caller's
transaction*; picking, heartbeats and stopping a running job come with the worker (Q3). A queued job that is cancelled
stays in the engine's queue and the worker drops it when our row says ``cancelled``.

Adapters: PgQueuer on the operational store (the same connection as our row, so both commit or neither does) and
in-memory for tests.
"""

from __future__ import annotations

import itertools
import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass

from ..exceptions import ConfigurationError
from .store import JobTx


class JobQueue(ABC):
    @abstractmethod
    def enqueue(self, tx: JobTx, entrypoint: str, payload: bytes, *, job_id: str, priority: int = 0) -> int:
        """Add a queue entry inside ``tx``; returns the engine's id for it. ``job_id`` travels in the entry's headers,
        so the worker finds our row."""


@dataclass(frozen=True)
class QueuedEntry:
    queue_job_id: int
    entrypoint: str
    payload: bytes
    job_id: str
    priority: int


class InMemoryJobQueue(JobQueue):
    """Entries kept in a list; entries made in a transaction that rolls back are dropped with it (tests)."""

    def __init__(self):
        self.entries: list[QueuedEntry] = []
        self._ids = itertools.count(1)
        self._lock = threading.Lock()

    def enqueue(self, tx: JobTx, entrypoint: str, payload: bytes, *, job_id: str, priority: int = 0) -> int:
        with self._lock:
            entry = QueuedEntry(next(self._ids), entrypoint, payload, job_id, priority)
            self.entries.append(entry)
        tx.on_rollback(lambda: self._drop(entry))  # in memory: the entry goes when the job's row goes
        return entry.queue_job_id

    def take(self) -> QueuedEntry | None:
        """The next entry for an in-process worker (highest priority first, then oldest), or None."""
        with self._lock:
            if not self.entries:
                return None
            entry = max(self.entries, key=lambda e: (e.priority, -e.queue_job_id))
            self.entries.remove(entry)
            return entry

    def put_back(self, entry: QueuedEntry) -> None:
        """Return an entry the worker could not run yet (a retry, or fair use holding it back)."""
        with self._lock:
            self.entries.append(entry)

    def _drop(self, entry: QueuedEntry) -> None:
        with self._lock:
            if entry in self.entries:
                self.entries.remove(entry)


class PgQueuerJobQueue(JobQueue):
    """PgQueuer (ADR-048) on the operational store: its synchronous enqueue on the transaction's connection."""

    def __init__(self, schema: str, prefix: str):
        from ..platform.ops_store import identifier

        self.schema = identifier(schema, "schema")
        self.prefix = identifier(prefix, "prefix")
        # loaded here, before any worker thread starts: two threads importing PgQueuer at once (the first request's
        # enqueue and the embedded worker) failed with a partly initialised module (Q11 live run)
        try:
            import pgqueuer.adapters.drivers.psycopg  # noqa: F401
            import pgqueuer.adapters.persistence.queries  # noqa: F401
            import pgqueuer.domain.settings  # noqa: F401
        except ImportError as exc:  # never a fallback to memory: jobs would be lost without anyone knowing
            raise ConfigurationError(
                "ops_store is configured but the package pgqueuer is not installed: add 'pgqueuer>=2.3,<3' to the "
                "app's requirements.txt (pip install -e '.[jobs]' locally) and deploy again, "
                "or set the operational store to none"
            ) from exc

    def enqueue(self, tx: JobTx, entrypoint: str, payload: bytes, *, job_id: str, priority: int = 0) -> int:
        from pgqueuer.adapters.drivers.psycopg import SyncPsycopgDriver
        from pgqueuer.adapters.persistence.queries import SyncQueries
        from pgqueuer.domain.settings import DBSettings

        if tx.connection is None:
            raise TypeError("PgQueuerJobQueue needs a Postgres transaction (PostgresJobStore)")
        queries = SyncQueries(
            SyncPsycopgDriver(tx.connection), settings=DBSettings(prefix=self.prefix, db_schema=self.schema)
        )
        return int(queries.enqueue(entrypoint, payload, priority, headers={"lh_job_id": job_id})[0])
