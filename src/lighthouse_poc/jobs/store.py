"""Where jobs are kept (spec-async-jobs QD-3): the ``job`` and ``job_event`` tables of the operational store.

``JobStore.transaction()`` gives one unit of work; the queue adapter enqueues on the same connection, so our row and
the queue entry commit together or not at all (Q0: verified on local Postgres and Lakebase). Two adapters: Postgres
(the operational store, ADR-048; its SQL stays in this module) and in-memory (tests, and ``ops_store.kind: none``
until the worker runs jobs in-process, QD-9).
"""

from __future__ import annotations

import copy
import threading
from abc import ABC, abstractmethod
from contextlib import contextmanager
from dataclasses import fields, replace
from datetime import datetime, timezone
from typing import Any, Callable, Iterator, Sequence

from .errors import DuplicateJob
from .model import Job, JobEvent, JobStatus, JobViewer
from .schedules import SLACK, STUCK, ScheduleStore
from .. import telemetry

UPDATABLE = {
    "status",
    "progress",
    "message",
    "attempts",
    "notice_code",
    "result_ref",
    "result",
    "dedupe_key",
    "queue_job_id",
    "cancel_requested",
    "started_at",
    "finished_at",
}


def jobs_channel(schema: str) -> str:
    """The NOTIFY channel on which every change of a job is announced (its ID only; the live feed, QD-7)."""
    return f"{schema}_jobs"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class JobTx(ABC):
    """One transaction on the job tables. ``connection`` is what a queue adapter enqueues on (None in memory)."""

    connection: Any = None

    def on_rollback(self, undo: Callable[[], None]) -> None:  # noqa: B027 - an optional hook, empty by design
        """Run ``undo`` if this transaction rolls back (a database rolls back by itself: nothing to do)."""

    @abstractmethod
    def insert(self, job: Job) -> Job:
        """Store a new job (``queued_at`` set here). Raises ``DuplicateJob`` when its dedupe key is taken."""

    @abstractmethod
    def get(self, job_id: str, *, lock: bool = False) -> Job | None: ...

    @abstractmethod
    def find_dedupe(self, kind: str, key: str) -> Job | None: ...

    @abstractmethod
    def update(self, job_id: str, **changes: Any) -> Job: ...

    @abstractmethod
    def count(
        self, kind: str, statuses: Sequence[JobStatus], *, principal_id: str | None = None, org_id: str | None = None
    ) -> int: ...

    def lock_scope(self, key: str) -> None:  # noqa: B027 - optional: in memory the transaction is already exclusive
        """Hold a lock on ``key`` until this transaction ends (fair use: count and start as one step)."""

    @abstractmethod
    def ahead(self, job: Job) -> int:
        """Queued jobs of the same kind that were queued before this one (the UI says how many wait, QD-6)."""

    @abstractmethod
    def add_event(
        self, job_id: str, kind: str, *, progress: float | None = None, message: str | None = None
    ) -> JobEvent: ...

    @abstractmethod
    def events(self, job_id: str) -> list[JobEvent]: ...

    @abstractmethod
    def changed(self, viewer: JobViewer, since: datetime, limit: int) -> list[Job]:
        """The viewer's jobs changed after ``since``, oldest change first (the live feed, Q4)."""

    @abstractmethod
    def page(
        self, viewer: JobViewer, *, kind: str | None, statuses: Sequence[JobStatus], limit: int, offset: int
    ) -> tuple[list[Job], int]:
        """The viewer's jobs, newest first, filtered before paging; and how many there are in all."""

    @abstractmethod
    def for_resource(self, kind: str, resource_type: str, resource_id: str, limit: int) -> list[Job]:
        """Jobs of ``kind`` on one resource (a prompt, an evaluation run), newest first, whoever started them: for
        callers that checked access to the resource themselves (Q6)."""

    @abstractmethod
    def open_of_kind(self, kind: str) -> list[Job]:
        """Every queued or running job of ``kind``, whoever started it (Q6: is a prompt version being evaluated)."""

    @abstractmethod
    def clear_results(self, kind: str, before: datetime) -> int:
        """Drop the result of finished ``kind`` jobs that ended before ``before`` (``keep_result_days``); how many."""

    @abstractmethod
    def summary(self, viewer: JobViewer, since: datetime) -> dict[str, int]:
        """The viewer's jobs by status for the Activity page's score cards (Q5): every queued and running job, and
        the finished ones (succeeded, failed, cancelled) that ended at or after ``since``. Every status is a key."""


