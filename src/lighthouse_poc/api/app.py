"""lighthouse-api: the demo's HTTP layer (FastAPI) over src/lighthouse_poc (docs/demo-thin-ui.md).

Routes (all JSON under /api; chat streams Server-Sent Events):
  GET  /api/health                      liveness: answers from memory (PF4)
  GET  /api/health/deep                 workspace auth, session store, copilot state, live settings (signed in)
  POST /api/warmup                      load the copilot and touch every backend (before a demo)
  GET  /api/models                      approved/candidate app models from the governed catalog
  POST /api/chat                        {message, model?, session_id?} -> SSE AgentEvents
  GET  /api/sessions[?agent=] | /api/sessions/{id}   conversations (per agent) and history; DELETE to remove
  POST /api/playground                  {models[], prompt, system?} -> one result per model
  GET  /api/usage/summary?hours=&use_case=  per model, per activity, hourly timeline (UC views)
  GET  /api/usage/recent?limit=         latest calls (no prompt or response text)
  GET  /api/cache | DELETE /api/cache   semantic cache (guidance answers only) stats / clear
  GET  /api/evals/runs | /api/evals/runs/{run_id}   evaluation runs and per-case scores (UC + MLflow)
  GET  /api/evals/runs/{run_id}/traces  per case request, response and assessments (MLflow traces)
  POST /api/evals/runs/{run_id}/traces/reload  load the run's traces again (Load again)
  GET  /api/dashboard?page=&days=&start=&end=&model_key=&use_case_id=&activity=&purpose=&status=
                                        the Lakeview dashboard's pages with its filters (repeatable)
  GET  /api/prompts                     Prompt Registry: prompts with published/approved/pending versions
  GET  /api/agents/marketplace          Agent Registry Marketplace: agent details with each agent's prompt
  GET  /api/agents/marketplace/{agent}/prompt   the agent's prompt from the Prompt Registry (time-limited)
  GET  /api/agents/marketplace/options  the create / edit form's choices
  POST /api/agents/marketplace          create an agent;  PUT / DELETE /api/agents/marketplace/{agent}
  GET  /api/prompts/{name}/versions[/{version}]   versions (template, aliases, review) and eval runs
  POST /api/prompts/{name}/versions/{version}/review     evidence checks for a decision (no writes)
  POST /api/prompts/{name}/versions/{version}/decision   approve/reject on one eval run (+ publish)
  POST /api/prompts/{name}/versions/{version}/publish    move @champion to an approved version
  POST /api/prompts/{name}/versions     register edited text as the next version
  POST /api/prompts                     first version of a new prompt for a use case (eval spec)
  GET  /api/usecases | /api/usecases/{name}/dataset   specs (gates, rubric, judges) and golden sets
  POST /api/usecases/{name}/golden/adopt   the golden set becomes an owned, versioned UC dataset (v1)
  GET  /api/evals/options?prompt_name=  models, judge, spec and golden set for the Run evaluation dialog
  GET  /api/evals/check?prompt_name=&version=&dataset=   does the dataset fit the prompt version (errors, warnings)
  POST /api/evals/jobs (202: an eval.run job; follow it in /api/jobs, Q6)
                                        run `lighthouse eval` for a version in a child process
  GET  /api/datasets[/{name}] | POST /api/datasets[/preview] | POST /api/datasets/{name}/records
  POST /api/datasets/{name}/changes     add / update / delete records with a note -> a new dataset version
  GET  /api/datasets/{name}/versions | /api/datasets/{name}/diff?from=&to=   versions and compare
                                        golden sets + Unity Catalog evaluation datasets (create, extend)
  GET  /api/cli/context                 profile values the Developer CLI page fills into commands
  GET  /api/playground/prompts | /api/playground/cases   published prompts (@champion) and cases
  POST /api/playground/run              {model, prompt_name, case_id? | input?} on a published prompt
The built UI (apps/lighthouse_demo/web/dist) is served at / when present.

Run locally:  uvicorn lighthouse_poc.api.app:create_app --factory --port 8000
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
from dataclasses import replace
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi import Path as PathParam
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from starlette.concurrency import iterate_in_threadpool, run_in_threadpool

from ..access.model import DEFAULT_ORG_ID, EDIT, FULL, OUTSIDE
from ..exceptions import (
    ConfigurationError,
    DatasetStoreUnavailable,
    PromptRegistryError,
    PromptRetireRefused,
    PromptVersionNotFound,
)
from ..impact import Impact, count, named
from .dataset_routes import is_dataset_of
from .errors import CATALOG, chat_error_event, feature_disabled_error, install_error_handlers, new_reference
from .job_routes import job_started, requester_of
from .org_scope import claim, locate, prompt_access, resource_names, scope_of, short, usage_org
from .services import AppServices
from .settings import AppSettings
from ..logging_config import get_logger

# Prompt Registry lookups of the Agent Registry Marketplace run on daemon threads: one that outlives its
# time limit (MLflow retries a server that is down) neither holds the request nor delays the app's shutdown,
# and at most _LOOKUP_SLOTS run at once, so a stopped registry cannot pile them up.
_LOOKUP_SLOTS = threading.BoundedSemaphore(8)


class LookupTimeout(Exception):
    """A Prompt Registry lookup did not finish in time (or too many are still waiting)."""


def _within(timeout: float, fn, *args):
    """fn(*args) on a daemon thread; its result, its exception, or LookupTimeout after ``timeout`` seconds."""
    if not _LOOKUP_SLOTS.acquire(blocking=False):
        raise LookupTimeout("busy")
    outcome: dict = {}

    def run():
        try:
            outcome["value"] = fn(*args)
        except BaseException as exc:  # handed to the request thread below
            outcome["error"] = exc
        finally:
            _LOOKUP_SLOTS.release()

    worker = threading.Thread(target=run, name="prompt-lookup", daemon=True)
    worker.start()
    worker.join(timeout)
    if worker.is_alive():
        raise LookupTimeout("timeout")
    if "error" in outcome:
        raise outcome["error"]
    return outcome["value"]


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    model: str | None = None
    session_id: str | None = None
    agent_id: str | None = Field(default=None, max_length=100, pattern=r"^[a-z0-9_]+$")  # None = the default agent


class PromptRunRequest(BaseModel):
    model: str = Field(min_length=1, max_length=100)
    prompt_name: str = Field(min_length=1, max_length=300)
    version: str | None = Field(default=None, max_length=20)  # None = published (@champion)
    case_id: str | None = Field(default=None, max_length=100)
    input: str | None = Field(default=None, max_length=8000)
    variables: dict[str, str] | None = None


class EvalJobRequest(BaseModel):
    prompt_name: str = Field(min_length=1, max_length=300)
    version: str = Field(min_length=1, max_length=20)
    model: str | None = Field(default=None, max_length=100)
    judges: bool = True
    limit: int | None = Field(default=None, ge=1, le=1000)
    dataset: str | None = Field(default=None, max_length=300)  # None = the use case's golden set


class NewPromptRequest(BaseModel):
    use_case: str = Field(min_length=1, max_length=100)
    template: str = Field(min_length=1, max_length=50000)
    change_note: str = Field(min_length=1, max_length=1000)


class RetireVersionsRequest(BaseModel):
    versions: list[str] = Field(min_length=1, max_length=500)


class RegisterRequest(BaseModel):
    template: str = Field(min_length=1, max_length=50000)
    change_note: str = Field(min_length=1, max_length=1000)
    base_version: str | None = Field(default=None, max_length=20)


class ReviewRequest(BaseModel):
    run_id: str = Field(min_length=1, max_length=64)
    decision: str = "approved"


class DecisionRequest(ReviewRequest):
    reviewer: str = Field(min_length=1, max_length=200)
    rationale: str = Field(min_length=1, max_length=4000)
    publish: bool = True


class PlaygroundRequest(BaseModel):
    models: list[str] = Field(min_length=1, max_length=4)
    prompt: str = Field(min_length=1, max_length=8000)
    system: str | None = Field(default=None, max_length=8000)


async def _chat_events(services, started):
    """A new turn's events: what started it, then the reply as the worker writes it (X-83)."""
    turn_id = None
    async for event in iterate_in_threadpool(started):  # storing the message and queueing the turn block
        if event.get("type") == "turn":
            turn_id = event["job_id"]
        yield event
    if turn_id is not None:
        async for event in services.follow_turn(turn_id):
            yield event


