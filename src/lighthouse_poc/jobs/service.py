"""``JobService``: the one way to start, follow and cancel background work (spec-async-jobs Q2, QD-3 to QD-6).

- **Enqueue** checks the kind's permission, validates the payload, applies dedupe and the waiting limit, and writes
  our ``job`` row and the queue entry in one transaction.
- **Dedupe** (QD-4): the same request again returns the first job while it is queued, running or succeeded; a failed
  or cancelled job gives its key up, so asking again starts a new one. Keys are per organization.
- **Fair use** (QD-6): at most ``per_person`` and ``per_org`` jobs of a kind run at once (``admission``, asked by the
  worker before it starts one); a person has at most ``queued_per_person`` waiting per kind.
- **Access** (QD-5): a person sees their own jobs, with ``job.view.all`` their organization's; another
  organization's job is not found. ``recheck`` asks again as the person before the work starts.
- **Transitions** for the worker (Q3): ``start``, ``progress``, ``succeed``, ``fail``; ``cancel`` for people.
"""

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, Callable, Mapping, Sequence

from pydantic import BaseModel

from ..impact import Impact
from ..logging_config import get_logger
from .access import CANCEL, VIEW, VIEW_ALL, JobAccess, OpenJobAccess
from .errors import (
    NOTICE_ACCESS_CHANGED,
    NOTICE_CANCELLED,
    NOTICE_FAILED,
    NOTICE_INTERRUPTED,
    DuplicateJob,
    JobLimitReached,
    JobNotCancellable,
    JobNotFound,
    JobPayloadInvalid,
)
from .kinds import JobKind, JobKindRegistry
from .model import OPEN_STATUSES as OPEN
from .model import Admission, Enqueued, Job, JobEvent, JobPage, JobStatus, JobViewer, Requester
from .queue import JobQueue
from .store import JobStore, JobTx, utcnow
from .. import telemetry

PAGE_SIZES = (10, 25, 50, 100)  # ADR-022


@dataclass(frozen=True)
class FairUse:
    """Defaults for every kind; a kind may set its own ``per_person``/``per_org`` (profile section ``jobs``).

    ``overrides`` (X-68, ADR-051) gives what superadmins saved in the app: kind -> values, ``*`` for every kind. For one
    value of one kind the first that is set counts: saved for the kind, the profile's for the kind, the kind's own
    default (code), saved for every kind, the profile's for every kind."""

    per_person: int = 2
    per_org: int = 8
    queued_per_person: int = 20
    kinds: dict[str, dict[str, int]] = field(default_factory=dict)  # kind -> {"per_person": n, "per_org": m}
    overrides: Callable[[], Mapping[str, Mapping[str, int]]] | None = field(default=None, compare=False)
    source: Any = field(default=None, compare=False)  # what ``overrides`` reads (refreshed after a save)

    def _saved(self) -> Mapping[str, Mapping[str, int]]:
        if self.overrides is None:
            return {}
        try:
            return self.overrides() or {}
        except Exception:  # noqa: BLE001 - the tables not answering: the profile's values, never a stop
            return {}

    @staticmethod
    def _of(table: Mapping[str, Mapping[str, int]], kind: JobKind) -> Mapping[str, int]:
        # a process's own variant of a kind (``chat.turn.local.p<id>``, Q11) takes the limits set for the kind
        return table.get(kind.name) or table.get(kind.name.split(".local.")[0], {})

    def _value(self, kind: JobKind, name: str, own_default: int | None, default: int) -> int:
        saved = self._saved()
        for value in (
            self._of(saved, kind).get(name),
            self._of(self.kinds, kind).get(name),
            own_default,
            saved.get("*", {}).get(name),
        ):
            if value:
                return int(value)
        return int(default)

    def limits(self, kind: JobKind) -> tuple[int, int]:
        return (
            self._value(kind, "per_person", kind.per_person, self.per_person),
            self._value(kind, "per_org", kind.per_org, self.per_org),
        )

    def queued(self, kind: JobKind) -> int:
        """How many jobs of the kind one person may have waiting."""
        return self._value(kind, "queued_per_person", None, self.queued_per_person)

    def max_concurrent(self, default: int) -> int:
        """Jobs one worker runs at once: saved for every kind, else the profile's (read when a worker starts)."""
        return int(self._saved().get("*", {}).get("max_concurrent") or default)


