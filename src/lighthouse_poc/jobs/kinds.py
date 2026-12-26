"""The job-kind registry (spec-async-jobs QD-4): every kind declares its policy in one place.

A kind names its payload model (versioned), the permission the person needs to start it (checked at enqueue and,
unless the kind completes an act already written, again before the work starts, QD-5), its limits, retries, timeout, whether it can be cancelled while it runs, what its
result is, and how a request becomes a dedupe key. Handlers are idempotent: heartbeat recovery may run one again.
Kinds are registered by the modules that own the work (Q6-Q11); the worker (Q3) reads the registry for its
entrypoints.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Callable

from pydantic import BaseModel, ValidationError

from .errors import JobKindConflict, JobPayloadInvalid, UnknownJobKind

_KIND = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$")
RESULT_KINDS = {"none", "small", "reference"}  # nothing | a small JSON result | a reference (run ID, file)


@dataclass(frozen=True)
class JobKind:
    name: str  # "<area>.<action>", e.g. "evaluation.run"; the queue entrypoint
    payload: type[BaseModel]
    permission: str  # from config/access/roles.yaml, e.g. "eval.run"
    # What people read in Activity, the tray and notices (Q5): a short noun phrase, sentence case, use-case neutral,
    # e.g. "Setup check". Empty: the UI falls back to the kind's name.
    label: str = ""
    payload_version: int = 1
    concurrency_limit: int = 0  # running at once across all workers (0: no limit; PgQueuer's)
    per_person: int | None = None  # running at once per person (None: the profile's default)
    per_org: int | None = None  # running at once per organization (None: the profile's default)
    retries: int = 0
    timeout_seconds: int = 900
    cancellable: bool = True  # may be cancelled while it runs (a queued job always may)
    result_kind: str = "none"
    dedupe: Callable[[BaseModel], str | None] | None = None  # request -> key; None: every request is a new job
    # By default a succeeded job answers the same request again (an import done once). True: the key holds only while
    # the job waits or runs, so asking again after it ended starts a new one (an evaluation, a check: Q6).
    dedupe_while_open: bool = False
    # By default a key is shared by the organization (one import for everyone). True: per person, because a developer
    # sees only their own jobs and could not follow a colleague's (an evaluation: Q6 review).
    dedupe_per_person: bool = False
    resource_type: str | None = None  # what the job works on, for the Activity page and links
    resource_id: Callable[[BaseModel], str | None] | None = None
    handler: Callable[..., Any] | None = None  # (JobContext, payload) -> dict | JobResult | None; sync or async
    # QD-5's second check, in the worker as the person who asked. A kind sets it to False only when the job completes
    # an act the person was already allowed to do and that is already written (an approval's evidence, ADR-016): the
    # worker then runs it as the system, so a suspension or role change in between cannot lose the record.
    recheck: bool = True
    # A job of the system, not of a person (PF12 review): asked with ``JobService.enqueue_system``, it has no requester,
    # so it is nobody's in Activity and raises no finish notice, and a person who opens a list may cause it without
    # owning it. Only such a kind may be asked that way; a person's request for it is still checked by permission.
    system: bool = False
    # Who may read the result besides the person who asked. None: everyone who may see the job (``job.view.all`` in
    # its organization). A kind whose result says more than its status (the doctor's findings, what the app runs as)
    # names the permission to start it, so an auditor sees that it ran and how it ended, not what it found.
    result_permission: str | None = None
    # Days a finished job's result is kept (None: as long as the job). A result that holds text people wrote or a model
    # answered (an evaluation's traces, Q6) is cleared after this by the worker's ``jobs.clear_results`` schedule.
    keep_result_days: int | None = None
    # What leaves the job service in place of the result (list, detail, cancel, live feed). A kind whose result holds
    # text served elsewhere with its own access check (a run's traces, through the prompt's scope) shows a summary.
    result_view: Callable[[dict[str, Any]], dict[str, Any]] | None = None

    def __post_init__(self):
        if not _KIND.match(self.name):
            raise ValueError(f"job kind {self.name!r} must be '<area>.<action>' in lower case")
        if self.result_kind not in RESULT_KINDS:
            raise ValueError(f"job kind {self.name}: result_kind must be one of {sorted(RESULT_KINDS)}")
        if self.payload_version < 1 or self.retries < 0 or self.timeout_seconds <= 0 or self.concurrency_limit < 0:
            raise ValueError(f"job kind {self.name}: version, retries, timeout and limits must be positive")
        if self.keep_result_days is not None and self.keep_result_days < 1:
            raise ValueError(f"job kind {self.name}: keep_result_days is at least 1")
        for limit in (self.per_person, self.per_org):
            if limit is not None and limit < 1:
                raise ValueError(f"job kind {self.name}: per_person and per_org are at least 1")

    def validate(self, payload: BaseModel | dict) -> BaseModel:
        if isinstance(payload, self.payload):
            return payload
        try:
            return self.payload.model_validate(payload)
        except ValidationError as exc:
            fields = sorted({".".join(str(p) for p in err["loc"]) for err in exc.errors()})
            raise JobPayloadInvalid(f"job kind {self.name}: invalid request ({', '.join(fields)})") from exc

    def dedupe_key(self, payload: BaseModel) -> str | None:
        return self.dedupe(payload) if self.dedupe else None

    def resource(self, payload: BaseModel) -> tuple[str | None, str | None]:
        return self.resource_type, (self.resource_id(payload) if self.resource_id else None)


class JobKindRegistry:
    def __init__(self, kinds: tuple[JobKind, ...] = ()):
        self._kinds: dict[str, JobKind] = {}
        for kind in kinds:
            self.register(kind)

    def register(self, kind: JobKind) -> JobKind:
        known = self._kinds.get(kind.name)
        if known is not None and known is not kind:
            raise JobKindConflict(f"job kind {kind.name} is registered twice")
        self._kinds[kind.name] = kind
        return kind

    def get(self, name: str) -> JobKind:
        try:
            return self._kinds[name]
        except KeyError:
            raise UnknownJobKind(f"no job kind {name!r} is registered") from None

    def __contains__(self, name: str) -> bool:
        return name in self._kinds

    def names(self) -> list[str]:
        return sorted(self._kinds)

    def all(self) -> list[JobKind]:
        return [self._kinds[n] for n in self.names()]


REGISTRY = JobKindRegistry()
"""The process-wide registry; the modules that own the work register their kinds here (Q6-Q11)."""
