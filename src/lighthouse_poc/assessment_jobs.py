"""The background job of a model assessment (MM10, ``model.assess``).

The job runs the screening on the model (and on the allowed model it is compared with), starts the evaluations of the chosen
golden sets for both through the ordinary ``eval.run`` kind, waits for them, and writes one result per parameter and model.
While it runs it holds the assessment's grant (MG-D8), the only way to call a model the register has not allowed; the grant
ends when the assessment row leaves *running*, whatever the reason. Cancelling the job cancels the evaluations it started.

A job picked again after a lost worker starts from the beginning: results are written once at the end, facts a person entered
in the meantime are kept. Nothing written or logged here holds an answer or a prompt.
"""

from __future__ import annotations

import time
from typing import Any, Callable

from pydantic import BaseModel, Field

from .exceptions import ConfigurationError, LighthouseError
from .jobs.context import JobContext, JobResult, WorkerStopping
from .jobs.errors import JobError
from .jobs.kinds import REGISTRY, JobKind
from .logging_config import get_logger
from .platform.model_assessment.grant import Grant, hash_of, holding
from .platform.model_assessment.measures import REGISTRY as MEASURES
from .platform.model_assessment.measures import MeasureInput
from .platform.model_assessment.parameters import Parameter
from .platform.model_assessment.scorecard import MISSING, Outcome, state_of
from .platform.model_assessment.screening import Screening, load_screening, run_chat, run_embeddings
from .platform.model_assessment.store import AssessmentStore, store_for

MODEL_ASSESS = "model.assess"
POLL_S = 2.0
LOG = get_logger("lighthouse_poc.model_assessment")


class AssessmentFailed(JobError):
    notice_code = "model_assessment_failed"


class GoldenSet(BaseModel):
    prompt_name: str = Field(min_length=1)
    version: str = Field(pattern=r"^\d+$")
    dataset: str | None = None


class ModelAssess(BaseModel):
    assessment_id: str = Field(min_length=1)
    register_id: str = Field(min_length=1)
    model_key: str = Field(min_length=1)
    compare_key: str | None = None
    judge_key: str | None = None
    datasets: list[GoldenSet] = Field(default_factory=list, max_length=6)
    grant: str = Field(repr=False)  # the grant, for this job only; its hash is on the assessment row


# ------------------------------------------------------------------ what a run would cost
def plan(
    profile: Any,
    models: list[str],
    datasets: list[GoldenSet],
    screening: Screening | None = None,
    golden_cases: int = 0,
) -> dict:
    """The number of calls and an estimated cost, shown before anything starts (MG-D8's dialog). The screening is counted
    from its cases; the golden sets from the number of cases they hold: one call of the model for each case, and the judge's
    calls on top (not counted: they depend on the use case's judges)."""
    from .agents.claims_copilot.agent import price_function

    screening = screening or load_screening()
    entries = {e.key: e for e in _catalog(profile)}
    price = price_function(profile)
    chat_models = [
        k for k in models if not _embeds(entries.get(k)) and getattr(entries.get(k), "task", "chat") == "chat"
    ]
    screening_calls = sum(
        1 if _embeds(entries.get(k)) else screening.chat_calls
        for k in models
        if _embeds(entries.get(k)) or k in chat_models
    )
    golden_calls = golden_cases * len(chat_models) if datasets else 0
    cost: float | None = 0.0
    for key in models:
        embeds = _embeds(entries.get(key))
        calls = 0 if embeds else screening.chat_calls + (golden_cases if datasets and key in chat_models else 0)
        cost_of = price(key, calls * TOKENS_IN, calls * TOKENS_OUT)
        cost = None if cost is None or cost_of is None else cost + cost_of
    return {
        "screening_calls": screening_calls,
        "evaluations": len(datasets) * len(chat_models),
        "golden_set_cases": golden_cases if datasets else 0,
        "golden_calls": golden_calls,
        "estimated_cost": None if cost is None else round(cost, 4),
        "cost_note": "From the rate card and an average call; the judge's calls on the golden sets are not counted.",
    }


TOKENS_IN, TOKENS_OUT = 700, 250  # a screening call, on average


def _embeds(entry: Any) -> bool:
    return entry is not None and entry.task == "embeddings"


def _catalog(profile: Any) -> list:
    from .platform.model_admin import catalog_entries

    return catalog_entries(profile)


def judge_problem(profile: Any, models: list[str], judge_key: str | None) -> str:
    """Why quality cannot be measured with this judge, in words; empty when it can (MG-D8: another family than both)."""
    if not judge_key:
        return "No judge was chosen, so quality was not measured."
    entries = {e.key: e for e in _catalog(profile)}
    judge = entries.get(judge_key)
    if judge is None:
        return f"The judge {judge_key} is not in the catalog, so quality was not measured."
    families = {_family(entries.get(k)) for k in models}
    if _family(judge) in families or not _family(judge):
        return "The judge is of the same family as a model assessed, or has none, so quality was not measured."
    return ""


