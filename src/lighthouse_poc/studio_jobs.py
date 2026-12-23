"""The use case Studio and scorer checks as background jobs (spec-async-jobs Q8).

- ``studio.scorer_draft``: a scorer drafted from the developer's words (US7);
- ``studio.records_draft``: golden records for one scenario, from a sample (US8);
- ``scorer.trial``: a scorer file on the expected answers of the use case's own records (X-26), nothing stored;
- ``scorer.check``: a scorer version on its examples, its outcome written on the version (US4).

The API checks and prepares each request at once (the use case, the studio prompt published and not stopped, the
sample's identifiers, the scorer file's format), so a wrong request is refused before anything waits; the job does
the model and judge calls. The prepared request travels in the payload, the studio prompt included (a resolved
template is plain data), so the worker needs no registry. Drafts and trial or check results hold text written by a
model or taken from records: they are kept ``KEEP_DAYS`` days, read in full only by the person who asked
(``/api/jobs/{id}/result``); job lists, details and the live feed show ``counts_view``. Never retried: every attempt
calls models again. Each drafting job tags its calls with its own usage tracker (``per_thread``, as Q7), so drafts
run at once with Playground runs and chat turns without a lock; judge calls carry their tags themselves
(``ScorerChecker``).
"""

from __future__ import annotations

import itertools
from dataclasses import asdict
from typing import Any

from pydantic import BaseModel, Field

from .jobs.context import JobContext, WorkerStopping
from .jobs.kinds import REGISTRY, JobKind

SCORER_DRAFT = "studio.scorer_draft"
RECORDS_DRAFT = "studio.records_draft"
SCORER_TRIAL = "scorer.trial"
SCORER_CHECK = "scorer.check"
KEEP_DAYS = 7
STUDIO_USE_CASE = "use_case_studio"  # where studio calls are recorded (the API's STUDIO_USE_CASE)


class PromptRef(BaseModel):
    """A resolved studio prompt as data: the job renders exactly what the API resolved."""

    name: str
    label: str
    template: str | list[dict[str, Any]]
    source: str = "registry"
    reference: str = "@champion"

    @classmethod
    def of(cls, prompt: Any) -> "PromptRef":
        return cls(
            name=prompt.name,
            label=prompt.label,
            template=prompt.template,
            source=prompt.source,
            reference=prompt.reference,
        )

    def resolved(self):
        from .prompts import ResolvedPrompt

        return ResolvedPrompt(self.name, self.label, self.template, self.source, self.reference)


class ScorerDraftRequest(BaseModel):
    use_case: str
    org_id: str
    prompt: PromptRef
    model: str
    request: str
    kind: str = "either"
    described: str = ""  # the use case in words (``use_case_context``)
    output_fields: list[str] = Field(default_factory=list)
    existing: list[str] = Field(default_factory=list)
    current: str = ""  # the scorer file to change, as the prompt reads it
    changing: bool = False  # a current scorer was sent: on failure it stays as it is
    decision_field: str | None = None


class RecordsDraftRequest(BaseModel):
    use_case: str
    org_id: str
    prompt: PromptRef
    model: str
    sample: list[dict[str, Any]]
    drafted: list[dict[str, Any]] = Field(default_factory=list)
    scenario: str
    count: int
    wish: str = ""
    variables: list[str]
    output_fields: list[str]
    fixed: dict[str, Any] = Field(default_factory=dict)
    described: str = ""
    decision_field: str | None = None


class TrialRequest(BaseModel):
    use_case: str
    org_id: str
    content: str  # the scorer file, validated by the API
    records: list[dict[str, Any]] = Field(default_factory=list)


class CheckRequest(BaseModel):
    use_case: str
    org_id: str
    name: str
    version: int


def chat_model(profile: Any, key: str, logger: Any):
    """The governed model client (a test seam: tests put a fake here)."""
    from .gateway import build_chat_model

    return build_chat_model(profile, key, logger)


class Stoppable:
    """A model that looks for a cancel or a stopping worker before each call: a draft makes up to three calls (its
    repairs), and a cancelled one makes no more. A call already sent is waited for. ``gateway.capped`` still limits the
    answer: it reads and replaces ``_route`` here as on the model itself."""

    def __init__(self, inner: Any, ctx: JobContext):
        self._inner, self._ctx = inner, ctx

    @property
    def _route(self) -> Any:
        return getattr(self._inner, "_route", None)

    @_route.setter
    def _route(self, route: Any) -> None:  # capped() on a copy of this: cap a copy of the model, never the original
        import copy

        self._inner = copy.copy(self._inner)
        self._inner._route = route

    def _go(self) -> None:
        _not_stopping(self._ctx)

    def complete(self, system_prompt: str, user_message: str):
        self._go()
        return self._inner.complete(system_prompt, user_message)

    def complete_messages(self, messages: list[dict]):
        self._go()
        return self._inner.complete_messages(messages)