async def _sse(events, logger: logging.Logger | None = None) -> Any:
    """Server-Sent Events; error events (and a failure mid-stream) become catalogued notices."""

    def frame(event: dict) -> str:
        return f"event: {event.get('type', 'message')}\ndata: {json.dumps(event, default=str)}\n\n"

    try:
        async for event in events:
            if event.get("type") == "error":
                notice = chat_error_event(
                    CATALOG,
                    category=event.get("category"),
                    text=str(event.get("message", "")),
                    type_names=event.get("error_types") or (),  # an error raised in the worker (Q11)
                )
                if logger:
                    logger.warning(
                        "chat_error_event",
                        extra={
                            "reference": notice["reference"],
                            "error_code": notice["code"],
                            "error_category": event.get("category"),
                        },
                    )
                event = notice
            yield frame(event)
    except Exception as exc:  # the stream has started: report in-band, log the cause
        notice = chat_error_event(CATALOG, exc=exc)
        if logger:
            logger.error(
                "chat_stream_failed",
                exc_info=exc,
                extra={
                    "reference": notice["reference"],
                    "error_code": notice["code"],
                    "error_type": type(exc).__name__,
                },
            )
        yield frame(notice)


def default_services(settings: AppSettings) -> AppServices:
    from .. import telemetry
    from ..config import load_profile
    from ..logging_config import configure_logging
    from ..notebook_support import model_service_env

    logger = configure_logging(queued=True, service="lighthouse-api")
    telemetry.instrument_mlflow()
    for key, value in model_service_env().items():  # UNITY_GATEWAY_*_MODEL from the catalog
        os.environ.setdefault(key, value)
    from ..platform.live import live_profile
    from ..sessions.factory import make_store

    profile = live_profile(load_profile(settings.profile), logger)  # follows what people save in the app (ADR-041)
    import mlflow  # Prompt Registry and evaluation runs

    if profile.tracking_uri:
        mlflow.set_tracking_uri(profile.tracking_uri)
    if profile.registry_uri:
        mlflow.set_registry_uri(profile.registry_uri)
    store, cache, effective = make_store(settings.session_store, settings.sqlite_path, logger)
    return AppServices(
        profile,
        replace(settings, session_store=effective),
        store,
        logger,
        cache=cache,
        store_factory=lambda mode: make_store(mode, settings.sqlite_path, logger),
    )


def _warn_if_schema_behind(profile, log) -> None:
    """Local Postgres: say at start that the platform schema is behind this code (CLAUDE.md: never
    start the app on code ahead of the schema), with the command that fixes it."""
    if getattr(profile, "platform", None) is None:
        return
    from ..platform.runtime import schema_gap

    gap = schema_gap(profile, log)
    if gap is not None:
        current, heads = gap
        log.error(
            "platform_schema_behind",
            extra={
                "error_category": "config",
                "reason": (
                    f"platform schema at {','.join(current) or 'base'}, this code needs {','.join(heads)}: sign-in and "
                    "the pages that use the newer tables fail until it is upgraded; run lighthouse --profile <profile> "
                    "platform db upgrade (locally: python3 scripts/setup_local.py)"
                ),
            },
        )


def _use_case_retired(services, name: str) -> bool:
    """Is the use case retired (ADR-037)? Unknown (no tables, an index without states) counts as not retired."""
    try:
        return bool(services.experiments is not None and services.experiments.is_retired(name))
    except Exception:
        return False


def _install_retired_read_only(app: FastAPI, services, life) -> None:
    @app.middleware("http")
    async def retired_use_cases_are_read_only(request: Request, call_next):
        """Nothing under a retired use case changes any more (ADR-037): its scorers, datasets, settings,
        configurations and studio. Reading stays possible."""
        match = re.match(r"^/api/usecases/([^/]+)/(?!retire$)", request.url.path)
        if request.method != "GET" and match and life.freeze_retired_use_cases:
            name = match.group(1)
            if await run_in_threadpool(_use_case_retired, services, name):  # reads tables: never on the event loop
                return JSONResponse(
                    {
                        "detail": f"The use case {name} is retired. Retired use cases stay as history and "
                        "cannot change; create a new use case instead."
                    },
                    status_code=409,
                )
        return await call_next(request)