class JobStore(ABC):
    @abstractmethod
    @contextmanager
    def transaction(self) -> Iterator[JobTx]: ...


def _check_changes(changes: dict[str, Any]) -> None:
    unknown = set(changes) - UPDATABLE
    if unknown:
        raise ValueError(f"job fields that cannot be updated: {sorted(unknown)}")


def _visible(job: Job, viewer: JobViewer) -> bool:
    if viewer.org_id is not None and job.org_id != viewer.org_id:
        return False
    return viewer.sees_org or job.principal_id == viewer.principal_id


# ---------------------------------------------------------------------------------------------------- in memory
class _MemoryTx(JobTx):
    def __init__(self, owner: "InMemoryJobStore"):
        self.o = owner
        self.undo: list[Callable[[], None]] = []

    def on_rollback(self, undo: Callable[[], None]) -> None:
        self.undo.append(undo)

    def insert(self, job: Job) -> Job:
        if job.dedupe_key and self.find_dedupe(job.kind, job.dedupe_key):
            raise DuplicateJob(f"{job.kind} {job.dedupe_key}")
        now = self.o.clock()
        stored = replace(job, queued_at=now, updated_at=now)
        self.o.jobs[job.job_id] = stored
        self.o.order.append(job.job_id)
        return stored

    def get(self, job_id: str, *, lock: bool = False) -> Job | None:
        return self.o.jobs.get(job_id)

    def find_dedupe(self, kind: str, key: str) -> Job | None:
        return next((j for j in self.o.jobs.values() if j.kind == kind and j.dedupe_key == key), None)

    def update(self, job_id: str, **changes: Any) -> Job:
        _check_changes(changes)
        job = replace(self.o.jobs[job_id], **changes, updated_at=self.o.clock())
        self.o.jobs[job_id] = job
        return job

    def count(self, kind, statuses, *, principal_id=None, org_id=None) -> int:
        return sum(
            1
            for j in self.o.jobs.values()
            if j.kind == kind
            and j.status in statuses
            and (principal_id is None or j.principal_id == principal_id)
            and (org_id is None or j.org_id == org_id)
        )

    def ahead(self, job: Job) -> int:
        before = self.o.order[: self.o.order.index(job.job_id)]
        return sum(
            1 for jid in before if self.o.jobs[jid].kind == job.kind and self.o.jobs[jid].status is JobStatus.QUEUED
        )

    def add_event(self, job_id, kind, *, progress=None, message=None) -> JobEvent:
        events = self.o.events.setdefault(job_id, [])
        event = JobEvent(job_id, len(events) + 1, kind, self.o.clock(), progress, message)
        events.append(event)
        return event

    def events(self, job_id: str) -> list[JobEvent]:
        return list(self.o.events.get(job_id, []))

    def changed(self, viewer, since, limit):
        rows = [j for j in self.o.jobs.values() if _visible(j, viewer) and j.updated_at and j.updated_at > since]
        return sorted(rows, key=lambda j: j.updated_at)[:limit]

    def page(self, viewer, *, kind, statuses, limit, offset):
        rows = [self.o.jobs[jid] for jid in reversed(self.o.order)]
        rows = [
            j
            for j in rows
            if _visible(j, viewer) and (kind is None or j.kind == kind) and (not statuses or j.status in statuses)
        ]
        return rows[offset : offset + limit], len(rows)

    def for_resource(self, kind, resource_type, resource_id, limit):
        rows = [
            self.o.jobs[jid]
            for jid in reversed(self.o.order)
            if (j := self.o.jobs[jid]).kind == kind
            and j.resource_type == resource_type
            and j.resource_id == resource_id
        ]
        return rows[:limit]

    def open_of_kind(self, kind):
        return [j for j in self.o.jobs.values() if j.kind == kind and j.status.open]

    def clear_results(self, kind, before):
        old = [
            j
            for j in self.o.jobs.values()
            if j.kind == kind and j.result is not None and j.finished_at is not None and j.finished_at < before
        ]
        for j in old:  # not a change people follow: updated_at stays, so the live feed does not send it again
            self.o.jobs[j.job_id] = replace(j, result=None)
        return len(old)

    def summary(self, viewer, since):
        counts = {s.value: 0 for s in JobStatus}
        for j in self.o.jobs.values():
            if _visible(j, viewer) and (j.status.open or (j.finished_at is not None and j.finished_at >= since)):
                counts[j.status.value] += 1
        return counts