def _studio_scope(ctx: JobContext, prompt: PromptRef):
    from contextlib import ExitStack

    from .platform.usage_recorder import tracked_run
    from .usage import case_scope

    stack = ExitStack()
    stack.enter_context(tracked_run(ctx.profile, ctx.logger, "studio", per_thread=True, use_case_id=STUDIO_USE_CASE))
    stack.enter_context(case_scope(prompt_name=prompt.name, prompt_version=prompt.label))
    return stack


def _not_stopping(ctx: JobContext) -> None:
    ctx.raise_if_cancelled()
    if ctx.stopping:  # nothing kept yet: the next worker starts it again
        raise WorkerStopping(f"job {ctx.job.job_id} handed on: the worker is stopping")


# ------------------------------------------------------------------ studio.scorer_draft
def draft_scorer(ctx: JobContext, request: ScorerDraftRequest) -> dict[str, Any]:
    from .agents.use_case_studio.scorer_drafter import CANNOT, DRAFT, KINDS, DraftRequest, ScorerDrafter
    from .agents.use_case_studio.starters import starter
    from .scorer_format import parse

    _not_stopping(ctx)
    ctx.progress(0.1, "drafting the prompt scorer")
    wanted = DraftRequest(
        request.request,
        request.kind,
        request.described,
        tuple(request.output_fields),
        tuple(request.existing),
        request.current,
    )
    with _studio_scope(ctx, request.prompt):
        found = ScorerDrafter(Stoppable(chat_model(ctx.profile, request.model, ctx.logger), ctx), ctx.logger).draft(
            request.prompt.resolved(), wanted
        )
    ctx.raise_if_cancelled()  # cancelled while the model answered: the draft is not kept
    answer = {
        "status": found.status,
        "explanation": found.explanation,
        "errors": list(found.errors),
        "attempts": found.attempts,
        "content": found.content,
        "name": None,
        "kind": None,
    }
    if found.status == DRAFT:
        scorer = parse(found.content)
        return {**answer, "name": scorer.name, "kind": scorer.kind}
    if found.status == CANNOT or request.changing:
        return answer  # nothing to offer; a current scorer stays as it is
    fallback = starter(
        request.kind if request.kind in KINDS else "rubric", list(request.output_fields), request.decision_field
    )
    kind = request.kind if request.kind in KINDS else "rubric"
    return {**answer, "kind": kind, "content": fallback.content, "explanation": fallback.explanation}


# ------------------------------------------------------------------ studio.records_draft
def draft_records(ctx: JobContext, request: RecordsDraftRequest) -> dict[str, Any]:
    from .agents.use_case_studio.dataset_drafter import DatasetDrafter, SampleReader
    from .dataset_import import review

    _not_stopping(ctx)
    ctx.progress(0.1, "drafting records")
    reader = SampleReader(request.sample, request.variables)
    wanted = reader.request(
        request.scenario,
        request.count,
        request.described,
        request.output_fields,
        request.fixed,
        request.drafted,
        request.wish,
    )
    with _studio_scope(ctx, request.prompt):
        found = DatasetDrafter(Stoppable(chat_model(ctx.profile, request.model, ctx.logger), ctx), ctx.logger).draft(
            request.prompt.resolved(), wanted, reader.others(request.drafted)
        )
    ctx.raise_if_cancelled()
    used = {str((r.get("tags") or {}).get("case_id")) for r in [*request.sample, *request.drafted]}
    free = (i for i in (f"STUDIO-{n:03d}" for n in itertools.count(1)) if i not in used)
    records = [reader.record(d, request.scenario, next(free)) for d in found.records]
    checked = review(
        records,
        request.variables,
        request.output_fields,
        [*request.sample, *request.drafted],
        request.decision_field,
    )
    for row, draft in zip(checked, found.records):
        row["warnings"] += reader.unseen(draft)
        row["reason"] = draft["reason"]
    return {
        "status": found.status,
        "scenario": request.scenario,
        "explanation": found.explanation,
        "records": checked,
        "asked": request.count,
        "errors": list(found.errors),
        "attempts": found.attempts,
    }


# ------------------------------------------------------------------ scorer.trial
def checker(profile: Any, logger: Any):
    """The scorer checker (a test seam)."""
    from .scorer_check import ScorerChecker

    return ScorerChecker(profile, logger)


