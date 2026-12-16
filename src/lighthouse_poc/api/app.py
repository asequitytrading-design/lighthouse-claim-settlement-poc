"""lighthouse-api: the demo's HTTP layer (FastAPI) over src/lighthouse_poc (docs/demo-thin-ui.md).

Routes (all JSON under /api; chat streams Server-Sent Events):
  GET  /api/health                      workspace auth, session store, copilot state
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
  POST /api/evals/jobs | GET /api/evals/jobs[/{id}] | POST /api/evals/jobs/{id}/cancel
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
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from ..exceptions import (ConfigurationError, DatasetStoreUnavailable, PromptRegistryError, PromptVersionDeleteRefused,
                          PromptVersionNotFound)
from .org_scope import claim, locate, scope_of, short, usage_org
from .errors import CATALOG, chat_error_event, feature_disabled_error, install_error_handlers, new_reference
from .services import AppServices
from .settings import AppSettings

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
        except BaseException as exc:          # handed to the request thread below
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
    agent_id: str | None = Field(default=None, max_length=100, pattern=r"^[a-z0-9_]+$")   # None = the default agent


class PromptRunRequest(BaseModel):
    model: str = Field(min_length=1, max_length=100)
    prompt_name: str = Field(min_length=1, max_length=300)
    version: str | None = Field(default=None, max_length=20)    # None = published (@champion)
    case_id: str | None = Field(default=None, max_length=100)
    input: str | None = Field(default=None, max_length=8000)
    variables: dict[str, str] | None = None


class EvalJobRequest(BaseModel):
    prompt_name: str = Field(min_length=1, max_length=300)
    version: str = Field(min_length=1, max_length=20)
    model: str | None = Field(default=None, max_length=100)
    judges: bool = True
    limit: int | None = Field(default=None, ge=1, le=1000)
    dataset: str | None = Field(default=None, max_length=300)    # None = the use case's golden set


class NewPromptRequest(BaseModel):
    use_case: str = Field(min_length=1, max_length=100)
    template: str = Field(min_length=1, max_length=50000)
    change_note: str = Field(min_length=1, max_length=1000)


class DeleteVersionsRequest(BaseModel):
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


def _sse(events, logger: logging.Logger | None = None) -> Any:
    """Server-Sent Events; error events (and a failure mid-stream) become catalogued notices."""
    def frame(event: dict) -> str:
        return f"event: {event.get('type', 'message')}\ndata: {json.dumps(event, default=str)}\n\n"
    try:
        for event in events:
            if event.get("type") == "error":
                notice = chat_error_event(CATALOG, category=event.get("category"),
                                          text=str(event.get("message", "")))
                if logger:
                    logger.warning("chat_error_event", extra={"reference": notice["reference"],
                                                              "error_code": notice["code"],
                                                              "error_category": event.get("category")})
                event = notice
            yield frame(event)
    except Exception as exc:            # the stream has started: report in-band, log the cause
        notice = chat_error_event(CATALOG, exc=exc)
        if logger:
            logger.error("chat_stream_failed", exc_info=exc, extra={
                "reference": notice["reference"], "error_code": notice["code"],
                "error_type": type(exc).__name__})
        yield frame(notice)


def default_services(settings: AppSettings) -> AppServices:
    from ..config import load_profile
    from ..logging_config import configure_logging
    from ..notebook_support import model_service_env
    logger = configure_logging()
    for key, value in model_service_env().items():      # UNITY_GATEWAY_*_MODEL from the catalog
        os.environ.setdefault(key, value)
    from ..sessions.factory import make_store
    profile = load_profile(settings.profile)
    import mlflow                                        # Prompt Registry and evaluation runs
    if profile.tracking_uri:
        mlflow.set_tracking_uri(profile.tracking_uri)
    if profile.registry_uri:
        mlflow.set_registry_uri(profile.registry_uri)
    store, cache, effective = make_store(settings.session_store, settings.sqlite_path, logger)
    return AppServices(profile, replace(settings, session_store=effective), store, logger, cache=cache,
                       store_factory=lambda mode: make_store(mode, settings.sqlite_path, logger))


def _warn_if_schema_behind(profile, log) -> None:
    """Local Postgres: say at start that the platform schema is behind this code (CLAUDE.md: never
    start the app on code ahead of the schema), with the command that fixes it."""
    if getattr(profile, "platform", None) is None:
        return
    from ..platform.runtime import schema_gap
    gap = schema_gap(profile, log)
    if gap is not None:
        current, heads = gap
        log.error("platform_schema_behind", extra={"error_category": "config", "reason": (
            f"platform schema at {','.join(current) or 'base'}, this code needs {','.join(heads)}: sign-in and "
            "the pages that use the newer tables fail until it is upgraded; run lighthouse --profile <profile> "
            "platform db upgrade (locally: python3 scripts/setup_local.py)")})


def create_app(services: AppServices | None = None, settings: AppSettings | None = None) -> FastAPI:
    settings = settings or (services.settings if services else AppSettings.from_env())
    started_for_real = services is None          # tests inject their services: no database check
    services = services or default_services(settings)
    app = FastAPI(title="Lighthouse demo API", version="1.0")
    log = services.logger if services else logging.getLogger(__name__)
    install_error_handlers(app, log)          # every failure answers with a polite, catalogued notice
    from ..access.runtime import AccessRuntime
    from .auth import install_access
    access = getattr(services, "access_runtime", None) or AccessRuntime.build(
        services.profile, getattr(services, "platform_sql", None), log, getattr(services, "host", None))
    services.access_runtime = access
    if started_for_real:
        _warn_if_schema_behind(services.profile, log)
    install_access(app, access, log)          # sessions, CSRF, /auth and /api/me (ADR-028)
    from .experiments import experiments_of_use_cases, install_experiments
    install_experiments(app, services, access)   # use cases = MLflow experiments (ADR-030, US2)
    from .scorers import install_scorers
    install_scorers(app, services, access)       # custom scorers and new use cases (ADR-030, US4)
    from .scorer_library import install_scorer_library
    install_scorer_library(app, services)     # the Scorers page (X-27)
    from .configurations import install_configurations
    install_configurations(app, services, access)   # evaluation configurations (US5)
    from .access_admin import install_access_admin
    install_access_admin(app, access)         # organizations, members, group mappings, audit (AC6)
    features = settings.features

    @app.middleware("http")
    async def feature_gate(request, call_next):
        """A switched-off feature's routes answer with a catalogued notice (ADR-027)."""
        off = features.blocks(request.url.path)
        if off is not None:
            from fastapi.responses import JSONResponse
            return JSONResponse(feature_disabled_error(off, new_reference()).body(), status_code=404)
        return await call_next(request)

    @app.get("/api/health")
    def health():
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
        return StreamingResponse(_sse(services.chat(request.message, request.model, request.session_id, request.agent_id,
                                                    owner=_owner(http), viewer=_viewer(http)), log),
                                 media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.get("/api/sessions")
    def sessions(request: Request, agent: str | None = Query(default=None, max_length=100, pattern=r"^[a-z0-9_]+$")):
        """Conversations, newest first; ?agent=<agent_id> lists one agent's conversations. Signed in:
        only the person's own (and their organization's from before sign-in)."""
        principal_id, org_id = _viewer(request)
        listed = services.store.list(agent_id=agent, principal_id=principal_id, org_id=org_id)
        return {"sessions": [{"session_id": s.session_id, "title": s.title, "updated_at": s.updated_at,
                              "model": s.model, "agent_id": s.agent_id} for s in listed]}

    def _own_session(request: Request, session_id: str):
        found = services.store.get(session_id)
        if found is None or not found.visible_to(*_viewer(request)):
            raise HTTPException(404, "session not found")          # someone else's: not found, never "forbidden"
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
        return {"session_id": found.session_id, "title": found.title, "model": found.model,
                "agent_id": found.agent_id, "messages": [m.__dict__ for m in found.messages]}

    @app.delete("/api/sessions/{session_id}")
    def delete_session(session_id: str, request: Request):
        _own_session(request, session_id)
        services.store.delete(session_id)
        return {"deleted": session_id}

    @app.post("/api/playground")
    def playground(request: PlaygroundRequest):
        unknown = [m for m in request.models if m not in services.profile.models]
        if unknown:
            raise HTTPException(400, f"unknown models: {unknown}")
        return {"results": services.playground(request.models, request.prompt, request.system)}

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
    def recent_traces(refresh: bool = False):
        return services.traces.recent(refresh=refresh)

    @app.get("/api/evals/runs")
    def eval_runs(request: Request, limit: int = 20, offset: int | None = None, prompt: list[str] = Query(default=[]),
                  version: list[str] = Query(default=[]), model: list[str] = Query(default=[]),
                  verdict: list[str] = Query(default=[])):
        """Without offset: the latest runs (legacy list). With offset: one page of the runs table,
        filters applied before paging, plus total and filter facets (R14). With access enforced,
        only runs of the active organization's prompts (the org filter is applied before paging)."""
        scope = scope_of(request)
        if scope is not None:
            mine = sorted({short(p["name"]) for p in scope.keep(
                "prompt", _registry_call(services.registry_service.list_prompts))})
            asked = [p for p in prompt if short(p) in mine] if prompt else mine
            if not asked:
                return {"runs": [], "total": 0, "facets": {"prompt": [], "version": [], "model": [], "verdict": []}}
            if offset is None and not (prompt or version or model or verdict):
                return {"runs": scope.keep("prompt", services.eval_runs(limit), key="prompt_name")}
            prompt = asked
        if offset is None and not (prompt or version or model or verdict):
            return {"runs": services.eval_runs(limit)}
        try:
            return services.eval_runs_page(limit, offset or 0, prompt, version, model, verdict)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/api/evals/runs/{run_id}")
    def eval_run(run_id: str, request: Request):
        try:
            found = services.eval_run(run_id)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        scope = scope_of(request)
        if not found or (scope and not scope.owns("prompt", found["run"]["prompt_name"])):
            raise HTTPException(404, "run not found")
        return found

    @app.get("/api/evals/runs/{run_id}/traces")
    def eval_run_traces(run_id: str, request: Request):
        try:
            if scope_of(request):
                eval_run(run_id, request)                    # 404 for another organization's run
            return services.evaluations.run_traces(run_id)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/api/dashboard")
    def dashboard(request: Request, page: str = "overview", days: int | None = 7, start: str | None = None,
                  end: str | None = None, org_id: str | None = None,
                  model_key: list[str] = Query(default=[]), use_case_id: list[str] = Query(default=[]),
                  activity: list[str] = Query(default=[]), purpose: list[str] = Query(default=[]),
                  status: list[str] = Query(default=[])):
        filters = {"model_key": model_key, "use_case_id": use_case_id, "activity": activity,
                   "purpose": purpose, "status": status}
        try:
            return services.dashboard(page, days, start, end, filters, usage_org(request, org_id))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/api/dashboard/calls")
    def dashboard_calls(request: Request, days: int | None = 7, start: str | None = None, end: str | None = None,
                        limit: int = 10, offset: int = 0, org_id: str | None = None,
                        model_key: list[str] = Query(default=[]), use_case_id: list[str] = Query(default=[]),
                        activity: list[str] = Query(default=[]), purpose: list[str] = Query(default=[]),
                        status: list[str] = Query(default=[])):
        filters = {"model_key": model_key, "use_case_id": use_case_id, "activity": activity,
                   "purpose": purpose, "status": status}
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
            raise                                  # catalogued notice (datasets_unavailable), not raw text
        except ConfigurationError as exc:
            raise HTTPException(400, str(exc)) from exc
        except PromptRegistryError as exc:
            log.warning("prompt_registry_call_failed", extra={"error_type": type(exc).__name__})
            raise HTTPException(502, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    def _prompt_buttons(request: Request, names: list[str]) -> dict[str, tuple[bool, bool]]:
        """(edit, delete) per prompt for the signed-in person: the same rules as the routes, with the prompt
        ownership map and the person's bindings read once. Without sign-in every button shows, as before."""
        from ..access.model import DEFAULT_ORG_ID, Resource
        from .org_scope import short_map
        from .permissions import ROUTES
        ctx = getattr(request.state, "access", None)
        runtime = getattr(services, "access_runtime", None)
        if ctx is None or runtime is None or runtime.store is None:
            return {n: (True, True, True) for n in names}
        owners, orgs = short_map(runtime.store, "prompt"), {}
        edit_perm = ROUTES[("POST", "/api/prompts/{name}/versions")].permission
        delete_perm = ROUTES[("POST", "/api/prompts/{name}/versions/delete")].permission
        drop_perm = ROUTES[("DELETE", "/api/prompts/{name}")].permission
        checks = []
        for name in names:
            org_id, owner = owners.get(short(name), (DEFAULT_ORG_ID, None))
            if org_id not in orgs:
                orgs[org_id] = runtime.store.get_org(org_id)
            resource = Resource("prompt", name, org_id=org_id, owner_id=owner,
                                org_active=orgs[org_id].active if orgs[org_id] else True)
            checks += [(edit_perm, resource), (delete_perm, resource), (drop_perm, resource)]
        allowed = runtime.authorizer.allows_many(ctx.principal, checks)
        return {name: tuple(allowed[3 * i:3 * i + 3]) for i, name in enumerate(names)}

    def _creators(request: Request, names: list[str]) -> dict[str, str | None]:
        """Who created each prompt: its owner in the organization (the person who created it in the app), else
        the name recorded on its first version, else None (made by a script or before sign-in existed)."""
        from .org_scope import short_map
        runtime = getattr(services, "access_runtime", None)
        owners = short_map(runtime.store, "prompt") if runtime is not None and runtime.store is not None else {}
        people: dict[str, str | None] = {}
        found = {}
        for name in names:
            owner = owners.get(short(name), (None, None))[1]
            if owner and owner not in people:
                try:
                    p = runtime.store.get_principal(owner)
                    people[owner] = (p.display_name or p.email) if p else None
                except Exception:                    # a name is a help; the list still shows
                    people[owner] = None
            try:
                found[name] = (people.get(owner) if owner else None) or services.registry_service.created_by(name)
            except Exception:
                found[name] = None
        return found

    @app.get("/api/prompts")
    def prompts(request: Request):
        listed = _registry_call(services.registry_service.list_prompts)
        scope = scope_of(request)
        listed = scope.keep("prompt", listed) if scope else listed
        names = [p["name"] for p in listed if not p.get("error")]
        buttons, creators = _prompt_buttons(request, names), _creators(request, names)
        return {"prompts": [p if p.get("error") else
                            {**p, "can_edit": buttons[p["name"]][0], "can_delete": buttons[p["name"]][1],
                             "can_delete_prompt": buttons[p["name"]][2], "created_by": creators[p["name"]]}
                            for p in listed]}

    # Agents, Models and AI Gateway pages (spec-workspace-v2 A5): configuration only, no outside calls
    @app.get("/api/agents")
    def agents(request: Request):
        from .platform_view import agents_view
        services.refresh_config(background=True)
        entries, registry = services.agent_registry.entries()
        scope = scope_of(request)
        if scope is not None:                                 # enforced: the active organization's agents
            entries = [e for e in entries if e.visible_in(scope.org_id)]
        return {"agents": agents_view(services.profile, services.config, services.registry_service.champion, entries),
                "registry": registry}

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
        if scope is not None:                                 # enforced: the active organization's agents
            entries = [e for e in entries if e.visible_in(scope.org_id)]
        return {"agents": marketplace_view(services.profile, services.config, entries), "registry": registry,
                "shared_prompts": shared_prompts(entries),
                "prompt_lookup_timeout_s": services.settings.prompt_lookup_timeout_s}

    @app.get("/api/agents/marketplace/{agent_id}/prompt")
    def agents_marketplace_prompt(request: Request,
                                  agent_id: str = PathParam(max_length=100, pattern=r"^[a-z0-9_]+$")):
        """The agent's prompt (version its alias points to, template). Waits at most
        LIGHTHOUSE_PROMPT_LOOKUP_TIMEOUT seconds: MLflow keeps retrying a server that is down."""
        from .platform_view import prompt_view, resolve_prompt
        entry = services.agent_registry.get(agent_id)
        scope = scope_of(request)
        if entry is not None and scope is not None and not entry.visible_in(scope.org_id):
            entry = None                                      # another organization's agent: same answer as unknown
        if entry is None:
            raise HTTPException(404, f"agent {agent_id} is not registered")
        if entry.version is None:
            return {"agent_id": agent_id, "prompt": None, "error": None}
        name = resolve_prompt(services.profile, entry.version.prompt_name)
        alias = entry.version.prompt_alias
        timeout = services.settings.prompt_lookup_timeout_s
        try:
            prompt = _within(timeout, prompt_view, name, alias, services.registry_service.versions)
            return {"agent_id": agent_id, "prompt": prompt, "error": None}
        except LookupTimeout:
            log.warning("marketplace_prompt_timeout", extra={"agent_id": agent_id, "timeout_s": timeout})
            error = {"code": "prompt_registry_slow", "detail": f"The Prompt Registry did not answer within {timeout:g} s."}
        except Exception as exc:                   # registry unreachable, prompt not found, no access
            log.warning("marketplace_prompt_unavailable", extra={"agent_id": agent_id, "error_type": type(exc).__name__})
            error = {"code": "prompt_registry_unavailable", "detail": f"The Prompt Registry could not be read ({type(exc).__name__})."}
        return {"agent_id": agent_id, "prompt": {"name": name, "alias": alias}, "error": error}

    # create / edit / delete agents (same feature; rules in platform/agent_admin.py)
    from .marketplace_admin import install_marketplace_admin
    install_marketplace_admin(app, services, log,
                              within=lambda fn: _within(services.settings.prompt_lookup_timeout_s, fn))

    @app.get("/api/platform/models")
    def platform_models():
        from .platform_view import models_view
        services.refresh_config(background=True)
        return {"models": models_view(services.profile, services.config)}

    @app.get("/api/platform/gateway")
    def platform_gateway():
        from .platform_view import gateway_view
        return gateway_view(services.profile)

    # Doctor page: access you have and lack, differences from config/workspace.yaml, what to ask for.
    # Read-only on the workspace; the checks run as the account this app is signed in with.
    @app.get("/api/platform/doctor")
    def platform_doctor():
        return services.doctor_state()

    @app.post("/api/platform/doctor/run")
    def platform_doctor_run():
        return services.run_doctor()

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
        for key, permission in (("pending", "prompt.version.approve"), ("approved", "prompt.version.publish")):
            for entry in queue.get(key) or []:
                author = entry.get("author_principal_id")
                entry["yours"] = bool(me and author == me)
                if ctx is None or runtime is None or runtime.store is None:
                    entry["can_decide"] = True
                    continue
                org_id, owner = locate(runtime.store, "prompt", entry["name"])
                resource = store_version_resource(runtime.store, entry["name"], entry["version"],
                                                  {AUTHOR_TAG: author} if author else {}, org_id, owner)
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
        return runtime.authorizer.allows(ctx.principal, rule.permission, resource_for(runtime, ctx, rule, {"name": name}))

    @app.get("/api/prompts/{name}/versions")
    def prompt_versions(name: str, request: Request):
        return {"name": name, "versions": _registry_call(lambda: services.registry_service.versions(name)),
                "eval_runs": _registry_call(lambda: services.evaluations.runs_for_version(name, None)),
                "deleted_versions": _registry_call(lambda: services.registry_service.deleted_versions(name)),
                "created_by": _creators(request, [name])[name],
                "used_by_agents": _agents_using(name),
                "can_edit": _may(request, "POST", "/api/prompts/{name}/versions", name),
                "can_delete": _may(request, "POST", "/api/prompts/{name}/versions/delete", name),
                "can_delete_prompt": _may(request, "DELETE", "/api/prompts/{name}", name)}

    def _jobs_running(prompt: str, number: str | None = None) -> bool:
        from .jobs import QUEUED, RUNNING
        return any(j.prompt_name == prompt and (number is None or str(j.version) == number) and j.status in (QUEUED, RUNNING)
                   for j in list(services.eval_jobs.jobs.values()))

    def _refused(fn):
        try:
            return _registry_call(fn)
        except PromptVersionNotFound as exc:
            raise HTTPException(404, "That prompt or version was not found; it may have been deleted already. "
                                     "Please reload the page.") from exc
        except PromptVersionDeleteRefused as exc:
            raise HTTPException(409, str(exc)) from exc

    def _agents_using(prompt: str) -> list[str]:
        """Agents whose current version runs this prompt, read uncached: an agent must be given another prompt
        (or deleted) before the prompt can be deleted. Unreadable registry: one line saying so, never empty."""
        from ..platform.agent_registry import DEFAULT_AGENT, AgentRegistry
        try:
            queries = services.queries
        except ConfigurationError:                  # no platform tables: only the built-in default agent exists
            entries, info = [DEFAULT_AGENT], {"source": "built-in"}
        else:
            entries, info = AgentRegistry(services.platform_sql()[0], queries, services.logger).entries()
        if info.get("source") != "registry" and str(info.get("detail", "")).startswith("The agent registry could not be read"):
            return ["the agent registry could not be read to check"]
        return [e.display_name for e in entries if short(e.version.prompt_name) == short(prompt)]

    @app.post("/api/prompts/{name}/versions/delete")
    def prompt_versions_delete(name: str, body: DeleteVersionsRequest, request: Request):
        """Delete the chosen versions (not every one: that is deleting the prompt). History stays."""
        who, configs = _user(request), services.eval_configs
        return _refused(lambda: services.registry_service.delete_versions(
            name, body.versions, user=who() if who else None,
            pinned_by=configs.pinning if configs is not None else (lambda prompt, number: []), running=_jobs_running))

    @app.delete("/api/prompts/{name}")
    def prompt_delete(name: str, request: Request):
        """Delete the whole prompt, also its only or published version, unless the app, an agent, a saved
        configuration or a running evaluation needs it. History stays; the name can be used again."""
        from .services import STUDIO_DATASET_PROMPT, STUDIO_SCORER_PROMPT
        who, configs = _user(request), services.eval_configs

        def protected(prompt: str) -> str | None:
            if short(prompt) == short(services.profile.prompt_name or ""):
                return "it is the app's own prompt (the default agent and the command line load it)"
            if short(prompt) in (STUDIO_SCORER_PROMPT, STUDIO_DATASET_PROMPT):
                return "the use case studio needs it"
            return None

        result = _refused(lambda: services.registry_service.delete_prompt(
            name, user=who() if who else None, protected=protected, agents_using=_agents_using,
            configs_using=configs.using if configs is not None else (lambda prompt: []),
            running=lambda prompt: _jobs_running(prompt)))
        services.prompt_published()                     # the copilot reloads prompts on its next turn
        return result

    @app.get("/api/prompts/{name}/versions/{version}")
    def prompt_version(name: str, version: str):
        return _registry_call(lambda: services.registry_service.version_detail(name, version))

    @app.post("/api/prompts/{name}/versions/{version}/review")
    def prompt_review(name: str, version: str, body: ReviewRequest):
        return _registry_call(lambda: services.registry_service.review(name, version, body.run_id, body.decision))

    @app.post("/api/prompts/{name}/versions/{version}/decision")
    def prompt_decision(name: str, version: str, body: DecisionRequest, request: Request):
        principals = _separation_of_duties(request, name, version, body.decision, body.publish)
        result = _registry_call(lambda: services.registry_service.decide(
            name, version, body.run_id, body.decision, body.reviewer, body.rationale, body.publish,
            user=_user(request), principals=principals))
        if not result.get("recorded"):
            raise HTTPException(409, result)
        if result.get("published"):
            services.prompt_published()
        return result

    @app.post("/api/prompts/{name}/versions/{version}/publish")
    def prompt_publish(name: str, version: str, request: Request):
        _separation_of_duties(request, name, version, "approved", publish=True, approve=False)
        result = _registry_call(lambda: services.registry_service.publish(name, version, user=_user(request)))
        services.prompt_published()
        return result

    def _separation_of_duties(request: Request, name: str, version: str, decision: str, publish: bool,
                              approve: bool = True) -> dict | None:
        """The version's author approves or publishes it only where the organization allows
        self-approval (ADR-028 rule 2 AC8, ADR-029 AC13). Returns the org, author and reviewer principal
        IDs and whether it is a self-approval, for the release decision (None: nobody signed in)."""
        from ..access.sod import decision_principals, require_decision, store_version_resource
        ctx = getattr(request.state, "access", None)
        runtime = getattr(services, "access_runtime", None)
        if ctx is None or runtime is None or runtime.store is None:
            return None
        org_id, owner = locate(runtime.store, "prompt", name)
        tags = _registry_call(lambda: services.registry_service.version_tags(name, version))
        resource = store_version_resource(runtime.store, name, version, tags, org_id, owner)
        if approve:
            require_decision(runtime.authorizer, ctx.principal, decision, resource, publish=publish)
        else:
            runtime.authorizer.require(ctx.principal, "prompt.version.publish", resource)
        return decision_principals(resource, ctx.principal.principal_id, decision)

    def _author(request: Request) -> str | None:
        ctx = getattr(request.state, "access", None)
        return ctx.principal.principal_id if ctx is not None else None

    def _own_prompt(name: str | None, request: Request) -> None:
        """A prompt named in a query or body: one of another organization does not exist."""
        scope = scope_of(request)
        if name and scope and not scope.owns("prompt", name):
            raise HTTPException(404, "prompt not found")

    @app.post("/api/prompts/{name}/versions")
    def prompt_register(name: str, body: RegisterRequest, request: Request):
        _registry_call(lambda: services.check_template(name.rsplit(".", 1)[-1], body.template))
        who = _user(request)
        return _registry_call(lambda: services.registry_service.register(
            name, body.template, body.change_note, body.base_version, user=who() if who else None,
            author_principal=_author(request)))

    @app.get("/api/evals/options")
    def eval_options(request: Request, prompt_name: str | None = None):
        _own_prompt(prompt_name, request)
        return services.eval_options(prompt_name)

    @app.post("/api/evals/jobs")
    def eval_job_start(body: EvalJobRequest, request: Request):
        _own_prompt(body.prompt_name, request)
        if body.model and body.model not in services.profile.models:
            raise HTTPException(400, f"unknown model: {body.model}")
        if not services.eval_options(body.prompt_name)["spec"]["available"]:
            raise HTTPException(400, f"no evaluation spec for {body.prompt_name}")
        if not body.dataset:     # default: the owned golden set (pinned by digest on the run)
            body.dataset = services.default_dataset(body.prompt_name.rsplit(".", 1)[-1])
        if body.dataset:
            use_case = short(body.prompt_name)
            found = _registry_call(lambda: services.dataset_use_case(body.dataset))
            if found is None or found["name"] != use_case:
                raise HTTPException(400, f"dataset must be one of {use_case}'s datasets")
        check = _registry_call(lambda: services.eval_check(body.prompt_name, body.version, body.dataset))
        if not check["ok"]:
            raise HTTPException(400, "The dataset does not fit this prompt version: " + "; ".join(check["errors"]))
        who = _user(request)
        try:
            job = services.eval_jobs.submit(body.prompt_name, body.version, body.model, body.judges,
                                            body.limit, who() if who else None, body.dataset)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return job.as_dict(with_log=True)

    @app.get("/api/evals/check")
    def eval_check(request: Request, prompt_name: str, version: str | None = None, dataset: str | None = None):
        _own_prompt(prompt_name, request)
        return _registry_call(lambda: services.eval_check(prompt_name, version, dataset))

    @app.get("/api/evals/jobs")
    def eval_jobs(request: Request, limit: int = 20):
        scope = scope_of(request)
        jobs = services.eval_jobs.list(None if scope else limit)
        return {"jobs": scope.keep("prompt", jobs, "prompt_name")[:limit] if scope else jobs}

    def _own_job(job_id: str, request: Request):
        """The job, when its prompt belongs to the active organization (others do not exist for it)."""
        job, scope = services.eval_jobs.jobs.get(job_id), scope_of(request)
        return None if job is None or (scope and not scope.owns("prompt", job.prompt_name)) else job

    @app.get("/api/evals/jobs/{job_id}")
    def eval_job(job_id: str, request: Request):
        job = _own_job(job_id, request)
        if job is None:
            raise HTTPException(404, "job not found (jobs are kept in memory until the app restarts)")
        return job.as_dict(with_log=True)

    @app.post("/api/evals/jobs/{job_id}/cancel")
    def eval_job_cancel(job_id: str, request: Request):
        if _own_job(job_id, request) is None:
            raise HTTPException(404, "job not found")
        return services.eval_jobs.cancel(job_id).as_dict(with_log=True)

    from .dataset_routes import install_datasets
    install_datasets(app, services, _registry_call, _user)   # versioned evaluation datasets (US6)
    from .studio import install_studio
    install_studio(app, services, access, _registry_call)    # drafts scorers and golden records for review (US7, US8)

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
        return {"cases": [{"case_id": c["case_id"], "label": c.get("label") or (c.get("product_segment") or "").replace("_", " "),
                           "inputs": c.get("inputs")} for c in cases]}

    @app.get("/api/usecases")
    def use_cases(request: Request):
        listed = _registry_call(services.use_cases)
        scope = scope_of(request)
        return {"use_cases": scope.keep("usecase", listed) if scope else listed,
                **experiments_of_use_cases(services, access, request, scope)}

    @app.get("/api/usecases/{name}/dataset")
    def use_case_dataset(name: str):
        return _registry_call(lambda: services.dataset(name))

    @app.get("/api/prompts/usecases")
    def prompt_use_cases(request: Request):
        """What a prompt of each use case must use and contain, and whether it has one (X-16)."""
        scope = scope_of(request)
        found, notice = _registry_call(lambda: services.prompt_use_cases(scope.owns if scope else None))
        return {"use_cases": found, "notice": notice}

    @app.post("/api/prompts")
    def prompt_create(body: NewPromptRequest, request: Request):
        scope = scope_of(request)
        if (scope and not scope.owns("usecase", body.use_case)) or \
                not _registry_call(lambda: services.check_template(body.use_case, body.template)):
            raise HTTPException(400, f"unknown use case {body.use_case}")
        who = _user(request)
        created = _registry_call(lambda: services.registry_service.create_prompt(
            body.use_case, body.template, body.change_note, user=who() if who else None,
            author_principal=_author(request)))
        claim(request, "prompt", (created or {}).get("name") if isinstance(created, dict) else None, new=True)
        return created

    @app.post("/api/playground/run")
    def playground_run(body: PromptRunRequest, request: Request):
        _own_prompt(body.prompt_name, request)
        if body.model not in services.profile.models:
            raise HTTPException(400, f"unknown model: {body.model}")
        return _registry_call(lambda: services.playground_prompt(body.model, body.prompt_name, body.case_id,
                                                                 body.input, body.variables, body.version))

    @app.get("/api/errors/{reference}")      # before the UI's catch-all route
    def error_details(reference: str, request: Request):
        return _error_details(access, app.state.error_details, reference, request)

    dist = settings.web_dist
    if dist.is_dir() and (dist / "index.html").exists():
        if (dist / "assets").is_dir():
            app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str):
            if path.startswith("api/"):
                raise HTTPException(404)
            candidate = dist / path
            if path and candidate.is_file() and candidate.name != "index.html":
                return FileResponse(candidate)
            # index.html names the hashed bundles: revalidate it so a redeploy is picked up without a hard refresh
            return FileResponse(dist / "index.html", headers={"Cache-Control": "no-cache"})
    else:
        log.info("web_ui_not_built", extra={"web_dist": str(dist)})
    from .error_details import ErrorDetailsStore, install_request_log_capture
    install_request_log_capture(app, ErrorDetailsStore())   # last: wraps every middleware (AC7)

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
    decision = runtime.authorizer.engine.decide(ctx.principal, held, "error.details.view", resource,
                                                runtime.authorizer.clock())
    runtime.authorizer.audit.record(decision, resource, runtime.mode)
    if detail is None or not decision.allowed:
        raise HTTPException(404, "no error details for this reference (unknown, expired or not in your organization)")
    return detail.as_dict()