def create_app(services: AppServices | None = None, settings: AppSettings | None = None) -> FastAPI:
    settings = settings or (services.settings if services else AppSettings.from_env())
    started_for_real = services is None  # tests inject their services: no database check
    services = services or default_services(settings)
    app = FastAPI(title="Nebula API", version="1.0")
    log = services.logger if services else get_logger(__name__)
    from ..lifecycle import load_lifecycle

    life = load_lifecycle()  # config/lifecycle.yaml (ADR-037, ADR-038): checked at start
    install_error_handlers(app, log)  # every failure answers with a polite, catalogued notice
    from ..access.runtime import AccessRuntime
    from .auth import install_access

    access = getattr(services, "access_runtime", None) or AccessRuntime.build(
        services.profile,
        getattr(services, "access_sql", None) or getattr(services, "platform_sql", None),
        log,
        getattr(services, "host", None),
    )
    services.access_runtime = access
    if started_for_real:
        _warn_if_schema_behind(services.profile, log)
        # background jobs and the schedules that were threads here (gateway check, ADR-039; Kong usage, B3) run in
        # the worker: embedded in this process, or a worker service (Q10)
        services.start_worker()
    # registered before access, so it runs after it: only someone who may change a use case hears it is retired (X-85)
    _install_retired_read_only(app, services, life)
    install_access(app, access, log, shell=services.shell)  # sessions, CSRF, /auth, /api/me, /api/bootstrap (ADR-028)
    from .experiments import experiments_of_use_cases, install_experiments

    install_experiments(app, services, access)  # use cases = MLflow experiments (ADR-030, US2)
    from .scorers import install_scorers

    install_scorers(app, services, access)  # custom scorers and new use cases (ADR-030, US4)
    from .scorer_library import install_scorer_library

    install_scorer_library(app, services)  # the Scorers page (X-27)
    from .configurations import install_configurations

    install_configurations(app, services, access)  # evaluation configurations (US5)
    from .access_admin import install_access_admin

    install_access_admin(app, access, services)  # organizations, members, group mappings, audit (AC6)
    from .job_routes import install_job_routes

    install_job_routes(app, services)  # background jobs: list, detail, cancel, live updates (Q4)
    from .job_limits import install_job_limits

    install_job_limits(app, services, log)  # job limits set by superadmins (X-68, ADR-051)
    features = settings.features

    @app.middleware("http")
    async def feature_gate(request, call_next):
        """A switched-off feature's routes answer with a catalogued notice (ADR-027)."""
        off = features.blocks(request.url.path)
        if off is not None:
            from fastapi.responses import JSONResponse

            return JSONResponse(feature_disabled_error(off, new_reference()).body(), status_code=404)
        return await call_next(request)

    if started_for_real:

        @app.middleware("http")
        async def wake_worker(request, call_next):
            """While people use the app, the embedded worker runs its schedules (Q10; it stops after its idle period)."""
            if request.url.path.startswith("/api/"):
                services.wake_worker()
            return await call_next(request)

        app.router.add_event_handler("shutdown", services.stop_worker)  # running jobs finish or are picked again

    @app.get("/api/health")
    def health():
        """Liveness (PF4): answers from memory; no configuration refresh, credential or database."""
        return services.liveness()

    @app.get("/api/health/deep")
    def health_deep():
        """The full check: live settings read again, model connection, conversation store (Doctor, setup, the UI's
        status once the shell shows)."""
        services.refresh_config()
        return services.health()

    @app.post("/api/warmup")
    def warmup():
        return services.warmup()

    @app.get("/api/models")
    def models():
        services.refresh_config(background=True)
        return {"models": services.models()}

    @app.post("/api/chat")
    def chat(request: ChatRequest, http: Request):
        services.refresh_config(background=True)
        started = services.chat(
            request.message,
            request.model,
            request.session_id,
            request.agent_id,
            owner=_owner(http),
            viewer=_viewer(http),
        )
        return StreamingResponse(
            _sse(_chat_events(services, started), log),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.get("/api/sessions")
    def sessions(request: Request, agent: str | None = Query(default=None, max_length=100, pattern=r"^[a-z0-9_]+$")):
        """Conversations, newest first; ?agent=<agent_id> lists one agent's conversations. Signed in:
        only the person's own (and their organization's from before sign-in)."""
        principal_id, org_id = _viewer(request)
        listed = services.store.list(agent_id=agent, principal_id=principal_id, org_id=org_id)
        return {
            "sessions": [
                {
                    "session_id": s.session_id,
                    "title": s.title,
                    "updated_at": s.updated_at,
                    "model": s.model,
                    "agent_id": s.agent_id,
                }
                for s in listed
            ]
        }

    def _own_session(request: Request, session_id: str):
        found = services.store.get(session_id)
        if found is None or not found.visible_to(*_viewer(request)):
            raise HTTPException(404, "session not found")  # someone else's: not found, never "forbidden"
        return found

    def _owner(request: Request) -> tuple[str | None, str | None]:
        """Who a new conversation belongs to (recorded whenever someone is signed in)."""
        ctx = getattr(request.state, "access", None)
        return (ctx.principal.principal_id, ctx.org_id) if ctx is not None else (None, None)

    def _viewer(request: Request) -> tuple[str | None, str | None]:
        """Whose conversations and agents a request sees: only enforced (audit never filters)."""
        return _owner(request) if scope_of(request) is not None else (None, None)

    @app.get("/api/sessions/{session_id}")
    def session(session_id: str, request: Request):
        found = _own_session(request, session_id)
        return {
            "session_id": found.session_id,
            "title": found.title,
            "model": found.model,
            "agent_id": found.agent_id,
            "messages": [m.__dict__ for m in found.messages],
            "turn": _open_turn(found.session_id),  # a reply still being made in the background (Q11)
        }

    def _open_turn(session_id: str) -> dict | None:
        turn = services.store.open_turn(session_id)
        if turn is None:
            return None
        job = services._job_state(turn.turn_id)
        if job is not None and not job.status.open:  # ended in a worker that could not write it down
            return None
        return {"turn_id": turn.turn_id, "status": turn.status, "events": len(turn.events)}

    @app.get("/api/sessions/{session_id}/turns/{turn_id}")
    def follow_turn(session_id: str, turn_id: str, request: Request, after: int = Query(default=0, ge=0)):
        """The events of a turn of the person's own conversation from ``after`` on, as they come (Q11): the page
        follows a reply it left or that another tab started."""
        _own_session(request, session_id)
        turn = services.store.turn(turn_id)
        if turn is None or turn.session_id != session_id:
            raise HTTPException(status_code=404, detail="turn not found")
        return StreamingResponse(
            _sse(services.follow_turn(turn_id, after), log),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.delete("/api/sessions/{session_id}")
    def delete_session(session_id: str, request: Request):
        _own_session(request, session_id)
        services.store.delete(session_id)
        return {"deleted": session_id}

    @app.post("/api/playground")
    def playground(body: PlaygroundRequest, request: Request):
        """Starts a ``playground.run`` job (Q7): ``202`` with its ID; the Playground follows it and opens the result
        from its history."""
        unknown = [m for m in body.models if m not in services.offered_models]
        if unknown:
            raise HTTPException(400, f"unknown models: {unknown}")
        started = services.start_playground(requester_of(request), body.models, body.prompt, body.system)
        return JSONResponse(job_started(services, started), 202)

    @app.get("/api/playground/history")
    def playground_history(request: Request, limit: int = 10, offset: int = 0):
        """The signed-in person's own runs, newest first, without text (Q7)."""
        return services.playground_history(requester_of(request), limit, offset)

    @app.get("/api/playground/history/{job_id}")
    def playground_history_item(job_id: str, request: Request):
        """One of the person's own runs with what the models answered; anyone else's is not found (Q7)."""
        return services.playground_item(requester_of(request), job_id)

    @app.get("/api/usage/summary")
    def usage_summary(request: Request, hours: int = 24, use_case: str | None = None, org_id: str | None = None):
        try:
            return services.usage_summary(hours, use_case, usage_org(request, org_id))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/api/cache")
    def cache_stats():
        return services.cache_stats()

    @app.delete("/api/cache")
    def cache_clear():
        return services.cache_clear()

    @app.get("/api/usage/recent")
    def usage_recent(request: Request, limit: int = 50, org_id: str | None = None):
        try:
            return {"calls": services.usage_recent(limit, usage_org(request, org_id))}
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/api/traces/recent")
    def recent_traces(request: Request, refresh: bool = False):
        result = services.traces.recent(refresh=refresh)
        scope = scope_of(request)  # applied to every answer, cached or not (X-76)
        return result if scope is None else services.traces_of_visible_runs(result, scope.sees_prompt)

    @app.get("/api/evals/runs")
    def eval_runs(
        request: Request,
        limit: int = 20,
        offset: int | None = None,
        prompt: list[str] = Query(default=[]),
        version: list[str] = Query(default=[]),
        model: list[str] = Query(default=[]),
        verdict: list[str] = Query(default=[]),
    ):
        """Without offset: the latest runs (legacy list). With offset: one page of the runs table,
        filters applied before paging, plus total and filter facets (R14). With access enforced,
        only runs of the active organization's prompts (the org filter is applied before paging)."""
        scope = scope_of(request)
        if scope is not None:
            mine = sorted(
                {short(p["name"]) for p in scope.keep("prompt", _registry_call(services.registry_service.list_prompts))}
            )
            asked = [p for p in prompt if short(p) in mine] if prompt else mine
            if not asked:
                return {"runs": [], "total": 0, "facets": {"prompt": [], "version": [], "model": [], "verdict": []}}
            if offset is None and not (prompt or version or model or verdict):
                return {"runs": scope.keep("prompt", services.eval_runs(limit), key="prompt_name")}
            prompt = asked
        if offset is None and not (prompt or version or model or verdict):
            return {"runs": services.eval_runs(limit)}
        try:
            page = services.eval_runs_page(limit, offset or 0, prompt, version, model, verdict)
            if scope is not None and page.get("facets"):  # the filter never names a prompt the person cannot see
                page = {
                    **page,
                    "facets": {
                        **page["facets"],
                        "prompt": [p for p in page["facets"].get("prompt") or [] if short(p) in mine],
                    },
                }
            return page
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/api/evals/runs/{run_id}")
    def eval_run(run_id: str, request: Request):
        try:
            found = services.eval_run(run_id)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        scope = scope_of(request)
        if not found or (scope and not scope.sees_prompt(found["run"]["prompt_name"])):
            raise HTTPException(404, "run not found")
        return found

    def _case_count(found: dict) -> int | None:
        """How many cases the run scored (its rows are per criterion): a trace load is complete with one each."""
        return len({c.get("case_id") for c in found.get("cases") or []}) or None

    @app.get("/api/evals/runs/{run_id}/traces")
    def eval_run_traces(run_id: str, request: Request):
        """The run's traces from its ``eval.traces`` job (Q6); while it loads, its job ID for the page to follow.
        The first open starts the load from this GET (ADR-050: a read with a side effect, one per run at a time)."""
        found = eval_run(run_id, request)  # 404 for an unknown run or another organization's
        return services.run_traces(requester_of(request), run_id, found["run"]["prompt_name"], cases=_case_count(found))

    @app.post("/api/evals/runs/{run_id}/traces/reload")
    def eval_run_traces_reload(run_id: str, request: Request):
        """The person's *Load again* after a failed or partial load: a state change, so a POST with the CSRF header."""
        found = eval_run(run_id, request)
        return services.run_traces(
            requester_of(request), run_id, found["run"]["prompt_name"], cases=_case_count(found), reload=True
        )

    @app.get("/api/dashboard")
    def dashboard(
        request: Request,
        page: str = "overview",
        days: int | None = 7,
        start: str | None = None,
        end: str | None = None,
        org_id: str | None = None,
        model_key: list[str] = Query(default=[]),
        use_case_id: list[str] = Query(default=[]),
        activity: list[str] = Query(default=[]),
        purpose: list[str] = Query(default=[]),
        status: list[str] = Query(default=[]),
    ):
        filters = {
            "model_key": model_key,
            "use_case_id": use_case_id,
            "activity": activity,
            "purpose": purpose,
            "status": status,
        }
        try:
            return services.dashboard(page, days, start, end, filters, usage_org(request, org_id))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/api/dashboard/calls")
    def dashboard_calls(
        request: Request,
        days: int | None = 7,
        start: str | None = None,
        end: str | None = None,
        limit: int = 10,
        offset: int = 0,
        org_id: str | None = None,
        model_key: list[str] = Query(default=[]),
        use_case_id: list[str] = Query(default=[]),
        activity: list[str] = Query(default=[]),
        purpose: list[str] = Query(default=[]),
        status: list[str] = Query(default=[]),
    ):
        filters = {
            "model_key": model_key,
            "use_case_id": use_case_id,
            "activity": activity,
            "purpose": purpose,
            "status": status,
        }
        try:
            return services.dashboard_calls(days, start, end, filters, limit, offset, usage_org(request, org_id))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    from .identity import identity_for

    identity = identity_for(services.profile)

    def _user(request: Request):
        """Who pressed the button (Identity port, R13): the host's signed-in user (Databricks Apps
        by default; platform.identity), else None = the login name. Recorded as recorded_by next
        to the reviewer the form names. With sign-in (ADR-028) the signed-in principal is the user."""
        ctx = getattr(request.state, "access", None)
        if ctx is not None:
            name = ctx.principal.email or ctx.principal.display_name or ctx.principal.principal_id
            return lambda: name
        return identity.as_callable(request.headers)

    def _registry_call(fn):
        try:
            return fn()
        except DatasetStoreUnavailable:
            raise  # catalogued notice (datasets_unavailable), not raw text
        except ConfigurationError as exc:
            raise HTTPException(400, str(exc)) from exc
        except PromptRegistryError as exc:
            log.warning("prompt_registry_call_failed", extra={"error_type": type(exc).__name__})
            raise HTTPException(502, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    def _prompt_buttons(request: Request, names: list[str]) -> dict[str, dict]:
        """What the signed-in person may do with each prompt: the same rules as the routes, with owners, shares and roles
        read once. ``access``: owner | all | edit | view | outside (None without sign-in, when every button shows)."""
        from .permissions import ROUTES

        ctx, shared = getattr(request.state, "access", None), prompt_access(request)
        if shared is None:
            return {
                n: {
                    "can_edit": True,
                    "can_retire": True,
                    "can_retire_prompt": True,
                    "can_share": False,
                    "access": None,
                    "from_org": None,
                    "owner": None,
                }
                for n in names
            }
        routes = {
            "can_edit": "/api/prompts/{name}/versions",
            "can_retire": "/api/prompts/{name}/versions/retire",
            "can_retire_prompt": "/api/prompts/{name}/retire",
            "can_share": "/api/prompts/{name}/shares",
        }
        resources = {n: shared.resource(n) for n in names}
        allowed = iter(
            access.authorizer.allows_many(
                ctx.principal,
                [(ROUTES[("POST", path)].permission, resources[n]) for n in names for path in routes.values()],
            )
        )
        found = {}
        for n in names:
            level, org = resources[n].level, shared.org(resources[n].org_id)
            if not access.enforced:  # audit mode records what it would refuse and hides nothing
                found[n] = {
                    **{button: next(allowed) for button in routes},
                    "access": None,
                    "from_org": None,
                    "owner": _person(resources[n].owner_id),
                }
                continue
            found[n] = {
                **{button: next(allowed) for button in routes},
                "access": "owner" if shared.is_owner(n) else "all" if level == FULL else level,
                "from_org": (org.name if org else None) if level == OUTSIDE else None,
                "owner": _person(resources[n].owner_id),
            }
        return found

    def _person(principal_id: str | None) -> str | None:
        """A person's name for a list; a name is a help, so a store that cannot answer leaves it out."""
        runtime = getattr(services, "access_runtime", None)
        if not principal_id or runtime is None or runtime.store is None:
            return None
        try:
            found = runtime.store.get_principal(principal_id)
        except Exception:
            return None
        return (found.display_name or found.email) if found else None

    def _creators(request: Request, names: list[str]) -> dict[str, str | None]:
        """Who created each prompt: its owner in the organization (the person who created it in the app), else
        the name recorded on its first version, else None (made by a script or before sign-in existed)."""
        runtime = getattr(services, "access_runtime", None)
        owners = resource_names(runtime.store, "prompt") if runtime is not None and runtime.store is not None else None
        people: dict[str, str | None] = {}
        found = {}
        for name in names:
            owner = owners.get(name)[1] if owners is not None else None
            if owner and owner not in people:
                people[owner] = _person(owner)
            if _from_outside(request, name):  # the owner's name only, never who registered a version
                found[name] = people.get(owner)
                continue
            try:
                found[name] = (people.get(owner) if owner else None) or services.registry_service.created_by(name)
            except Exception:
                found[name] = None
        return found

    def _sees_all_prompts(request: Request) -> bool:
        ctx = getattr(request.state, "access", None)
        return (
            scope_of(request) is None
            or "prompt.view.all" in access.authorizer.permissions(ctx.principal, ctx.org_id).all
        )

    @app.get("/api/prompts")
    def prompts(request: Request):
        listed = _registry_call(services.registry_service.list_prompts)
        scope = scope_of(request)
        listed = [p for p in listed if scope.opens_prompt(p["name"])] if scope else listed
        names = [p["name"] for p in listed if not p.get("error")]
        buttons, creators = _prompt_buttons(request, names), _creators(request, names)
        return {
            "prompts": [
                p
                if p.get("error")
                else {
                    **p,
                    **{
                        k: v and not p.get("retired") if k.startswith("can_") else v
                        for k, v in buttons[p["name"]].items()
                    },
                    **({"retired_info": None} if buttons[p["name"]]["access"] == OUTSIDE else {}),
                    "created_by": creators[p["name"]],
                }
                for p in listed
            ],
            "sees_all": _sees_all_prompts(request),
            "filters": life.filters["prompts"].as_dict(),
        }

    # Agents, Models and AI Gateway pages (spec-workspace-v2 A5): configuration only, no outside calls
    @app.get("/api/agents")
    def agents(request: Request):
        from .platform_view import agents_view

        services.refresh_config(background=True)
        entries, registry = services.agent_registry.entries()
        scope = scope_of(request)
        if scope is not None:  # enforced: the active organization's agents
            entries = [e for e in entries if e.visible_in(scope.org_id)]
        return {
            "agents": agents_view(services.profile, services.config, services.registry_service.champion, entries),
            "registry": registry,
        }

    # Agent Registry Marketplace (feature agent_marketplace): agents from the registry tables at once,
    # each agent's prompt from the Prompt Registry on its own call with a time limit.
    @app.get("/api/agents/marketplace")
    def agents_marketplace(request: Request):
        """Agent details with the prompt each agent runs (one to one); no Prompt Registry call."""
        from ..platform.agent_registry import shared_prompts
        from .platform_view import marketplace_view

        services.refresh_config(background=True)
        entries, registry = services.agent_registry.entries()
        scope = scope_of(request)
        if scope is not None:  # enforced: the active organization's agents
            entries = [e for e in entries if e.visible_in(scope.org_id)]
        return {
            "agents": marketplace_view(services.profile, services.config, entries),
            "registry": registry,
            "shared_prompts": shared_prompts(entries),
            "prompt_lookup_timeout_s": services.settings.prompt_lookup_timeout_s,
            "filters": life.filters["agents"].as_dict(),
            "protect_default_agent": life.protect_default_agent,
            **life.display(),
        }

    @app.get("/api/agents/marketplace/{agent_id}/prompt")
    def agents_marketplace_prompt(request: Request, agent_id: str = PathParam(max_length=100, pattern=r"^[a-z0-9_]+$")):
        """The agent's prompt (version its alias points to, template). Waits at most
        LIGHTHOUSE_PROMPT_LOOKUP_TIMEOUT seconds: MLflow keeps retrying a server that is down."""
        from .platform_view import prompt_view, resolve_prompt

        entry = services.agent_registry.get(agent_id)
        scope = scope_of(request)
        if entry is not None and scope is not None and not entry.visible_in(scope.org_id):
            entry = None  # another organization's agent: same answer as unknown
        if entry is None:
            raise HTTPException(404, f"agent {agent_id} is not registered")
        if entry.version is None:
            return {"agent_id": agent_id, "prompt": None, "error": None}
        name = resolve_prompt(services.profile, entry.version.prompt_name)
        alias = entry.version.prompt_alias
        if scope is not None and not scope.sees_prompt(name):
            if not services.registry_service.prompt_exists(name):
                return {
                    "agent_id": agent_id,
                    "prompt": {"name": name, "alias": alias, "registered": False},
                    "error": None,
                }
            return {
                "agent_id": agent_id,
                "prompt": {"name": name, "alias": alias},
                "error": {
                    "code": "prompt_not_shared",
                    "detail": "This prompt is not shared with you. Its owner or an administrator of "
                    "your organization can share it.",
                },
            }
        timeout = services.settings.prompt_lookup_timeout_s
        try:
            prompt = _within(timeout, prompt_view, name, alias, services.registry_service.versions)
            return {"agent_id": agent_id, "prompt": prompt, "error": None}
        except LookupTimeout:
            log.warning("marketplace_prompt_timeout", extra={"agent_id": agent_id, "timeout_s": timeout})
            error = {
                "code": "prompt_registry_slow",
                "detail": f"The Prompt Registry did not answer within {timeout:g} s.",
            }
        except Exception as exc:  # registry unreachable, prompt not found, no access
            log.warning(
                "marketplace_prompt_unavailable", extra={"agent_id": agent_id, "error_type": type(exc).__name__}
            )
            error = {
                "code": "prompt_registry_unavailable",
                "detail": f"The Prompt Registry could not be read ({type(exc).__name__}).",
            }
        return {"agent_id": agent_id, "prompt": {"name": name, "alias": alias}, "error": error}

    # create / edit / delete agents (same feature; rules in platform/agent_admin.py)
    from .marketplace_admin import install_marketplace_admin

    install_marketplace_admin(
        app, services, log, within=lambda fn: _within(services.settings.prompt_lookup_timeout_s, fn)
    )

    from .models_admin import install_models_admin

    install_models_admin(app, services, log)  # Model Management, Catalog (ADR-041)
    from .model_notices import install_model_notices

    install_model_notices(app, services, log)  # lifecycle notices of models (MM1)
    from .gateway_connection import can_configure, install_gateway_connection

    install_gateway_connection(app, services, log)  # AI Gateway, Kong connection (ADR-042)

    @app.get("/api/platform/gateway")
    def platform_gateway(request: Request):
        from .platform_view import gateway_view

        return {**gateway_view(services.profile), "can_configure": can_configure(request, services)}

    # Doctor page: access you have and lack, differences from config/workspace.yaml, what to ask for.
    # Read-only on the workspace; the checks run as the account this app is signed in with.
    # Q5: a run is a background job (``platform.doctor``); the page follows it and reads the result here afterwards.
    @app.get("/api/platform/doctor")
    def platform_doctor(request: Request):
        from .job_routes import requester_of

        return services.doctor_state(requester_of(request))

    @app.post("/api/platform/doctor/run")
    def platform_doctor_run(request: Request):
        from fastapi.responses import JSONResponse

        from .job_routes import requester_of

        status, body = services.run_doctor(requester_of(request))
        return JSONResponse(body, status_code=status)

    @app.get("/api/review/queue")
    def review_queue(request: Request):
        queue = _registry_call(services.registry_service.review_queue)
        scope = scope_of(request)
        if scope and isinstance(queue, dict):
            queue = {k: scope.keep("prompt", v) if isinstance(v, list) else v for k, v in queue.items()}
        if isinstance(queue, dict):
            _mark_decidable(request, queue)
        return queue

    def _mark_decidable(request: Request, queue: dict) -> None:
        """Mark what the signed-in person may act on (AC13): ``can_decide`` (approve a pending version,
        publish an approved one) and ``yours`` (they wrote it). Without a signed-in person every item
        stays decidable, as before access control."""
        from ..access.sod import AUTHOR_TAG, store_version_resource

        ctx = getattr(request.state, "access", None)
        runtime = getattr(services, "access_runtime", None)
        me = ctx.principal.principal_id if ctx is not None else None
        shared = prompt_access(request)
        for key, permission in (("pending", "prompt.version.approve"), ("approved", "prompt.version.publish")):
            for entry in queue.get(key) or []:
                author = entry.get("author_principal_id")
                entry["yours"] = bool(me and author == me)
                entry["can_evaluate"] = (
                    shared is None or not access.enforced or shared.level(entry["name"]) in (FULL, EDIT)
                )
                if shared is None:
                    entry["can_decide"] = True
                    continue
                org_id, owner = shared.names.get(entry["name"])
                resource = store_version_resource(
                    runtime.store,
                    entry["name"],
                    entry["version"],
                    {AUTHOR_TAG: author} if author else {},
                    org_id,
                    owner,
                    shared.level(entry["name"]),
                )
                entry["can_decide"] = runtime.authorizer.allows(ctx.principal, permission, resource)

    def _may(request: Request, method: str, path: str, name: str) -> bool:
        """Would the signed-in person be allowed this route on this prompt (its org and owner)? For showing a
        button only; the route itself is the enforcement point. Without sign-in every button shows, as before."""
        from .auth import resource_for
        from .permissions import ROUTES

        ctx = getattr(request.state, "access", None)
        runtime = getattr(services, "access_runtime", None)
        if ctx is None or runtime is None or runtime.store is None:
            return True
        rule = ROUTES[(method, path)]
        return runtime.authorizer.allows(
            ctx.principal, rule.permission, resource_for(runtime, ctx, rule, {"name": name})
        )

    def _from_outside(request: Request, name: str) -> bool:
        """Shared with the person from another organization: they get the text and versions only (ADR-043)."""
        shared = prompt_access(request)
        return access.enforced and shared is not None and shared.level(name) == OUTSIDE

    def _outside_version(v: dict) -> dict:
        """A version without what the prompt's organization recorded about it: people, reviews and run IDs."""
        return {
            **v,
            "tags": {},
            "review": None,
            "retired": {"by": None, "at": (v.get("retired") or {}).get("at")} if v.get("retired") else None,
        }

    @app.get("/api/prompts/{name}/versions")
    def prompt_versions(name: str, request: Request):
        versions = _registry_call(lambda: services.registry_service.versions(name))
        retired = bool(versions) and all(v.get("status") == "retired" for v in versions)
        buttons = {
            k: v and not retired if k.startswith("can_") else v
            for k, v in _prompt_buttons(request, [name])[name].items()
        }
        if _from_outside(request, name):
            return {
                "name": name,
                "versions": [_outside_version(v) for v in versions],
                "retired": retired,
                "eval_runs": [],
                "deleted_versions": [],
                "created_by": _creators(request, [name])[name],
                "used_by_agents": [],
                **buttons,
            }
        return {
            "name": name,
            "versions": versions,
            "retired": retired,
            "eval_runs": _registry_call(lambda: services.evaluations.runs_for_version(name, None)),
            "deleted_versions": _registry_call(lambda: services.registry_service.deleted_versions(name)),
            "created_by": _creators(request, [name])[name],
            "used_by_agents": _agents_using(name),
            **buttons,
        }

    def _jobs_running(prompt: str, number: str | None = None) -> bool:
        return services.evaluation_running(prompt, number)

    def _refused(fn):
        try:
            return _registry_call(fn)
        except PromptVersionNotFound as exc:
            raise HTTPException(404, "That prompt or version was not found. Please reload the page.") from exc
        except PromptRetireRefused as exc:
            raise HTTPException(409, str(exc)) from exc

    def _agent_entries() -> list:
        """The registered agents, read uncached; only the built-in default agent without platform tables."""
        from ..platform.agent_registry import DEFAULT_AGENT, AgentRegistry

        try:
            queries = services.queries
        except ConfigurationError:
            return [DEFAULT_AGENT]
        return AgentRegistry(services.platform_sql()[0], queries, services.logger).entries()[0]

    def _agents_using(prompt: str) -> list[str]:
        """Agents not retired whose current version runs this prompt, read uncached: such an agent must be retired or
        given another prompt before the prompt is retired. Unreadable registry: one line saying so, never empty."""
        from ..platform.agent_registry import DEFAULT_AGENT, AgentRegistry

        try:
            queries = services.queries
        except ConfigurationError:  # no platform tables: only the built-in default agent exists
            entries, info = [DEFAULT_AGENT], {"source": "built-in"}
        else:
            entries, info = AgentRegistry(services.platform_sql()[0], queries, services.logger).entries()
        if info.get("source") != "registry" and str(info.get("detail", "")).startswith(
            "The agent registry could not be read"
        ):
            return ["the agent registry could not be read to check"]
        return [
            e.display_name
            for e in entries
            if e.version is not None and not e.retired and short(e.version.prompt_name) == short(prompt)
        ]

    def _retire_versions(name: str, versions: list[str], user: str | None = None, check: bool = False) -> dict:
        configs = services.eval_configs
        return services.registry_service.retire_versions(
            name,
            versions,
            user=user,
            check=check,
            pinned_by=configs.pinning
            if configs is not None and life.checks("prompt", "saved_configuration")
            else (lambda prompt, number: []),
            running=_jobs_running if life.checks("prompt", "running_evaluation") else (lambda prompt, number: False),
            agents_using=_agents_using if life.checks("prompt", "live_agent") else (lambda prompt: []),
        )

    @app.get("/api/prompts/{name}/impact")
    def prompt_impact(name: str, versions: str | None = Query(default=None, max_length=2000, pattern=r"^\d+(,\d+)*$")):
        """What retiring these versions (``versions=1,2``), or the whole prompt, needs first and changes."""
        found = Impact()
        try:
            would = _registry_call(
                lambda: (
                    _retire_prompt(name, check=True)
                    if versions is None
                    else _retire_versions(name, versions.split(","), check=True)
                )
            )
        except PromptVersionNotFound as exc:
            raise HTTPException(404, "That prompt or version was not found. Please reload the page.") from exc
        except PromptRetireRefused as exc:
            return Impact(exc.reasons, exc.steps).as_dict()
        configs = services.eval_configs
        if versions is not None and would["unpublished"] and configs is not None:
            waiting = configs.pinning(name, "@champion")
            if waiting:
                found.effects.append(
                    "Saved configurations that run the published version cannot start until another version is "
                    f"published: {named(waiting)}."
                )
        runtime = getattr(services, "access_runtime", None)
        if versions is None and runtime is not None and runtime.store is not None:
            shares = runtime.store.shares_of("prompt", resource_names(runtime.store, "prompt").key(name) or name)
            if shares:
                everyone = any(s.grantee_type == "org" for s in shares)
                found.effects.append(
                    f"It is shared with {'everyone in the organization' if everyone else count(len(shares), 'person', 'people')}; "
                    "they can no longer use it either."
                )
        return found.as_dict()

    @app.post("/api/prompts/{name}/versions/retire")
    def prompt_versions_retire(name: str, body: RetireVersionsRequest, request: Request):
        """Retire the chosen versions (not every remaining one: that is retiring the prompt). Nothing is deleted."""
        who = _user(request)
        result = _refused(lambda: _retire_versions(name, body.versions, who() if who else None))
        if result.get("unpublished"):
            services.prompt_published()  # the published version went: the copilot reloads
            result["release"] = services.releases.prompt_retired(name, _actor(request))
        return result

    def _record_retired(name: str, request: Request) -> str:
        """The prompt's main row (org_resource, SCD2) gets its retired version (ADR-037). Without platform tables the
        registry tags are the only record, and the answer says so."""
        runtime = getattr(services, "access_runtime", None)
        if runtime is None or runtime.store is None:
            log.warning("prompt_retire_not_recorded", extra={"prompt_name": name, "reason": "no access store"})
            return "skipped"
        try:
            runtime.store.retire_resource("prompt", name, _actor(request))
        except Exception as exc:  # the registry already shows it retired; say what is missing
            log.error("prompt_retire_not_recorded", extra={"prompt_name": name, "error_type": type(exc).__name__})
            return "failed"
        return "recorded"

    @app.post("/api/prompts/{name}/retire")
    def prompt_retire(name: str, request: Request):
        """Retire the whole prompt, also its only or published version, unless the app, a live agent, a saved
        configuration or a running evaluation needs it. Nothing is deleted; retired is final."""
        who = _user(request)
        result = _refused(lambda: _retire_prompt(name, who() if who else None))
        services.prompt_published()  # the copilot reloads prompts on its next turn
        return {
            **result,
            "record": _record_retired(name, request),
            "release": services.releases.prompt_retired(name, _actor(request)),
        }

    def _retire_prompt(name: str, user: str | None = None, check: bool = False) -> dict:
        configs = services.eval_configs

        def protected(prompt: str) -> str | None:  # config/lifecycle.yaml retire.protected.prompts
            if short(prompt) == short(services.profile.prompt_name or ""):
                return "it is the app's own prompt (the default agent and the command line load it)"
            if short(prompt) in life.protected_prompts:
                return "the app needs it (config/lifecycle.yaml)"
            return None

        return services.registry_service.retire_prompt(
            name,
            user=user,
            protected=protected,
            check=check,
            agents_using=_agents_using if life.checks("prompt", "live_agent") else (lambda prompt: []),
            configs_using=configs.using
            if configs is not None and life.checks("prompt", "saved_configuration")
            else (lambda prompt: []),
            running=(lambda prompt: _jobs_running(prompt))
            if life.checks("prompt", "running_evaluation")
            else (lambda prompt: False),
        )

    @app.get("/api/prompts/{name}/versions/{version}")
    def prompt_version(name: str, version: str, request: Request):
        found = _registry_call(lambda: services.registry_service.version_detail(name, version))
        return {**_outside_version(found), "eval_runs": []} if _from_outside(request, name) else found

    @app.post("/api/prompts/{name}/versions/{version}/review")
    def prompt_review(name: str, version: str, body: ReviewRequest):
        return _registry_call(lambda: services.registry_service.review(name, version, body.run_id, body.decision))

    @app.post("/api/prompts/{name}/versions/{version}/decision")
    def prompt_decision(name: str, version: str, body: DecisionRequest, request: Request):
        principals = _separation_of_duties(request, name, version, body.decision, body.publish)
        result = _registry_call(
            lambda: services.registry_service.decide(
                name,
                version,
                body.run_id,
                body.decision,
                body.reviewer,
                body.rationale,
                body.publish,
                user=_user(request),
                principals=principals,
            )
        )
        if not result.get("recorded"):
            raise HTTPException(409, result)
        _reload_traces(request, body.run_id, name)
        if result.get("published"):
            services.prompt_published()
            result["release"] = services.releases.published(name, _actor(request))
        return result

    @app.post("/api/prompts/{name}/versions/{version}/publish")
    def prompt_publish(name: str, version: str, request: Request):
        _separation_of_duties(request, name, version, "approved", publish=True, approve=False)
        result = _registry_call(lambda: services.registry_service.publish(name, version, user=_user(request)))
        services.prompt_published()
        return {**result, "release": services.releases.published(name, _actor(request))}

    def _reload_traces(request: Request, run_id: str, prompt_name: str) -> None:
        """A decision adds the reviewer's assessment to the run's traces (ADR-016): their kept copy is loaded again,
        so the results page shows it. Never fails the decision, which is already recorded."""
        try:
            found = services.eval_run(run_id) or {}
            services.load_run_traces(requester_of(request), run_id, prompt_name, cases=_case_count(found))
        except Exception as exc:  # noqa: BLE001 - the page loads them on its next open after the copy ages out
            services.logger.warning(
                "eval_traces_reload_not_queued", extra={"run_id": run_id, "error_type": type(exc).__name__}
            )

    def _actor(request: Request) -> str | None:
        """Who did it, for created_by / retired_by (ADR-040): the person's e-mail, not their sign-in ID."""
        from .person import person_name

        return person_name(request, services.profile)

    def _separation_of_duties(
        request: Request, name: str, version: str, decision: str, publish: bool, approve: bool = True
    ) -> dict | None:
        """The version's author approves or publishes it only where the organization allows
        self-approval (ADR-028 rule 2 AC8, ADR-029 AC13). Returns the org, author and reviewer principal
        IDs and whether it is a self-approval, for the release decision (None: nobody signed in)."""
        from ..access.sod import decision_principals, require_decision, store_version_resource

        ctx = getattr(request.state, "access", None)
        runtime = getattr(services, "access_runtime", None)
        if ctx is None or runtime is None or runtime.store is None:
            return None
        shared = prompt_access(request)
        org_id, owner = resource_names(runtime.store, "prompt").get(name)
        tags = _registry_call(lambda: services.registry_service.version_tags(name, version))
        resource = store_version_resource(
            runtime.store, name, version, tags, org_id, owner, shared.level(name) if shared else None
        )
        if approve:
            require_decision(runtime.authorizer, ctx.principal, decision, resource, publish=publish)
        else:
            runtime.authorizer.require(ctx.principal, "prompt.version.publish", resource)
        return decision_principals(resource, ctx.principal.principal_id, decision)

    def _author(request: Request) -> str | None:
        ctx = getattr(request.state, "access", None)
        return ctx.principal.principal_id if ctx is not None else None

    def _own_prompt(name: str | None, request: Request, works_on: bool = False) -> None:
        """A prompt named in a query or body must be one the person sees in the active organization (ADR-043), and
        ``works_on`` it when the request adds to it (an evaluation is recorded as evidence of that prompt)."""
        from ..access.errors import PromptNotShared, PromptViewOnly
        from ..access.model import Decision

        scope = scope_of(request)
        if not name or scope is None or (scope.works_on_prompt(name) if works_on else scope.sees_prompt(name)):
            return
        level = scope.prompts.level(name)
        seen = scope.sees_prompt(name) or level == OUTSIDE
        raise (PromptViewOnly if seen else PromptNotShared)(
            Decision(
                False,
                "eval.run" if works_on else "registry.view",
                "view_only" if seen else "not_shared",
                "a prompt named in the request",
                scope.prompts.principal.principal_id,
                scope.org_id,
            )
        )

    from .prompt_sharing import install_prompt_sharing

    install_prompt_sharing(app, services, log, _registry_call, _user, _author)  # share, clone, owner (ADR-043)

    @app.post("/api/prompts/{name}/versions")
    def prompt_register(name: str, body: RegisterRequest, request: Request):
        _registry_call(lambda: services.check_template(name.rsplit(".", 1)[-1], body.template))
        who = _user(request)
        return _registry_call(
            lambda: services.registry_service.register(
                name,
                body.template,
                body.change_note,
                body.base_version,
                user=who() if who else None,
                author_principal=_author(request),
            )
        )

    @app.get("/api/evals/options")
    def eval_options(request: Request, prompt_name: str | None = None):
        _own_prompt(prompt_name, request)
        return services.eval_options(prompt_name)

    def _run_dataset(prompt_name: str, dataset: str | None, request: Request) -> str | None:
        """The dataset a run of this prompt uses: the chosen one, else the use case's owned golden set (None: the
        seed file). It must be the use case's and the active organization's, as on the dataset routes (X-77)."""
        use_case = short(prompt_name)
        used = dataset or _registry_call(lambda: services.default_dataset(use_case))
        if used and not _registry_call(lambda: is_dataset_of(services, use_case, used, request)):
            raise HTTPException(
                400,
                f"choose one of {use_case}'s golden datasets"
                if dataset
                else f"The {use_case} golden set is not available to your organization. Choose one of your own "
                "golden datasets, or create one.",
            )
        return used

    @app.post("/api/evals/jobs")
    def eval_job_start(body: EvalJobRequest, request: Request):
        _own_prompt(body.prompt_name, request, works_on=True)
        if body.model and body.model not in services.offered_models:
            raise HTTPException(400, f"unknown model: {body.model}")
        if not services.eval_options(body.prompt_name)["spec"]["available"]:
            raise HTTPException(400, f"no evaluation spec for {body.prompt_name}")
        if body.version and str(body.version).isdigit():  # retired is final (ADR-037): never evaluated again
            listed = _registry_call(lambda: services.registry_service.versions(body.prompt_name))
            if any(v["version"] == str(body.version) and v.get("status") == "retired" for v in listed):
                raise HTTPException(
                    400,
                    f"Version {body.version} of {short(body.prompt_name)} is retired; choose a version "
                    "that is not retired.",
                )
        body.dataset = _run_dataset(body.prompt_name, body.dataset, request)  # pinned by digest on the run
        check = _registry_call(lambda: services.eval_check(body.prompt_name, body.version, body.dataset))
        if not check["ok"]:
            raise HTTPException(
                400, "The golden dataset does not fit this prompt version: " + "; ".join(check["errors"])
            )
        if not str(body.version or "").isdigit():
            raise HTTPException(400, "only registered versions can be evaluated from the app; register the draft first")
        started = services.start_evaluation(
            requester_of(request),
            {
                "prompt_name": body.prompt_name,
                "version": str(body.version),
                "model": body.model,
                "judges": body.judges,
                "limit": body.limit,
                "dataset": body.dataset,
            },
        )
        return JSONResponse(job_started(services, started), 202)

    @app.get("/api/evals/check")
    def eval_check(request: Request, prompt_name: str, version: str | None = None, dataset: str | None = None):
        _own_prompt(prompt_name, request)
        dataset = _run_dataset(prompt_name, dataset, request)
        return _registry_call(lambda: services.eval_check(prompt_name, version, dataset))

    from .dataset_routes import install_datasets

    install_datasets(app, services, _registry_call, _user)  # versioned evaluation datasets (US6)
    from .studio import install_studio

    install_studio(app, services, access, _registry_call)  # drafts scorers and golden records for review (US7, US8)

    @app.get("/api/cli/context")
    def cli_context():
        return services.cli_context()

    @app.get("/api/playground/prompts")
    def playground_prompts(request: Request):
        published = _registry_call(services.registry_service.published_prompts)
        development = _registry_call(services.registry_service.development_prompts)
        scope = scope_of(request)
        if scope:
            published, development = scope.keep("prompt", published), scope.keep("prompt", development)
        return {"prompts": published, "development": development}

    @app.get("/api/playground/cases")
    def playground_cases(request: Request, prompt_name: str | None = None):
        _own_prompt(prompt_name, request)
        cases = _registry_call(lambda: services.cases(prompt_name))
        return {
            "cases": [
                {
                    "case_id": c["case_id"],
                    "label": c.get("label") or (c.get("product_segment") or "").replace("_", " "),
                    "inputs": c.get("inputs"),
                }
                for c in cases
            ]
        }

    @app.get("/api/usecases")
    def use_cases(request: Request):
        listed = _registry_call(services.use_cases)
        scope = scope_of(request)
        if scope:  # the use case is the organization's; its prompt and the prompt's results follow the sharing
            listed = [
                u
                if not u.get("prompt_name") or scope.sees_prompt(u["prompt_name"])
                else {
                    **u,
                    "prompt_hidden": bool((u.get("prompt") or {}).get("registered")),
                    "latest_run": None,
                    "latest_version": None,
                }
                for u in listed
            ]
            listed = [{**u, "can_evaluate": scope.works_on_prompt(u.get("prompt_name"))} for u in listed]
        body = {
            "use_cases": scope.keep("usecase", listed) if scope else listed,
            **experiments_of_use_cases(services, access, request, scope),
        }
        if scope and body["managed"]:  # one made in the app has the prompt of its own name
            hidden = {
                short(p["name"])
                for p in _registry_call(services.registry_service.list_prompts)
                if not scope.sees_prompt(p["name"])
            }
            body["managed"] = [{**e, "prompt_hidden": e.get("use_case_id") in hidden} for e in body["managed"]]
        names = {u.get("use_case") or u["name"] for u in body["use_cases"] if not u.get("error")} | {
            e["use_case_id"] for e in body.get("managed") or [] if e.get("use_case_id")
        }
        return {
            **body,
            "filters": life.filters["use_cases"].as_dict(),
            **life.display(),
            "lifecycle": _use_case_lifecycle(
                request, sorted(names), {e["use_case_id"] for e in body.get("managed") or []}
            ),
        }

    def _use_case_lifecycle(request: Request, names: list[str], made_here: set[str]) -> dict[str, dict]:
        """Status and the Edit / Retire buttons of each use case for the signed-in person (ADR-037): the same rules
        as the routes. A use case of config/evals is edited in its file, never here."""
        try:
            states = services.experiments.states() if services.experiments is not None else {}
        except Exception:  # the buttons still show; nothing is retired that we know of
            states = {}
        out = {}
        for name in names:
            state = states.get(name) or {"status": "active", "retired_at": None, "retired_by": None}
            retired = state["status"] == "retired"
            out[name] = {
                **state,
                "retired_at": str(state["retired_at"]) if state.get("retired_at") else None,
                "can_edit": not retired
                and name in made_here
                and _may(request, "POST", "/api/usecases/{name}/settings", name),
                "edit_note": None if name in made_here else "Defined in config/evals; change it in its file",
                "can_retire": not retired
                and name not in life.protected_use_cases
                and _may(request, "POST", "/api/usecases/{name}/retire", name),
                "retire_note": "The app needs it (config/lifecycle.yaml)" if name in life.protected_use_cases else None,
            }
        return out

    def _use_case_blockers(name: str) -> Impact:
        """Why a use case cannot be retired yet: the app needs it, an agent that is not retired serves it, one of its
        prompts is not retired, or an evaluation of them runs."""
        from ..rubric import load_spec

        experiments = services.experiments
        if experiments is None:
            raise HTTPException(503, "Use cases cannot be changed here: the platform tables are not available.")
        known = experiments.all_names()
        if name not in known:
            raise HTTPException(404, f"There is no use case called {name}.")
        found = Impact()
        reasons, steps = found.blockers, found.next
        if experiments.is_retired(name):
            reasons.append("it is already retired")
            steps.append("leave it; retired use cases stay retired")
        if name in life.protected_use_cases:
            reasons.append("the app needs it (config/lifecycle.yaml retire.protected.use_cases)")
            steps.append("keep it")
        agents = (
            [e.display_name for e in _agent_entries() if not e.retired and e.use_case_id == name]
            if life.checks("use_case", "live_agent")
            else []
        )
        if agents:
            reasons.append(
                f"the agent{'' if len(agents) == 1 else 's'} {', '.join(agents)} serve{'s' if len(agents) == 1 else ''} it"
            )
            steps.append(f"retire {'that agent' if len(agents) == 1 else 'those agents'} first (Agent Registry)")
        shorts = {name} | {load_spec(s).prompt_name for s in experiments.specs_of(name)}
        prompts = [
            p
            for p in _registry_call(services.registry_service.list_prompts)
            if not p.get("error") and short(p["name"]) in shorts and not p.get("retired")
        ]
        if prompts and life.checks("use_case", "open_prompt"):
            reasons.append(
                f"its prompt{'' if len(prompts) == 1 else 's'} {', '.join(short(p['name']) for p in prompts)} "
                f"{'is' if len(prompts) == 1 else 'are'} not retired"
            )
            steps.append(f"retire its prompt{'' if len(prompts) == 1 else 's'} (Prompt Registry → the prompt → Retire)")
        if life.checks("use_case", "running_evaluation") and any(_jobs_running(p["name"]) for p in prompts):
            reasons.append("an evaluation of it is queued or running")
            steps.append("wait for it to finish or cancel it")
        return found

    @app.get("/api/usecases/{name}/impact")
    def use_case_impact(name: str):
        """What retiring the use case needs first and what becomes read-only with it."""
        found = _use_case_blockers(name)
        configs = services.eval_configs
        runtime = getattr(services, "access_runtime", None)
        if not found.blockers and configs is not None:
            org_id = (
                locate(runtime.store, "usecase", name)[0]
                if runtime is not None and runtime.store is not None
                else DEFAULT_ORG_ID
            )
            saved = configs.list(org_id, name)
            if saved:
                found.effects.append(
                    f"{count(len(saved), 'saved configuration')} can no longer run: {named(c.name for c in saved)}."
                )
            scorers = services.scorer_review.repository.list(org_id, name) if services.scorer_review is not None else []
            if scorers:
                found.effects.append(
                    f"{count(len(scorers), 'prompt scorer')} can no longer change: {named(s['name'] for s in scorers)}."
                )
        return found.as_dict()

    @app.post("/api/usecases/{name}/retire")
    def use_case_retire(name: str, request: Request):
        """Retire a use case (ADR-037): never deleted, its main row keeps SCD2 history; refused while something relies on it."""
        found, experiments = _use_case_blockers(name), services.experiments
        reasons, steps = found.blockers, found.next
        if reasons:
            log.info("use_case_retire_refused", extra={"use_case_id": name, "reasons": len(reasons)})
            raise HTTPException(
                409,
                f"The use case {name} was not retired because {'; '.join(reasons)}. Nothing was "
                f"changed. Please {', and '.join(steps)}.",
            )
        actor = _actor(request)
        experiments.retire(name, actor)
        runtime = getattr(services, "access_runtime", None)
        if runtime is not None and runtime.store is not None:
            try:
                runtime.store.retire_resource("usecase", name, actor)  # its organization row, like a prompt's
            except Exception as exc:
                log.warning(
                    "use_case_retire_not_recorded", extra={"use_case_id": name, "error_type": type(exc).__name__}
                )
        return {"name": name, "retired": True}

    @app.get("/api/usecases/{name}/dataset")
    def use_case_dataset(name: str):
        return _registry_call(lambda: services.dataset(name))

    @app.get("/api/prompts/usecases")
    def prompt_use_cases(request: Request):
        """What a prompt of each use case must use and contain, and whether it has one (X-16)."""
        scope = scope_of(request)
        found, notice = _registry_call(lambda: services.prompt_use_cases(scope.owns if scope else None))
        if scope:
            found = [
                {**u, "prompt_hidden": bool(u.get("registered")) and not scope.sees_prompt(u["prompt_name"])}
                for u in found
            ]
        return {"use_cases": found, "notice": notice}

    @app.post("/api/prompts")
    def prompt_create(body: NewPromptRequest, request: Request):
        scope = scope_of(request)
        if _use_case_retired(services, body.use_case):
            raise HTTPException(
                409, f"The use case {body.use_case} is retired; create the prompt for another use case."
            )
        if (scope and not scope.owns("usecase", body.use_case)) or not _registry_call(
            lambda: services.check_template(body.use_case, body.template)
        ):
            raise HTTPException(400, f"unknown use case {body.use_case}")
        who = _user(request)
        created = _registry_call(
            lambda: services.registry_service.create_prompt(
                body.use_case,
                body.template,
                body.change_note,
                user=who() if who else None,
                author_principal=_author(request),
            )
        )
        claim(request, "prompt", (created or {}).get("name") if isinstance(created, dict) else None, new=True)
        return created

    @app.post("/api/playground/run")
    def playground_run(body: PromptRunRequest, request: Request):
        _own_prompt(body.prompt_name, request)
        if body.model not in services.offered_models:
            raise HTTPException(400, f"unknown model: {body.model}")
        started = _registry_call(
            lambda: services.start_playground_prompt(
                requester_of(request),
                body.model,
                body.prompt_name,
                body.case_id,
                body.input,
                body.variables,
                body.version,
            )
        )
        return JSONResponse(job_started(services, started), 202)

    @app.get("/api/errors/{reference}")  # before the UI's catch-all route
    def error_details(reference: str, request: Request):
        return _error_details(access, app.state.error_details, reference, request)

    dist = settings.web_dist
    if dist.is_dir() and (dist / "index.html").exists():
        from .static_assets import CompressedAssets, built_file

        if (dist / "assets").is_dir():
            # hashed files: compressed copies when the browser accepts them, cached for a year (PF6)
            app.mount("/assets", CompressedAssets(directory=dist / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str):
            if path.startswith("api/"):
                raise HTTPException(404)
            candidate = built_file(dist, path)
            if candidate is not None and candidate.name != "index.html":
                return FileResponse(candidate)
            # index.html names the hashed bundles: revalidate it so a redeploy is picked up without a hard refresh
            return FileResponse(dist / "index.html", headers={"Cache-Control": "no-cache"})
    else:
        log.info("web_ui_not_built", extra={"web_dist": str(dist)})
    from .error_details import ErrorDetailsStore, install_request_log_capture

    install_request_log_capture(app, ErrorDetailsStore())  # wraps every middleware but the timing one (AC7)
    from .request_timing import RequestTimingMiddleware  # the trace context always (X-113), header and line by setting

    app.add_middleware(
        RequestTimingMiddleware, report=settings.request_timing
    )  # last: outermost, so it times every other middleware (PF0)

    return app


def _error_details(runtime, store, reference: str, request: Request) -> dict:
    """The actual error and log lines behind a notice, for error.details.view in the request's org (AC7).

    Checked by the policy itself, also in audit mode: details never reach anyone without the permission.
    Unknown, expired and not-yours answer the same 404, so a reference reveals nothing."""
    from ..access.model import Resource

    ctx = getattr(request.state, "access", None)
    if runtime.mode.value == "off" or ctx is None:
        raise HTTPException(404, "error details are available to signed-in administrators only")
    detail = store.get(reference) if re.fullmatch(r"[0-9a-f]{8}", reference) else None
    resource = Resource.org(detail.org_id) if detail and detail.org_id else Resource.platform()
    held = runtime.store.bindings_for(ctx.principal.principal_id)
    decision = runtime.authorizer.engine.decide(
        ctx.principal, held, "error.details.view", resource, runtime.authorizer.clock()
    )
    runtime.authorizer.audit.record(decision, resource, runtime.mode)
    if detail is None or not decision.allowed:
        raise HTTPException(404, "no error details for this reference (unknown, expired or not in your organization)")
    return detail.as_dict()
