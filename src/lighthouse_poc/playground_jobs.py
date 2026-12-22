"""The Playground's runs as background jobs (spec-async-jobs Q7): kind ``playground.run``.

The API checks and prepares a run at once (the model is offered, the prompt is seen, the template resolved, the
variables filled), so a wrong request is refused before anything waits; the job only makes the model calls, one
after the other, and keeps what they answered as its result for ``KEEP_DAYS`` days. The person reopens it from the
Playground's history; nobody else reads it (the API's history routes give another person's run as not found).

Many runs at once (Q7): each job tags its calls with its own usage tracker, kept to its thread
(``tracked_run(..., per_thread=True)``), so runs in parallel never take each other's attribution and need no lock.
How many run at once is configuration, never code: ``worker.max_concurrent`` per worker, more workers to scale out,
and fair use per person and per organization from the profile (``jobs.kinds.playground.run``), else ``PER_PERSON``
and ``PER_ORG`` here.

The text people wrote and the models answered is in the result only: job lists, details and the live feed show
``summary_view`` (models, statuses, counts), never text; logs carry IDs, models, latency and counts.
The use case's hard gates are applied when the result is opened (the API's ``playground_history_item``).

Not retried: a second attempt would pay for every model call again. Every request is a new run (people run the same
text again on purpose), so there is no dedupe.
"""

from __future__ import annotations

import time
from typing import Any, Callable, Literal

from pydantic import BaseModel, Field

from .exceptions import LighthouseError
from .jobs.context import JobContext, WorkerStopping
from .jobs.kinds import REGISTRY, JobKind

PLAYGROUND_RUN = "playground.run"
KEEP_DAYS = 30
PER_PERSON = 3  # running at once per person, unless the profile says otherwise
PER_ORG = 50  # running at once per organization: every member can try something (profile: jobs.kinds)
TIMEOUT_SECONDS = 900


class PlaygroundCall(BaseModel):
    model: str = Field(min_length=1, max_length=100)
    messages: list[dict[str, Any]] = Field(min_length=1)


class PlaygroundRun(BaseModel):
    """One prepared run: the calls to make and what the result shows about where they came from."""

    mode: Literal["text", "prompt"]
    calls: list[PlaygroundCall] = Field(min_length=1, max_length=4)
    input: str | None = None  # what the person typed or the case's message, shown again on reopening
    prompt_name: str | None = None
    prompt_version: str | None = None  # the resolved label (e.g. "v3")
    published: bool = False
    case_id: str | None = None
    use_case: str | None = None


def chat_model(profile: Any, key: str, logger: Any):
    """The governed model client (a test seam: tests put a fake here)."""
    from .gateway import build_chat_model

    return build_chat_model(profile, key, logger)


def price_of(profile: Any) -> Callable[[str, int, int], float | None]:
    from .agents.claims_copilot.agent import price_function

    return price_function(profile)


def _call(ctx: JobContext, request: PlaygroundRun, call: PlaygroundCall, price) -> dict[str, Any]:
    from .agent import extract_json_object

    started = time.perf_counter()
    try:
        completion = chat_model(ctx.profile, call.model, ctx.logger).complete_messages(call.messages)
    except LighthouseError as exc:  # one model's failure is that model's answer; the others still run
        return {
            "model": call.model,
            "status": "error",
            "error": getattr(exc, "category", type(exc).__name__),
            "latency_ms": round((time.perf_counter() - started) * 1000),
        }
    answer: dict[str, Any] = {
        "model": call.model,
        "status": "ok",
        "text": completion.text,
        "latency_ms": round((time.perf_counter() - started) * 1000),
        "input_tokens": completion.prompt_tokens,
        "output_tokens": completion.completion_tokens,
        "served_model": completion.served_model,
        "cost_usd": price(call.model, completion.prompt_tokens or 0, completion.completion_tokens or 0),
    }
    if request.mode == "prompt":
        try:
            answer["output"] = extract_json_object(completion.text)
        except ValueError:
            answer["output"] = None  # not a JSON object: the gates say so when the result is opened
    return answer


def run_playground(ctx: JobContext, request: PlaygroundRun) -> dict[str, Any]:
    from .platform.usage_recorder import tracked_run
    from .usage import case_scope

    log = {"job_id": ctx.job.job_id, "mode": request.mode, "models": [c.model for c in request.calls]}
    price = price_of(ctx.profile)
    answers: list[dict[str, Any]] = []
    total = len(request.calls)
    with (
        tracked_run(ctx.profile, ctx.logger, "playground", per_thread=True, use_case_id=request.use_case),
        case_scope(case_id=request.case_id, prompt_name=request.prompt_name, prompt_version=request.prompt_version),
    ):
        for done, call in enumerate(request.calls):
            ctx.raise_if_cancelled()
            if ctx.stopping:  # nothing kept yet for this run: the next worker runs it from the start
                raise WorkerStopping(f"job {ctx.job.job_id} handed on: the worker is stopping")
            ctx.progress(done / total, f"model {done + 1} of {total}")
            answers.append(_call(ctx, request, call, price))
    ctx.logger.info(
        "playground_run",
        extra={
            **log,
            "prompt_name": request.prompt_name,
            "prompt_version": request.prompt_version,
            "case_id": request.case_id,
            "latency_ms": [a["latency_ms"] for a in answers],
            "errors": sum(a["status"] != "ok" for a in answers),
        },
    )
    return {
        "mode": request.mode,
        "input": request.input,
        "prompt_name": request.prompt_name,
        "prompt_version": request.prompt_version,
        "published": request.published,
        "case_id": request.case_id,
        "messages": [
            {"role": m.get("role"), "chars": len(str(m.get("content", "")))} for m in request.calls[0].messages
        ],
        "results": answers,
    }


def summary_view(result: dict) -> dict:
    """What job lists, details and the live feed show of a run: where it came from and how each model did, no text."""
    answers = result.get("results") or []
    return {
        "mode": result.get("mode"),
        "prompt_name": result.get("prompt_name"),
        "prompt_version": result.get("prompt_version"),
        "case_id": result.get("case_id"),
        "models": [{"model": a.get("model"), "status": a.get("status")} for a in answers],
    }


RUN_KIND = REGISTRY.register(
    JobKind(
        PLAYGROUND_RUN,
        PlaygroundRun,
        label="Playground run",
        permission="playground.run",
        handler=run_playground,
        result_kind="small",
        result_permission="playground.run",
        result_view=summary_view,  # the text only through the Playground's own history (the person who ran it)
        keep_result_days=KEEP_DAYS,
        resource_type="prompt",
        resource_id=lambda r: r.prompt_name,
        per_person=PER_PERSON,
        per_org=PER_ORG,
        timeout_seconds=TIMEOUT_SECONDS,
        retries=0,
    )
)