def _family(entry: Any) -> str:
    return " ".join(str(getattr(entry, "family", "") or "").split()).casefold()


# ------------------------------------------------------------------ the job
def run_assessment(ctx: JobContext, request: ModelAssess) -> JobResult:
    store = store_for(ctx.profile, ctx.logger)
    grant = Grant.decode(request.grant)
    state = store.state(request.assessment_id)
    if grant is None or state is None or state.grant_hash != hash_of(grant):
        raise AssessmentFailed("the assessment does not match its job")
    store.move(request.assessment_id, "running")
    log = {"job_id": ctx.job.job_id, "register_id": request.register_id}
    started = time.monotonic()
    try:
        with holding(grant, store.state, ctx.job.principal_id):
            verdicts = _assess(ctx, request, store)
    except WorkerStopping:  # the job goes to the next worker; the assessment stays as it is
        raise
    except BaseException as exc:  # the grant ends with the assessment, whatever the reason
        ended = "cancelled" if isinstance(exc, JobError) and ctx.cancelled else "failed"
        store.move(request.assessment_id, ended)
        LOG.warning(
            "model_assessment_ended",
            extra={**log, "reason": ended, "error_type": type(exc).__name__, "kpi_name": "model_assessments_ended"},
        )
        raise
    store.move(request.assessment_id, "completed")
    LOG.info(
        "model_assessment_finished",
        extra={
            **log,
            "latency_ms": round((time.monotonic() - started) * 1000),
            "kpi_name": "model_assessments_completed",
            "kpi_value": 1,
        },
    )
    return JobResult(result={"assessment_id": request.assessment_id, "verdicts": verdicts}, ref=request.assessment_id)


def _assess(ctx: JobContext, request: ModelAssess, store: AssessmentStore) -> dict[str, str]:
    parameters = _current_parameters(ctx.profile)
    models = [k for k in (request.model_key, request.compare_key) if k]
    entries = {e.key: e for e in _catalog(ctx.profile)}
    problem = judge_problem(ctx.profile, models, request.judge_key)
    screening = load_screening()
    started_evals: dict[str, list[str]] = {}
    observed: dict[str, MeasureInput] = {}
    try:
        _start_evaluations(ctx, request, models, entries, problem, started_evals)
        for number, key in enumerate(models):
            observed[key] = _screen(ctx, key, entries.get(key), screening, number, len(models))
        _wait(ctx, started_evals)
    except BaseException:  # whatever ended it: the evaluations it started cost calls for nothing now
        for job_id in [j for ids in started_evals.values() for j in ids]:
            found = ctx.job_state(job_id)
            if found is None or found.status.open:  # one already cancelled (by _wait) or ended is left alone
                ctx.cancel_job(job_id)
        raise
    for key, data in observed.items():
        data.evaluations = _summaries(ctx, started_evals.get(key, []), len(request.datasets))
        data.quality_missing = problem
    existing = {
        (r["model_key"], r["parameter_key"]) for r in store.results(request.assessment_id) if r.get("entered_by")
    }
    rows: list[dict] = []
    for key, data in observed.items():
        for parameter in parameters:
            if (key, parameter.key) in existing:
                continue
            row = _row(parameter, data) if not parameter.is_fact else _snapshot(parameter)
            if row is not None:
                rows.append({"model_key": key, **row})
    store.put_results(request.assessment_id, rows)
    return {key: _verdict(rows, key) for key in models}


def _verdict(rows: list[dict], key: str) -> str:
    from .platform.model_assessment.scorecard import verdict

    return verdict([(r["requirement"], r["state"]) for r in rows if r["model_key"] == key])


def _current_parameters(profile: Any) -> list[Parameter]:
    live = getattr(profile, "parameters", None)
    found = live.refresh(strict=True) if live is not None else None
    if not found:
        raise AssessmentFailed("the model parameters could not be read")
    return sorted(found.values(), key=lambda p: p.key)


def _snapshot(parameter: Parameter) -> dict:
    """A fact nobody has entered yet: missing, with the version and limit in force (a person fills it in on the page)."""
    return _result(parameter, Outcome(None, None, "Not entered yet."))


def _row(parameter: Parameter, data: MeasureInput) -> dict | None:
    measure = MEASURES.get(parameter.measure or "")
    if measure is None or not measure.applies(data.model_type):
        return None  # not for this kind of model: no row, nothing to meet
    try:
        outcome = measure.compute(data)
    except Exception as exc:  # a measure that fails is missing, never met
        LOG.warning("measure_failed", extra={"reason": parameter.key, "error_type": type(exc).__name__})
        outcome = Outcome(None, None, "The measure could not be computed.")
    return _result(parameter, outcome)


def _result(parameter: Parameter, outcome: Outcome) -> dict:
    return {
        "parameter_key": parameter.key,
        "parameter_version": parameter.version,
        "direction": parameter.direction,
        "limit_value": None if parameter.limit is None else str(parameter.limit),
        "requirement": parameter.requirement,
        "value": None if outcome.value is None else str(outcome.value),
        "state": state_of(parameter, outcome.value) if outcome.value is not None else MISSING,
        "cases": outcome.cases,
        "run_id": outcome.run_id,
        "reason": outcome.reason or None,
    }