class InMemoryJobStore(JobStore):
    """Jobs in this process only (tests; QD-9's in-process mode). A failed transaction leaves nothing behind."""

    def __init__(self, clock: Callable[[], datetime] = utcnow):
        self.clock = clock
        self.jobs: dict[str, Job] = {}
        self.order: list[str] = []
        self.events: dict[str, list[JobEvent]] = {}
        self._lock = threading.RLock()

    @contextmanager
    def transaction(self) -> Iterator[JobTx]:
        with self._lock:
            saved = (dict(self.jobs), list(self.order), copy.deepcopy(self.events))
            tx = _MemoryTx(self)
            try:
                yield tx
            except BaseException:
                self.jobs, self.order, self.events = saved
                for undo in reversed(tx.undo):
                    undo()
                raise


# ---------------------------------------------------------------------------------------------------- Postgres
_COLUMNS = [f.name for f in fields(Job)]


def _job(row: dict[str, Any]) -> Job:
    values = {k: row[k] for k in _COLUMNS if k in row}
    values["status"] = JobStatus(values["status"])
    return Job(**values)


class _PostgresTx(JobTx):
    def __init__(self, connection, schema: str):
        self.connection = connection
        self.t = f"{schema}.job"
        self.e = f"{schema}.job_event"
        self.channel = jobs_channel(schema)

    def _rows(self, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
        from psycopg.rows import dict_row

        with self.connection.cursor(row_factory=dict_row) as cur:
            cur.execute(sql, params)
            return cur.fetchall() if cur.description else []

    def insert(self, job: Job) -> Job:
        import psycopg
        from psycopg.types.json import Jsonb

        try:
            with self.connection.transaction():  # a savepoint: a duplicate leaves the outer one usable
                rows = self._rows(
                    f"INSERT INTO {self.t} (job_id, kind, payload_version, org_id, principal_id, resource_type, "
                    "resource_id, status, dedupe_key, result) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
                    "RETURNING *",
                    (
                        job.job_id,
                        job.kind,
                        job.payload_version,
                        job.org_id,
                        job.principal_id,
                        job.resource_type,
                        job.resource_id,
                        job.status.value,
                        job.dedupe_key,
                        Jsonb(job.result) if job.result is not None else None,
                    ),
                )
        except psycopg.errors.UniqueViolation as exc:
            raise DuplicateJob(f"{job.kind} {job.dedupe_key}") from exc
        return _job(rows[0])

    def get(self, job_id: str, *, lock: bool = False) -> Job | None:
        rows = self._rows(f"SELECT * FROM {self.t} WHERE job_id = %s" + (" FOR UPDATE" if lock else ""), (job_id,))
        return _job(rows[0]) if rows else None

    def find_dedupe(self, kind: str, key: str) -> Job | None:
        rows = self._rows(f"SELECT * FROM {self.t} WHERE kind = %s AND dedupe_key = %s", (kind, key))
        return _job(rows[0]) if rows else None

    def update(self, job_id: str, **changes: Any) -> Job:
        from psycopg.types.json import Jsonb

        _check_changes(changes)
        values = {
            k: (v.value if isinstance(v, JobStatus) else Jsonb(v) if k == "result" and v is not None else v)
            for k, v in changes.items()
        }
        sets = ", ".join(f"{k} = %s" for k in values)
        rows = self._rows(
            f"UPDATE {self.t} SET {sets}, updated_at = now() WHERE job_id = %s RETURNING *", (*values.values(), job_id)
        )
        if not rows:
            raise KeyError(job_id)
        return _job(rows[0])

    def count(self, kind, statuses, *, principal_id=None, org_id=None) -> int:
        sql = f"SELECT count(*) AS n FROM {self.t} WHERE kind = %s AND status = ANY(%s)"
        params: list[Any] = [kind, [s.value for s in statuses]]
        if principal_id is not None:
            sql += " AND principal_id = %s"
            params.append(principal_id)
        if org_id is not None:
            sql += " AND org_id = %s"
            params.append(org_id)
        return int(self._rows(sql, params)[0]["n"])

    def lock_scope(self, key: str) -> None:
        self._rows("SELECT pg_advisory_xact_lock(hashtext(%s))", (key,))

    def ahead(self, job: Job) -> int:
        return int(
            self._rows(
                f"SELECT count(*) AS n FROM {self.t} WHERE kind = %s AND status = 'queued' "
                "AND (queued_at, job_id) < (%s, %s)",
                (job.kind, job.queued_at, job.job_id),
            )[0]["n"]
        )

    def add_event(self, job_id, kind, *, progress=None, message=None) -> JobEvent:
        self._rows("SELECT pg_notify(%s, %s)", (self.channel, job_id))  # delivered on commit; only the job ID
        row = self._rows(
            f"INSERT INTO {self.e} (job_id, seq, kind, progress, message) "
            f"SELECT %s, coalesce(max(seq), 0) + 1, %s, %s, %s FROM {self.e} WHERE job_id = %s RETURNING *",
            (job_id, kind, progress, message, job_id),
        )[0]
        return JobEvent(row["job_id"], row["seq"], row["kind"], row["at"], row["progress"], row["message"])

    def events(self, job_id: str) -> list[JobEvent]:
        return [
            JobEvent(r["job_id"], r["seq"], r["kind"], r["at"], r["progress"], r["message"])
            for r in self._rows(f"SELECT * FROM {self.e} WHERE job_id = %s ORDER BY seq", (job_id,))
        ]

    def changed(self, viewer, since, limit):
        where, params = self._scope(viewer)
        rows = self._rows(
            f"SELECT * FROM {self.t} WHERE {' AND '.join(where)} AND updated_at > %s ORDER BY updated_at, job_id LIMIT %s",
            (*params, since, limit),
        )
        return [_job(r) for r in rows]

    def _scope(self, viewer) -> tuple[list[str], list[Any]]:
        where, params = ["TRUE"], []
        if viewer.org_id is not None:
            where.append("org_id = %s")
            params.append(viewer.org_id)
        if not viewer.sees_org:
            where.append("principal_id IS NOT DISTINCT FROM %s")
            params.append(viewer.principal_id)
        return where, params

    def page(self, viewer, *, kind, statuses, limit, offset):
        where, params = ["TRUE"], []
        if viewer.org_id is not None:
            where.append("org_id = %s")
            params.append(viewer.org_id)
        if not viewer.sees_org:
            where.append("principal_id IS NOT DISTINCT FROM %s")
            params.append(viewer.principal_id)
        if kind is not None:
            where.append("kind = %s")
            params.append(kind)
        if statuses:
            where.append("status = ANY(%s)")
            params.append([s.value for s in statuses])
        rows = self._rows(
            f"SELECT *, count(*) OVER () AS total FROM {self.t} WHERE {' AND '.join(where)} "
            "ORDER BY queued_at DESC, job_id DESC LIMIT %s OFFSET %s",
            (*params, limit, offset),
        )
        if rows:
            return [_job(r) for r in rows], int(rows[0]["total"])
        if offset:  # past the end: still say how many there are
            return [], int(
                self._rows(f"SELECT count(*) AS n FROM {self.t} WHERE {' AND '.join(where)}", params)[0]["n"]
            )
        return [], 0

    def for_resource(self, kind, resource_type, resource_id, limit):
        rows = self._rows(
            f"SELECT * FROM {self.t} WHERE resource_type = %s AND resource_id = %s AND kind = %s "
            "ORDER BY queued_at DESC, job_id DESC LIMIT %s",
            (resource_type, resource_id, kind, limit),
        )
        return [_job(r) for r in rows]

    def open_of_kind(self, kind):
        rows = self._rows(
            f"SELECT * FROM {self.t} WHERE kind = %s AND status IN ('queued', 'running') ORDER BY queued_at", (kind,)
        )
        return [_job(r) for r in rows]

    def clear_results(self, kind, before):
        rows = self._rows(
            f"UPDATE {self.t} SET result = NULL WHERE kind = %s AND result IS NOT NULL "
            "AND finished_at < %s RETURNING job_id",
            (kind, before),
        )
        return len(rows)

    def summary(self, viewer, since):
        where, params = self._scope(viewer)
        rows = self._rows(
            f"SELECT status, count(*) AS n FROM {self.t} WHERE {' AND '.join(where)} "
            "AND (status IN ('queued', 'running') OR finished_at >= %s) GROUP BY status",
            (*params, since),
        )
        counts = {s.value: 0 for s in JobStatus}
        counts.update({r["status"]: int(r["n"]) for r in rows})
        return counts


class PostgresJobStore(JobStore):
    """The operational store's job tables (ADR-048). ``connect`` returns a psycopg connection in autocommit
    (``OpsStore.connect``); each transaction uses its own connection and closes it."""

    def __init__(self, connect: Callable[[], Any], schema: str):
        from ..platform.ops_store import identifier

        self._connect = connect
        self.schema = identifier(schema, "schema")

    @contextmanager
    def transaction(self) -> Iterator[JobTx]:
        connection = self._connect()
        try:
            with telemetry.span("lakebase", "jobs"), connection.transaction():
                yield _PostgresTx(connection, self.schema)
        finally:
            connection.close()


class PostgresScheduleStore(ScheduleStore):
    """``schedule_run`` (ops revision ops_0002): one ``UPDATE`` claims a round, so one worker of many runs it."""

    def __init__(self, connect: Callable[[], Any], schema: str):
        from ..platform.ops_store import identifier

        self._connect = connect
        self.t = f"{identifier(schema, 'schema')}.schedule_run"

    def _rows(self, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
        from psycopg.rows import dict_row

        connection = self._connect()
        try:
            with connection.cursor(row_factory=dict_row) as cur:
                cur.execute(sql, params)
                return list(cur.fetchall()) if cur.description else []
        finally:
            connection.close()

    def claim(self, name: str, every: float) -> bool:
        rows = self._rows(
            f"INSERT INTO {self.t} AS s (name, last_started, runs) VALUES (%s, now(), 1) "
            "ON CONFLICT (name) DO UPDATE SET last_started = now(), runs = s.runs + 1 "
            "WHERE s.last_started IS NULL OR (s.last_started <= now() - make_interval(secs => %s) "
            "AND (s.last_finished >= s.last_started OR s.last_started <= now() - make_interval(secs => %s))) "
            "RETURNING name",
            (name, every * SLACK, every * STUCK),
        )
        return bool(rows)

    def finish(self, name: str, status: str) -> None:
        self._rows(f"UPDATE {self.t} SET last_finished = now(), last_status = %s WHERE name = %s", (status[:100], name))

    def last(self) -> list[dict[str, Any]]:
        return self._rows(f"SELECT name, last_started, last_finished, last_status, runs FROM {self.t} ORDER BY name")
