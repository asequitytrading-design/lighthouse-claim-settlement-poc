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

import os
import re
import threading
from dataclasses import replace

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from ..retirement import use_case_retired
from .errors import feature_disabled_error, install_error_handlers, new_reference
from .services import AppServices
from .settings import AppSettings
from .system_routes import install_system
from .use_case_routes import install_use_cases
from .chat_routes import install_chat
from .prompt_routes import install_prompts
from .route_helpers import route_helpers
from ..logging_config import get_logger

# Prompt Registry lookups of the Agent Registry Marketplace run on daemon threads: one that outlives its
# time limit (MLflow retries a server that is down) neither holds the request nor delays the app's shutdown,
# and at most _LOOKUP_SLOTS run at once, so a stopped registry cannot pile them up.
_LOOKUP_SLOTS = threading.BoundedSemaphore(8)


class LookupTimeout(Exception):
    """A Prompt Registry lookup did not finish in time (or too many are still waiting)."""


class ReviewRequest(BaseModel):
    run_id: str = Field(min_length=1, max_length=64)
    decision: str = "approved"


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


def _install_retired_read_only(app: FastAPI, services, life) -> None:
    @app.middleware("http")
    async def retired_use_cases_are_read_only(request: Request, call_next):
        """Nothing under a retired use case changes any more (ADR-037): its scorers, datasets, settings,
        configurations and studio. Reading stays possible."""
        match = re.match(r"^/api/usecases/([^/]+)/(?!retire$)", request.url.path)
        if request.method != "GET" and match and life.freeze_retired_use_cases:
            name = match.group(1)
            if await run_in_threadpool(
                use_case_retired, lambda: services.experiments, name
            ):  # reads tables: never on the event loop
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
    install_access(
        app, access, log, shell=services.status.shell
    )  # sessions, CSRF, /auth, /api/me, /api/bootstrap (ADR-028)
    from .experiments import install_experiments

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
    web = route_helpers(app, services, log, access, life)
    web.app, web.services, web.settings, web.log, web.life, web.access = app, services, settings, log, life, access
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

    install_prompts(web)
    install_chat(web)
    install_use_cases(web)
    install_system(web)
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