class JobService:
    def __init__(
        self,
        store: JobStore,
        queue: JobQueue,
        kinds: JobKindRegistry,
        *,
        access: JobAccess | None = None,
        fair_use: FairUse | None = None,
        logger: logging.Logger | None = None,
        clock: Callable[[], datetime] = utcnow,
        new_id: Callable[[], str] = lambda: uuid.uuid4().hex,
    ):
        self.store = store
        self.queue = queue
        self.kinds = kinds
        self.access = access or OpenJobAccess()
        self.fair_use = fair_use or FairUse()
        self.logger = logger or get_logger("lighthouse_poc.jobs")
        self.clock = clock
        self.new_id = new_id
        self._change_listeners: list[Callable[[Job], None]] = []
        self._listeners: list[Callable[[Job], None]] = []

    # ------------------------------------------------------------------ enqueue
    def enqueue(
        self, requester: Requester, kind_name: str, payload: BaseModel | dict[str, Any], *, priority: int = 0
    ) -> Enqueued:
        return self.enqueue_all(requester, kind_name, [payload], priority=priority)[0]

    def enqueue_all(
        self,
        requester: Requester,
        kind_name: str,
        payloads: Sequence[BaseModel | dict[str, Any]],
        *,
        priority: int = 0,
    ) -> list[Enqueued]:
        """Queue every request or none (X-87): one transaction, so a waiting limit or a failing queue leaves nothing
        behind. The same request twice (here or already waiting) gets the first job."""
        kind = self.kinds.get(kind_name)
        self.access.require(requester, kind.permission)
        return self._enqueue_all(requester, kind, payloads, priority)

    def enqueue_system(self, kind_name: str, payload: BaseModel | dict[str, Any] | None = None) -> Enqueued:
        """Ask for a job of the system (``JobKind.system``): no person owns it, so none is checked, shown it in Activity
        or told when it ends. The same request while one waits or runs gets that job (the kind's dedupe)."""
        kind = self.kinds.get(kind_name)
        if not kind.system:
            raise JobPayloadInvalid(f"job kind {kind_name} is not a system job")
        return self._enqueue_all(Requester(None, None), kind, [payload or {}], 0)[0]

    def _enqueue_all(
        self, requester: Requester, kind: JobKind, payloads: Sequence[BaseModel | dict[str, Any]], priority: int
    ) -> list[Enqueued]:
        prepared = [self._prepared(requester, kind, payload) for payload in payloads]
        try:
            found = self._store_all(requester, kind, prepared, priority)
        except DuplicateJob:  # one of them was queued at the same moment by another thread: now it is found
            found = self._store_all(requester, kind, prepared, priority)
        for enqueued in found:  # after the commit
            self._announce(enqueued, kind)
        return found

    def _prepared(
        self, requester: Requester, kind: JobKind, payload: BaseModel | dict[str, Any]
    ) -> tuple[str | None, tuple[str | None, str | None], bytes]:
        request = kind.validate(payload)
        raw = kind.dedupe_key(request)
        owner = f"{requester.principal_id}:" if kind.dedupe_per_person else ""
        key = f"{requester.org_id or '-'}:{owner}{raw}" if raw else None
        envelope = {"v": kind.payload_version, "payload": request.model_dump(mode="json")}
        if parent := telemetry.traceparent():  # the job's lines carry the trace of the request that started it
            envelope["traceparent"] = parent
        return key, kind.resource(request), json.dumps(envelope, sort_keys=True).encode()

    def _store_all(self, requester: Requester, kind: JobKind, prepared: list, priority: int) -> list[Enqueued]:
        found: list[Enqueued] = []
        with self.store.transaction() as tx:
            for key, (resource_type, resource_id), body in prepared:
                if key and (first := tx.find_dedupe(kind.name, key)):
                    found.append(Enqueued(first, False))
                    continue
                self._check_waiting(tx, kind, requester)
                job = tx.insert(
                    Job(
                        job_id=self.new_id(),
                        kind=kind.name,
                        payload_version=kind.payload_version,
                        org_id=requester.org_id,
                        principal_id=requester.principal_id,
                        resource_type=resource_type,
                        resource_id=resource_id,
                        dedupe_key=key,
                    )
                )
                queue_id = self.queue.enqueue(tx, kind.name, body, job_id=job.job_id, priority=priority)
                job = tx.update(job.job_id, queue_job_id=queue_id)
                tx.add_event(job.job_id, "queued")
                found.append(Enqueued(job, True))
        return found

    def _announce(self, enqueued: Enqueued, kind: JobKind) -> None:
        job = enqueued.job
        if not enqueued.created:
            self._deduped(job)
            return
        self.logger.info(
            "job queued",
            extra={
                "kpi_name": "jobs_queued",
                "job_id": job.job_id,
                "job_kind": kind.name,
                "org_id": job.org_id,
                "queue_job_id": job.queue_job_id,
            },
        )
        for listener in list(self._listeners):  # after the commit: the embedded worker wakes up (Q3)
            try:
                listener(job)
            except Exception:  # noqa: BLE001 - a listener never fails the enqueue; the worker also polls
                self.logger.exception("job listener failed", extra={"job_id": job.job_id, "job_kind": kind.name})
        self._changed(job)

    def on_enqueued(self, listener: Callable[[Job], None]) -> None:
        """Call ``listener`` with every new job once it is committed (the embedded worker's wake-up, Q3)."""
        self._listeners.append(listener)

    # ------------------------------------------------------------------ live updates (Q4)
    def on_change(self, listener: Callable[[Job], None]) -> None:
        """Call ``listener`` with a job after each committed change made by this process (the live feed's wake-up;
        changes made by another process arrive through the store's NOTIFY, QD-7)."""
        self._change_listeners.append(listener)

    def _changed(self, job: Job) -> None:
        for listener in list(self._change_listeners):
            try:
                listener(job)
            except Exception:  # noqa: BLE001 - a listener never fails the change; the feed also polls
                self.logger.exception("job change listener failed", extra={"job_id": job.job_id})

    def changes(self, viewer: JobViewer, since: datetime, limit: int = 50) -> list[Job]:
        """The viewer's jobs changed after ``since`` (scoped like ``list``), oldest change first."""
        with self.store.transaction() as tx:
            return tx.changed(viewer, since, limit)

    def _deduped(self, first: Job) -> Enqueued:
        self.logger.info(
            "job deduplicated", extra={"kpi_name": "jobs_deduplicated", "job_id": first.job_id, "job_kind": first.kind}
        )
        return Enqueued(first, False)

    def _check_waiting(self, tx: JobTx, kind: JobKind, requester: Requester) -> None:
        if requester.principal_id is None:
            return
        waiting = tx.count(kind.name, (JobStatus.QUEUED,), principal_id=requester.principal_id, org_id=requester.org_id)
        if waiting >= self.fair_use.queued(kind):
            self.logger.info(
                "job waiting limit",
                extra={"kpi_name": "jobs_waiting_limit", "job_kind": kind.name, "org_id": requester.org_id},
            )
            raise JobLimitReached(f"{waiting} jobs of kind {kind.name} are already waiting for this person")

    # ------------------------------------------------------------------ read
    def viewer(self, requester: Requester) -> JobViewer:
        """What the person may see; raises the access layer's refusal without ``job.view``."""
        self.access.require(requester, VIEW)
        return JobViewer(requester.principal_id, requester.org_id, self.access.allows(requester, VIEW_ALL))

    def get(self, requester: Requester, job_id: str) -> Job:
        viewer = self.viewer(requester)
        with self.store.transaction() as tx:
            job = tx.get(job_id)
        return self.shown_to(requester, self._visible(job, viewer, job_id))

    def events(self, requester: Requester, job_id: str) -> list[JobEvent]:
        job = self.get(requester, job_id)
        with self.store.transaction() as tx:
            return tx.events(job.job_id)

    def list(
        self,
        requester: Requester,
        *,
        kind: str | None = None,
        statuses: Sequence[JobStatus] = (),
        limit: int = 10,
        offset: int = 0,
        mine: bool = False,
    ) -> JobPage:
        """One page of the jobs the person may see, newest first; ``mine``: only their own, also for someone who sees
        the organization's (a page that lists the person's own runs, the Playground's history: Q7). ``mine`` needs no
        ``job.view``: the route that asks checked the permission of its own page."""
        viewer = JobViewer(requester.principal_id, requester.org_id) if mine else self.viewer(requester)
        limit = limit if limit in PAGE_SIZES else PAGE_SIZES[0]
        offset = max(0, offset)
        with self.store.transaction() as tx:
            items, total = tx.page(viewer, kind=kind, statuses=tuple(statuses), limit=limit, offset=offset)
        return JobPage([self.shown_to(requester, job) for job in items], total, limit, offset)

    def summary(self, requester: Requester, since: datetime) -> dict[str, int]:
        """Counts by status for the Activity page (Q5), scoped like ``list``: open jobs, and those finished since
        ``since`` (the person's local midnight, sent by the page)."""
        viewer = self.viewer(requester)
        with self.store.transaction() as tx:
            return tx.summary(viewer, since)

    def own(self, requester: Requester, kind: str, job_id: str) -> Job:
        """One of the person's own jobs of ``kind`` with its whole result (no ``result_view``): for a page that shows
        the person what their run answered (the Playground's history, Q7). Anyone else's job, also with
        ``job.view.all``, and a job of another kind are not found."""
        with self.store.transaction() as tx:
            job = tx.get(job_id)
        if (
            job is None
            or job.kind != kind
            or job.principal_id != requester.principal_id
            or (requester.org_id is not None and job.org_id != requester.org_id)
        ):
            raise JobNotFound(f"job {job_id} not found")
        return job

    def for_resource(self, kind: str, resource_type: str, resource_id: str, limit: int = 20) -> list[Job]:
        """Jobs of ``kind`` on one resource, newest first, whoever started them (Q6). Only for callers that checked
        the person's access to the resource themselves (the prompt's scope, ADR-043): nothing here is scoped."""
        with self.store.transaction() as tx:
            return tx.for_resource(kind, resource_type, resource_id, limit)

    def open_jobs(self, kind: str) -> list[Job]:
        """Every queued or running job of ``kind``, whoever started it (Q6). Not scoped: for checks that refuse an
        action while work on a resource is under way (retiring a prompt version), never for showing jobs."""
        with self.store.transaction() as tx:
            return tx.open_of_kind(kind)

    def clear_results(self, kind: str, before: datetime) -> int:
        """Drop the results of ``kind`` jobs that finished before ``before`` (the kind's ``keep_result_days``)."""
        with self.store.transaction() as tx:
            cleared = tx.clear_results(kind, before)
        if cleared:
            self.logger.info(
                "job results cleared", extra={"kpi_name": "job_results_cleared", "job_kind": kind, "count": cleared}
            )
        return cleared

    def label(self, kind: str) -> str:
        """The kind's label for people (Q5); its name when the kind is unknown here or has none."""
        return (self.kinds.get(kind).label or kind) if kind in self.kinds else kind

    def shown_to(self, requester: Requester, job: Job) -> Job:
        """The job as this person may read it: without its result when the kind names a ``result_permission`` the
        person lacks and the job is not theirs (an auditor sees that the doctor ran, not what it found); a kind with a
        ``result_view`` shows only that, to everyone; a kind unknown here shows no result. Every read that leaves the
        service goes through it: get, list, cancel and the live feed (Q4)."""
        if job.result is None:
            return job
        if job.kind not in self.kinds:  # nothing here says who may read it (Q6 review)
            return replace(job, result=None)
        kind = self.kinds.get(job.kind)
        if kind.result_view is not None:
            job = replace(job, result=kind.result_view(job.result))
        if job.principal_id == requester.principal_id:
            return job
        needed = kind.result_permission
        if needed is None or self.access.allows(requester, needed, owner_id=job.principal_id, job_id=job.job_id):
            return job
        return replace(job, result=None)

    def ahead(self, job: Job) -> int:
        with self.store.transaction() as tx:
            return tx.ahead(job) if job.status is JobStatus.QUEUED else 0

    @staticmethod
    def _visible(job: Job | None, viewer: JobViewer, job_id: str) -> Job:
        if (
            job is None
            or (viewer.org_id is not None and job.org_id != viewer.org_id)
            or (not viewer.sees_org and job.principal_id != viewer.principal_id)
        ):
            raise JobNotFound(f"job {job_id} not found")  # another organization's job: not found
        return job

    # ------------------------------------------------------------------ cancel
    def cancel(self, requester: Requester, job_id: str) -> Job:
        """A queued job is cancelled at once; a running one is asked to stop (the worker ends it, Q3)."""
        visible = self.get(requester, job_id)
        self.access.require(requester, CANCEL, owner_id=visible.principal_id, job_id=job_id)
        return self.shown_to(requester, self._stop(job_id))

    def stop_started_for(self, job_id: str) -> Job | None:
        """Stop a job that something else started on behalf of a group (an upgrade's evaluations, MM3): the caller has
        checked that the person may stop the whole. A job that has ended is left as it is (None)."""
        try:
            return self._stop(job_id)
        except (JobNotCancellable, JobNotFound):
            return None

    def _stop(self, job_id: str) -> Job:
        with self.store.transaction() as tx:
            job = tx.get(job_id, lock=True)
            if job is None:
                raise JobNotFound(f"job {job_id} not found")
            kind = self.kinds.get(job.kind) if job.kind in self.kinds else None
            if not job.status.open:
                raise JobNotCancellable(f"job {job_id} has finished ({job.status.value})")
            if job.status is JobStatus.QUEUED:
                job = tx.update(
                    job_id,
                    status=JobStatus.CANCELLED,
                    cancel_requested=True,
                    dedupe_key=None,
                    notice_code=NOTICE_CANCELLED,
                    finished_at=self.clock(),
                )
                tx.add_event(job_id, "cancelled")
            elif kind is not None and not kind.cancellable:
                raise JobNotCancellable(f"job kind {job.kind} cannot be stopped once it runs")
            elif not job.cancel_requested:
                job = tx.update(job_id, cancel_requested=True)
                tx.add_event(job_id, "cancel_requested")
        self.logger.info(
            "job cancel",
            extra={"kpi_name": "jobs_cancelled", "job_id": job_id, "job_kind": job.kind, "status": job.status.value},
        )
        self._changed(job)
        return job

    def room(self, requester: Requester, kind_name: str) -> tuple[int, int]:
        """(jobs of the kind this person has waiting, how many may wait): what an all-or-none start (X-87) checks first."""
        kind = self.kinds.get(kind_name)
        with self.store.transaction() as tx:
            waiting = tx.count(
                kind.name, (JobStatus.QUEUED,), principal_id=requester.principal_id, org_id=requester.org_id
            )
        return waiting, self.fair_use.queued(kind)

    def states(self, job_ids: Sequence[str]) -> dict[str, Job]:
        """The jobs by ID, for a caller that has already checked whose they are (an organization's upgrade, MM3); an ID
        that is not found is left out."""
        found: dict[str, Job] = {}
        with self.store.transaction() as tx:
            for job_id in dict.fromkeys(i for i in job_ids if i):
                job = tx.get(job_id)
                if job is not None:
                    found[job_id] = job
        return found

    def cancel_impact(self, requester: Requester, job_id: str) -> Impact:
        """What cancelling would do, asked before it is done (ADR-037): the same checks as ``cancel``."""
        job = self.get(requester, job_id)
        self.access.require(requester, CANCEL, owner_id=job.principal_id, job_id=job_id)
        kind = self.kinds.get(job.kind) if job.kind in self.kinds else None
        impact = Impact()
        if not job.status.open:
            impact.block(f"It has finished ({job.status.value}).", "Nothing to cancel: open the job for its result.")
        elif job.status is JobStatus.QUEUED:
            impact.effects.append("It will not start, and nothing it would have saved is saved.")
            impact.effects.append("Starting the same request again later starts a new job.")
        elif kind is not None and not kind.cancellable:
            impact.block("This kind of work cannot be stopped once it runs.", "Wait for it to finish.")
        else:
            impact.effects.append("It stops at its next safe point; what it has not saved yet is not saved.")
            if job.cancel_requested:
                impact.effects.append("Someone has already asked it to stop.")
        return impact

    # ------------------------------------------------------------------ worker side (Q3)
    def admission(self, job: Job) -> Admission:
        """May this queued job start now (QD-6)? Running jobs of its kind are counted per person and per org."""
        kind = self.kinds.get(job.kind)
        per_person, per_org = self.fair_use.limits(kind)
        running = (JobStatus.RUNNING,)
        with self.store.transaction() as tx:
            if job.principal_id and tx.count(kind.name, running, principal_id=job.principal_id) >= per_person:
                return Admission(False, "per_person", tx.ahead(job))
            if job.org_id and tx.count(kind.name, running, org_id=job.org_id) >= per_org:
                return Admission(False, "per_org", tx.ahead(job))
        return Admission(True)

    def claim(self, job_id: str) -> tuple[Job, Admission]:
        """``_claim``, then the live feed hears of a start or an interruption (after the commit, Q4)."""
        job, admission = self._claim(job_id)
        if admission.start or admission.reason == NOTICE_INTERRUPTED:
            self._changed(job)
        return job, admission

    def _claim(self, job_id: str) -> tuple[Job, Admission]:
        """Start a queued job if fair use allows it (QD-6), as one step under a lock per kind and organization, so two
        workers picking at the same moment cannot both pass the limit. A running job (picked again after a lost
        worker) restarts without counting itself. Returns the job as it now is and the admission."""
        with self.store.transaction() as tx:
            job = tx.get(job_id)
            if job is None:
                raise JobNotFound(f"job {job_id} not found")
            kind = self.kinds.get(job.kind)
            tx.lock_scope(f"lighthouse_job:{kind.name}:{job.org_id or '-'}")
            job = tx.get(job_id, lock=True)
            if not job.status.open:
                return job, Admission(False, job.status.value)
            if job.status is JobStatus.QUEUED:
                per_person, per_org = self.fair_use.limits(kind)
                running = (JobStatus.RUNNING,)
                if job.principal_id and tx.count(kind.name, running, principal_id=job.principal_id) >= per_person:
                    return job, Admission(False, "per_person", tx.ahead(job))
                if job.org_id and tx.count(kind.name, running, org_id=job.org_id) >= per_org:
                    return job, Admission(False, "per_org", tx.ahead(job))
            if self._lost_too_often(tx, job, kind):
                return tx.get(job_id), Admission(False, NOTICE_INTERRUPTED)
            again = job.status is JobStatus.RUNNING
            job = tx.update(job_id, status=JobStatus.RUNNING, started_at=self.clock(), attempts=job.attempts + 1)
            tx.add_event(job_id, "restarted" if again else "started")
        return job, Admission(True)

    def _lost_too_often(self, tx: JobTx, job: Job, kind: JobKind) -> bool:
        """A running job picked again after its worker was lost runs once more (QD-4); one that has already used
        its tries and one restart (it may be what kills the worker) fails with ``job_interrupted`` instead."""
        if job.status is not JobStatus.RUNNING or job.attempts < kind.retries + 2:
            return False
        tx.update(
            job.job_id,
            status=JobStatus.FAILED,
            notice_code=NOTICE_INTERRUPTED,
            dedupe_key=None,
            finished_at=self.clock(),
        )
        tx.add_event(job.job_id, "failed", message="Its worker stopped again while running it")
        self.logger.error(
            "job interrupted too often",
            extra={"kpi_name": "jobs_interrupted", "job_id": job.job_id, "job_kind": job.kind, "attempt": job.attempts},
        )
        return True

    def recheck(self, job_id: str) -> Job:
        """QD-5: may the person who asked still do this? If not, the job fails with ``job_access_changed``. A kind with
        ``recheck=False`` (it completes an act already written) and a system job (no person) run without it."""
        with self.store.transaction() as tx:
            job = tx.get(job_id)
        if job is None:
            raise JobNotFound(f"job {job_id} not found")
        kind = self.kinds.get(job.kind)
        requester = Requester(job.principal_id, job.org_id)
        if (
            job.principal_id is None
            or not kind.recheck
            or self.access.allows(requester, kind.permission, owner_id=job.principal_id, job_id=job_id)
        ):
            return job
        self.logger.warning(
            "job refused on recheck",
            extra={"kpi_name": "jobs_refused_on_recheck", "job_id": job_id, "job_kind": job.kind, "org_id": job.org_id},
        )
        return self._finish(job_id, JobStatus.FAILED, NOTICE_ACCESS_CHANGED, event="failed")

    def start(self, job_id: str) -> Job:
        """Queued → running. A running job is picked again after its worker was lost (heartbeat): it runs once more,
        which is why handlers are idempotent (QD-4). A finished job is left as it is (the caller skips it)."""
        with self.store.transaction() as tx:
            job = tx.get(job_id, lock=True)
            if job is None:
                raise JobNotFound(f"job {job_id} not found")
            if not job.status.open:
                return job
            if job.kind in self.kinds and self._lost_too_often(tx, job, self.kinds.get(job.kind)):
                return tx.get(job_id)
            again = job.status is JobStatus.RUNNING
            job = tx.update(job_id, status=JobStatus.RUNNING, started_at=self.clock(), attempts=job.attempts + 1)
            tx.add_event(job_id, "restarted" if again else "started")
        self._changed(job)
        return job

    def requeue(self, job_id: str, message: str | None = None) -> Job:
        """Running → queued: the attempt failed and the kind retries it (the worker re-queues the entry)."""
        return self._transition(
            job_id, (JobStatus.RUNNING,), "retry", {"status": JobStatus.QUEUED, "message": message}, message=message
        )

    def hand_back(self, job_id: str) -> Job:
        """Running → queued: its worker is stopping (a deploy, a restart) and the next one runs it (Q14). The stop is
        not the job's fault, so it does not count as an attempt: a job handed back at two deploys in a row is not
        failed as lost (``job_interrupted``) for it. A job whose person asked to cancel it ends ``cancelled`` instead:
        the next worker would otherwise start it from the beginning (Q14 review)."""
        with self.store.transaction() as tx:
            job = tx.get(job_id, lock=True)
            if job is None or job.status is not JobStatus.RUNNING:
                return job  # ended or cancelled meanwhile: nothing to hand back
            if job.cancel_requested:
                job = tx.update(
                    job_id,
                    status=JobStatus.CANCELLED,
                    dedupe_key=None,
                    notice_code=NOTICE_CANCELLED,
                    finished_at=self.clock(),
                )
                tx.add_event(job_id, "cancelled")
            else:
                job = tx.update(job_id, status=JobStatus.QUEUED, attempts=max(0, job.attempts - 1), started_at=None)
                tx.add_event(job_id, "handed_back", message="worker stopping")
        self._changed(job)
        return job

    def peek(self, job_id: str) -> Job | None:
        """The job as stored, without a viewer (the worker's own reads; never for people)."""
        with self.store.transaction() as tx:
            return tx.get(job_id)

    def progress(self, job_id: str, fraction: float | None, message: str | None = None) -> Job:
        """Progress lines carry counts and stages, never prompt or response text. Only a running job takes them."""
        if fraction is not None:
            fraction = min(1.0, max(0.0, float(fraction)))
        return self._transition(
            job_id,
            (JobStatus.RUNNING,),
            "progress",
            {"progress": fraction, "message": message},
            progress=fraction,
            message=message,
        )

    def succeed(self, job_id: str, *, result: dict[str, Any] | None = None, result_ref: str | None = None) -> Job:
        """Only a running job succeeds: a cancelled one stays cancelled, a finished one keeps its first result."""
        return self._transition(
            job_id,
            (JobStatus.RUNNING,),
            "succeeded",
            {
                "status": JobStatus.SUCCEEDED,
                "progress": 1.0,
                "result": result,
                "result_ref": result_ref,
                "finished_at": self.clock(),
            },
            progress=1.0,
            release_key=True,
        )

    def fail(self, job_id: str, notice_code: str = NOTICE_FAILED, *, cancelled: bool = False) -> Job:
        """End a queued or running job badly with a catalogued notice code (never the exception text)."""
        if cancelled:
            return self._finish(job_id, JobStatus.CANCELLED, NOTICE_CANCELLED, event="cancelled")
        return self._finish(job_id, JobStatus.FAILED, notice_code, event="failed")

    def _finish(self, job_id: str, status: JobStatus, notice_code: str, *, event: str) -> Job:
        return self._transition(
            job_id,
            OPEN,
            event,
            {"status": status, "notice_code": notice_code, "dedupe_key": None, "finished_at": self.clock()},
        )

    def _transition(
        self,
        job_id: str,
        allowed: tuple[JobStatus, ...],
        event: str,
        changes: dict[str, Any],
        *,
        progress: float | None = None,
        message: str | None = None,
        release_key: bool = False,
    ) -> Job:
        """Apply ``changes`` only while the job is in one of the ``allowed`` states (the row is locked meanwhile);
        otherwise leave it as it is (a stale worker never overwrites a cancellation or a first result)."""
        with self.store.transaction() as tx:
            job = tx.get(job_id, lock=True)
            if job is None:
                raise JobNotFound(f"job {job_id} not found")
            if job.status not in allowed:
                self.logger.warning(
                    "job transition ignored",
                    extra={"job_id": job_id, "job_kind": job.kind, "status": job.status.value, "event": event},
                )
                return job
            if release_key and job.kind in self.kinds and self.kinds.get(job.kind).dedupe_while_open:
                changes = {**changes, "dedupe_key": None}
            job = tx.update(job_id, **changes)
            tx.add_event(job_id, event, progress=progress, message=message)
        self._changed(job)
        return job