def trial_scorer(ctx: JobContext, request: TrialRequest) -> dict[str, Any]:
    from .guidance import nothing_to_try, read_trial, trial_file
    from .scorer_format import parse

    _not_stopping(ctx)
    scorer = parse(request.content)
    filled, cases = trial_file(scorer, request.records)
    if filled is None:
        return asdict(nothing_to_try(scorer, request.records))
    ctx.progress(0.1, f"trying the scorer on {len(cases)} records")
    found = checker(ctx.profile, ctx.logger).run(
        filled, use_case_id=request.use_case, org_id=request.org_id, kpi="scorer_trial_accepted"
    )
    return asdict(read_trial(filled, cases, found))


# ------------------------------------------------------------------ scorer.check
def scorer_review(profile: Any, logger: Any):
    """The scorer review on the platform store, built once per profile like the platform operations' (Q10). Reads
    are not cached (the API's ``platform_sql`` is not either), so the app sees the check at once."""
    from .platform.ops_jobs import _once

    def build():
        from sqlalchemy import text

        from .experiment_assets import judge_model_for
        from .platform.queries import queries_for
        from .platform.runtime import platform_names, warehouse_engine
        from .platform.scorer_repository import ScorerRepository
        from .platform.scorer_review import JudgeMirror, ScorerReview
        from .platform.scorer_store import build_scorer_store

        engine = warehouse_engine(profile, platform_names(profile), logger)

        def query(sql: str) -> list[dict]:
            with engine.connect() as connection:
                return [dict(r._mapping) for r in connection.execute(text(sql))]

        def execute(sql: str) -> None:
            with engine.connect() as connection:
                connection.execute(text(sql.replace(":", "\\:")))

        queries = queries_for(profile)
        return ScorerReview(
            ScorerRepository(build_scorer_store(profile.platform), query, execute, lambda: queries, logger),
            checker(profile, logger),
            JudgeMirror(lambda: judge_model_for(profile), logger),
        )

    return _once(profile, "scorer_review", build)


def check_scorer(ctx: JobContext, request: CheckRequest) -> dict[str, Any]:
    import json

    from .platform.scorer_repository import version_dict

    _not_stopping(ctx)
    ctx.progress(0.1, f"checking {request.name} v{request.version} on its examples")
    review = scorer_review(ctx.profile, ctx.logger)
    results = review.check(request.org_id, request.use_case, request.name, request.version)
    found = {
        "results": [{**asdict(r), "correct": r.correct} for r in results],
        "version": version_dict(review.version(request.org_id, request.use_case, request.name, request.version)),
    }
    return json.loads(json.dumps(found, default=str))  # times as text: a job's result is JSON


# ------------------------------------------------------------------ what lists show
def counts_view(result: dict) -> dict:
    """What job lists, details and the live feed show: how it went, never a draft's text, a record or a rationale."""
    shown: dict[str, Any] = {k: result[k] for k in ("status", "attempts", "asked", "verdict") if k in result}
    for key in ("records", "results", "errors"):
        if isinstance(result.get(key), list):
            shown[key] = len(result[key])
    if isinstance(result.get("results"), list):
        shown["correct"] = sum(bool(r.get("correct")) for r in result["results"] if isinstance(r, dict))
    return shown


def _kind(name: str, payload, label: str, permission: str, handler, **extra) -> JobKind:
    return REGISTRY.register(
        JobKind(
            name,
            payload,
            label=label,
            permission=permission,
            handler=handler,
            result_kind="small",
            result_permission=permission,
            result_view=counts_view,
            keep_result_days=KEEP_DAYS,
            resource_type="usecase",
            resource_id=lambda r: r.use_case,
            timeout_seconds=900,
            retries=0,
            **extra,
        )
    )


SCORER_DRAFT_KIND = _kind(SCORER_DRAFT, ScorerDraftRequest, "Prompt scorer draft", "studio.use", draft_scorer)
RECORDS_DRAFT_KIND = _kind(RECORDS_DRAFT, RecordsDraftRequest, "Golden records draft", "studio.use", draft_records)
TRIAL_KIND = _kind(SCORER_TRIAL, TrialRequest, "Prompt scorer trial", "eval.run", trial_scorer)
CHECK_KIND = _kind(
    SCORER_CHECK,
    CheckRequest,
    "Prompt scorer check",
    "eval.run",
    check_scorer,
    dedupe=lambda r: f"{r.org_id}/{r.use_case}/{r.name}/{r.version}",
    dedupe_while_open=True,  # checking the same version again after it ended is a new check
    dedupe_per_person=True,  # a colleague's check is their own job, which they can follow
)
