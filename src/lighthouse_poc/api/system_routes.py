"""Health, usage, dashboard, agent and platform routes (X-123, moved from ``create_app``)."""

from __future__ import annotations
import re
import threading
from fastapi import HTTPException, Query, Request
from fastapi import Path as PathParam
from fastapi.responses import JSONResponse
from .job_routes import requester_of
from .org_scope import scope_of, short, usage_org


# Prompt Registry lookups of the Agent Registry Marketplace run on daemon threads: one that outlives its
# time limit (MLflow retries a server that is down) neither holds the request nor delays the app's shutdown,
# and at most _LOOKUP_SLOTS run at once, so a stopped registry cannot pile them up.
_LOOKUP_SLOTS = threading.BoundedSemaphore(8)


class LookupTimeout(Exception):
    """A Prompt Registry lookup did not finish in time (or too many are still waiting)."""


def _within(timeout: float, fn, *args):
    """fn(*args) on a daemon thread; its result, its exception, or LookupTimeout after ``timeout`` seconds."""
    slots = _LOOKUP_SLOTS  # the thread gives back the slot it took, whatever the module holds by then
    if not slots.acquire(blocking=False):
        raise LookupTimeout("busy")
    outcome: dict = {}

    def run():
        try:
            outcome["value"] = fn(*args)
        except BaseException as exc:  # handed to the request thread below
            outcome["error"] = exc
        finally:
            slots.release()

    worker = threading.Thread(target=run, name="prompt-lookup", daemon=True)
    worker.start()
    worker.join(timeout)
    if worker.is_alive():
        raise LookupTimeout("timeout")
    if "error" in outcome:
        raise outcome["error"]
    return outcome["value"]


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


def install_system(web):
    _case_count = web._case_count
    _registry_call = web._registry_call
    access = web.access
    app = web.app
    life = web.life
    log = web.log
    services = web.services

    @app.get("/api/health")
    def health():
        """Liveness (PF4): answers from memory; no configuration refresh, credential or database."""
        return services.status.liveness()

    @app.get("/api/health/deep")
    def health_deep():
        """The full check: live settings read again, model connection, conversation store (Doctor, setup, the UI's
        status once the shell shows)."""
        services.live_config.refresh_config()
        return services.status.health()

    @app.post("/api/warmup")
    def warmup():
        return services.status.warmup()

    @app.get("/api/models")
    def models():
        services.live_config.refresh_config(background=True)
        return {"models": services.models()}

    @app.get("/api/usage/summary")
    def usage_summary(request: Request, hours: int = 24, use_case: str | None = None, org_id: str | None = None):
        try:
            return services.dashboards.usage_summary(hours, use_case, usage_org(request, org_id))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/api/cache")
    def cache_stats():
        return services.status.cache_stats()

    @app.delete("/api/cache")
    def cache_clear():
        return services.status.cache_clear()

    @app.get("/api/usage/recent")
    def usage_recent(request: Request, limit: int = 50, org_id: str | None = None):
        try:
            return {"calls": services.dashboards.usage_recent(limit, usage_org(request, org_id))}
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
                return {"runs": scope.keep("prompt", services.dashboards.eval_runs(limit), key="prompt_name")}
            prompt = asked
        if offset is None and not (prompt or version or model or verdict):
            return {"runs": services.dashboards.eval_runs(limit)}
        try:
            page = services.dashboards.eval_runs_page(limit, offset or 0, prompt, version, model, verdict)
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
            found = services.dashboards.eval_run(run_id)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        scope = scope_of(request)
        if not found or (scope and not scope.sees_prompt(found["run"]["prompt_name"])):
            raise HTTPException(404, "run not found")
        return found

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
            return services.dashboards.dashboard(page, days, start, end, filters, usage_org(request, org_id))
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
            return services.dashboards.dashboard_calls(
                days, start, end, filters, limit, offset, usage_org(request, org_id)
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    # Agents, Models and AI Gateway pages (spec-workspace-v2 A5): configuration only, no outside calls
    @app.get("/api/agents")
    def agents(request: Request):
        from .platform_view import agents_view

        services.live_config.refresh_config(background=True)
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

        services.live_config.refresh_config(background=True)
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
    from .model_register import install_model_register

    install_model_register(app, services, log)  # which models may be used (MM8)
    from .model_council import install_model_council

    install_model_council(app, services, log)  # the model council's decisions (MM11)
    from .model_assessments import install_model_assessments

    install_model_assessments(app, services, log)  # parameters and assessments of models (MM10)

    from .model_upgrades import install_model_upgrades

    install_model_upgrades(app, services, log)  # replace a model, evaluated side by side (MM3)

    from .model_dependents import install_model_dependents

    install_model_dependents(app, services, log)  # who depends on a model (MM2)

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

        return services.status.doctor_state(requester_of(request))

    @app.post("/api/platform/doctor/run")
    def platform_doctor_run(request: Request):

        from .job_routes import requester_of

        status, body = services.status.run_doctor(requester_of(request))
        return JSONResponse(body, status_code=status)

    @app.get("/api/cli/context")
    def cli_context():
        return services.cli_context()

    @app.get("/api/errors/{reference}")  # before the UI's catch-all route
    def error_details(reference: str, request: Request):
        return _error_details(access, app.state.error_details, reference, request)