# ------------------------------------------------------------------ the screening
def _screen(ctx: JobContext, key: str, entry: Any, screening: Screening, number: int, total: int) -> MeasureInput:
    from .agents.claims_copilot.agent import price_function
    from .gateway import build_embedding_model
    from .platform.usage_recorder import tracked_run
    from .playground_jobs import chat_model

    kind = "embeddings" if _embeds(entry) else "chat" if entry is not None and entry.task == "chat" else "other"
    data = MeasureInput(model_type=kind)
    if kind == "other":
        return data  # speech and the rest: only facts

    def stop() -> None:
        ctx.raise_if_cancelled()
        if ctx.stopping:
            raise WorkerStopping(f"job {ctx.job.job_id} handed on: the worker is stopping")

    def step(done: int, of: int) -> None:
        ctx.progress((number + done / of * 0.9) / total * 0.5, f"screening {key}: call {done + 1} of {of}")

    price = price_function(ctx.profile)
    with tracked_run(ctx.profile, ctx.logger, "eval", per_thread=True):
        try:
            if kind == "embeddings":
                client = build_embedding_model(ctx.profile, key, ctx.logger)
                data.retrieval = run_embeddings(screening, lambda texts: client.embed(texts).vectors, stop)
            else:
                client = chat_model(ctx.profile, key, ctx.logger)
                data.observations = run_chat(screening, client.complete_messages, stop, step)
                data.price = lambda i, o: price(key, i, o)
        except JobError:  # the job's own stop (a cancel, a stopping worker) is not a model that cannot be called
            raise
        except (
            ConfigurationError,
            LighthouseError,
        ) as exc:  # the model cannot be called at all: every measure is missing
            LOG.warning("assessment_model_not_called", extra={"model_key": key, "error_type": type(exc).__name__})
    return data


# ------------------------------------------------------------------ the evaluations
def _start_evaluations(
    ctx: JobContext, request: ModelAssess, models: list[str], entries: dict, problem: str, started: dict[str, list[str]]
) -> None:
    """One ``eval.run`` per golden set and chat model, each carrying the grant; judges only with a judge of another family.
    The IDs go into ``started`` as they are made, so a failure half way leaves the caller what to cancel."""
    for key in models:
        if _embeds(entries.get(key)) or (entries.get(key) is not None and entries[key].task != "chat"):
            continue
        for chosen in request.datasets:
            payload = {
                "prompt_name": chosen.prompt_name,
                "version": chosen.version,
                "model": key,
                "dataset": chosen.dataset,
                "judges": not problem,
                "judge_model": request.judge_key if not problem else None,
                "assessment_grant": request.grant,
            }
            job_id = ctx.follow_up("eval.run", {k: v for k, v in payload.items() if v is not None})
            if job_id:
                started.setdefault(key, []).append(job_id)


def _wait(ctx: JobContext, started: dict[str, list[str]], poll: Callable[[float], None] = time.sleep) -> None:
    """Wait for every evaluation; a cancel or a stopping worker cancels what is still going."""
    pending = {j for ids in started.values() for j in ids}
    while pending:
        if ctx.cancelled or ctx.stopping:
            for job_id in pending:
                ctx.cancel_job(job_id)
            ctx.raise_if_cancelled()
            raise WorkerStopping(f"job {ctx.job.job_id} handed on: the worker is stopping")
        for job_id in list(pending):
            job = ctx.job_state(job_id)
            if job is not None and not job.status.open:
                pending.discard(job_id)
        if pending:
            ctx.progress(None, f"waiting for {len(pending)} evaluation(s)")
            poll(POLL_S)


def _summaries(ctx: JobContext, job_ids: list[str], expected: int) -> list[dict | None]:
    """One entry per chosen golden set: its summary, or None for one that failed, was cancelled or was never started."""
    out: list[dict | None] = []
    for job_id in job_ids:
        job = ctx.job_state(job_id)
        ok = job is not None and job.status.value == "succeeded" and job.result
        out.append(
            {k: job.result.get(k) for k in ("run_id", "combined_score", "hard_gate_pass_rate", "cases")} if ok else None
        )
    return out + [None] * max(0, expected - len(out))


def assessed_view(result: dict) -> dict:
    """What job lists show: the verdict per model, no more."""
    return {"assessment_id": result.get("assessment_id"), "verdicts": result.get("verdicts")}


ASSESS_KIND = REGISTRY.register(
    JobKind(
        MODEL_ASSESS,
        ModelAssess,
        label="Model assessment",
        permission="model.assess",
        handler=run_assessment,
        result_kind="small",
        result_view=assessed_view,
        resource_type="model_register",
        resource_id=lambda r: r.register_id,
        dedupe=lambda r: r.assessment_id,
        dedupe_while_open=True,
        per_person=1,
        per_org=2,
        timeout_seconds=6 * 3600,
    )
)
