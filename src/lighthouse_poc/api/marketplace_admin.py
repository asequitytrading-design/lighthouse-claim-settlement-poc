"""Agent Registry Marketplace: create, edit and retire agents (feature agent_marketplace).

  GET    /api/agents/marketplace/options      the form's choices (configuration, catalog, Prompt Registry)
  POST   /api/agents/marketplace              create an agent (agent.create in the active organization)
  PUT    /api/agents/marketplace/{agent_id}   change an agent / register a new version (agent.edit)
  POST   /api/agents/marketplace/{agent_id}/retire   retire an agent: never deleted, kept as SCD2 history (agent.edit)

The rules live in :mod:`lighthouse_poc.platform.agent_admin`; this module collects what a request is
checked against and enforces access: the owner team is the signed-in person's active organization, an
agent of another organization answers like an unknown one, and edit / retire check ``agent.edit`` on
the agent itself (developers hold it for their own agents only).
"""

from __future__ import annotations

import logging

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi import Path as PathParam

from ..access.model import DEFAULT_ORG_ID, Resource
from ..exceptions import LighthouseError
from ..impact import Impact
from ..platform.agent_admin import (
    AgentChangeRefused,
    AgentFormInvalid,
    AgentWriter,
    FormContext,
    PUBLISHED_ALIAS,
    agent_from_form,
    eval_spec_choices,
    model_choices,
    new_agent_id,
    plan_update,
    refuse_retire,
    refuse_retired_edit,
    with_owner,
)
from ..platform.agent_options import agent_options
from ..platform.agent_registry import BACKEND_KINDS, REQUIRED_FEATURES, RUNTIMES, marketplace_agents
from .org_scope import scope_of

APP_ACTOR = "lighthouse-app"  # created_by when nobody is signed in (access control off)
AGENT_PATH = PathParam(max_length=100, pattern=r"^[a-z0-9_]+$")


def install_marketplace_admin(app: FastAPI, services, log: logging.Logger, within=None) -> None:
    """``within(fn)`` runs a Prompt Registry call with the app's lookup time limit (a stopped MLflow
    must not hold the form)."""
    within = within or (lambda fn: fn())

    def signed_in(request: Request):
        return getattr(request.state, "access", None)

    def authorize(request: Request, permission: str, entry) -> None:
        """agent.edit on the agent itself (its organization and owner); nothing to check without a person."""
        runtime, ctx = getattr(request.state, "access_runtime", None), signed_in(request)
        if runtime is None or ctx is None:
            return
        runtime.authorizer.require(
            ctx.principal,
            permission,
            Resource("agent", entry.agent_id, org_id=entry.org_id or DEFAULT_ORG_ID, owner_id=entry.owner_principal_id),
        )

    def visible(request: Request):
        entries, registry = services.agent_registry.entries()
        if registry.get("source") != "registry":
            raise HTTPException(
                503,
                "The agent registry tables cannot be read, so agents cannot be changed right now. "
                "Nothing was changed. Please try again later, or ask an administrator to apply "
                "the platform migrations.",
            )
        scope = scope_of(request)
        return [e for e in entries if scope is None or e.visible_in(scope.org_id)], entries

    def find(request: Request, agent_id: str):
        mine, _ = visible(request)
        entry = next((e for e in mine if e.agent_id == agent_id), None)
        if entry is None:
            raise HTTPException(404, f"agent {agent_id} is not registered")
        return entry

    def owner_team(request: Request) -> str | None:
        ctx = signed_in(request)
        return ctx.active_org.name if ctx is not None and ctx.active_org is not None else None

    def prompts() -> tuple[list[dict], str | None]:
        try:
            listed = within(services.registry_service.list_prompts)
        except Exception as exc:  # unreachable, slow (time limit), no access
            log.warning("marketplace_prompts_unavailable", extra={"error_type": type(exc).__name__})
            return [], "The Prompt Registry could not be read, so prompts cannot be listed right now."
        return [p for p in listed if not p.get("error")], None

    def form_context(all_entries, prompt_names: list[str] | None) -> FormContext:
        return FormContext(
            options=agent_options(),
            app_models=frozenset(m["key"] for m in model_choices("app", services.profile)),
            judge_models=frozenset(m["key"] for m in model_choices("judge", services.profile)),
            specs=frozenset(s.name for s in eval_spec_choices()),
            prompts=frozenset(prompt_names) if prompt_names is not None else None,
            prompt_owner={
                e.version.prompt_name: e.agent_id
                for e in all_entries  # a retired agent frees its prompt
                if e.version is not None and not e.retired
            },
        )

    def writer() -> AgentWriter:
        from ..platform.runtime import platform_names

        names = platform_names(services.profile)
        return AgentWriter(f"{names.catalog}.{names.marketplace}", services.queries.dialect)

    def actor(request: Request) -> str:
        from .person import person_name  # the person's e-mail for created_by / retired_by (ADR-040)

        return person_name(request, services.profile) or APP_ACTOR

    def checked(request: Request, body: dict, agent_id: str, team: str, all_entries, existing=None):
        listed, failed = prompts()
        scope, current = (
            scope_of(request),
            existing.version.prompt_name if existing is not None and existing.version else None,
        )
        if scope is not None:  # only prompts the person sees, or the one the agent already runs
            listed = [p for p in listed if scope.sees_prompt(p["name"]) or p["short_name"] == current]
        names = None if failed else [p["short_name"] for p in listed]  # registry down: not checked here
        try:
            return agent_from_form(body, agent_id, team, form_context(all_entries, names), existing)
        except AgentFormInvalid as exc:
            raise HTTPException(
                422, {"message": "Some fields need attention. Nothing was saved.", "fields": exc.fields}
            ) from None

    def config_ids() -> set[str]:
        try:
            return {e.agent_id for e in marketplace_agents()}
        except LighthouseError:
            return set()

    @app.get("/api/agents/marketplace/options")
    def marketplace_options(request: Request):
        """The form's choices; prompts are marked with the agent that already runs them (one prompt per agent)."""
        all_entries, _ = services.agent_registry.entries()
        listed, prompt_error = prompts()
        runs = {e.version.prompt_name: e.agent_id for e in all_entries if e.version is not None and not e.retired}
        listed = [p for p in listed if not p.get("retired")]  # a retired prompt is never chosen
        scope = scope_of(request)
        if scope is not None:  # the person's and shared ones, and those this organization's agents run
            here = {e.version.prompt_name for e in all_entries if e.version is not None and e.visible_in(scope.org_id)}
            listed = [p for p in listed if scope.sees_prompt(p["name"]) or p["short_name"] in here]
        team = owner_team(request)
        use_cases = sorted(
            {e.use_case_id for e in all_entries if e.use_case_id} | {s.name for s in eval_spec_choices()}
        )
        return {
            **agent_options().as_dict(),
            "suggested_agent_id": new_agent_id(e.agent_id for e in all_entries),
            "owner_team": team,
            "owner_team_from": "active organization" if team else None,
            "runtimes": sorted(RUNTIMES),
            "runtime_interfaces": dict(RUNTIMES),
            "use_cases": use_cases,
            "tool_backend_kinds": list(BACKEND_KINDS),
            "tool_required_features": list(REQUIRED_FEATURES),
            "models": model_choices("app", services.profile),
            "judge_models": model_choices("judge", services.profile),
            "eval_specs": [s.as_dict() for s in eval_spec_choices()],
            "prompts": [
                {
                    "name": p["name"],
                    "short_name": p["short_name"],
                    "alias": PUBLISHED_ALIAS,
                    "published_version": p.get("published_version"),
                    "latest_version": p.get("latest_version"),
                    "used_by": runs.get(p["short_name"]),
                }
                for p in listed
            ],
            "prompts_error": prompt_error,
            "config_agents": sorted(config_ids()),
        }

    @app.post("/api/agents/marketplace", status_code=201)
    def marketplace_create(request: Request, body: dict = Body(...)):
        _, all_entries = visible(request)
        taken = {e.agent_id for e in all_entries}
        wanted = body.get("agent_id")
        agent_id = (
            wanted
            if isinstance(wanted, str)
            and wanted not in taken
            and wanted.startswith("agt_")
            and len(wanted) == 14
            and wanted[4:].isalnum()
            and wanted[4:].islower()
            else new_agent_id(taken)
        )
        team = owner_team(request) or str(body.get("owner_team") or "").strip()
        if not team:
            raise HTTPException(
                422,
                {"message": "Some fields need attention. Nothing was saved.", "fields": {"owner_team": "is required"}},
            )
        entry = checked(request, body, agent_id, team, all_entries)
        ctx = signed_in(request)
        entry = with_owner(
            entry, ctx.org_id if ctx is not None else None, ctx.principal.principal_id if ctx is not None else None
        )
        services.execute_all(writer().create(entry, actor(request)))
        log.info("marketplace_agent_created", extra={"agent_id": agent_id, "version": entry.current_version})
        return {
            "agent_id": agent_id,
            "version": entry.current_version,
            "release": services.releases.agent_saved(agent_id, actor(request)),
            "gateway": services.gateway_agents.agent_saved(entry),
        }

    @app.put("/api/agents/marketplace/{agent_id}")
    def marketplace_update(request: Request, agent_id: str = AGENT_PATH, body: dict = Body(...)):
        existing = find(request, agent_id)
        authorize(request, "agent.edit", existing)
        try:
            refuse_retired_edit(existing)
        except AgentChangeRefused as exc:
            raise HTTPException(409, {"message": str(exc), "code": exc.code}) from None
        _, all_entries = visible(request)
        entry = checked(
            request, body, agent_id, existing.owner_team or owner_team(request) or "", all_entries, existing
        )
        try:
            new_version = plan_update(existing, entry, services.agent_version_numbers(agent_id))
        except AgentChangeRefused as exc:
            raise HTTPException(409, {"message": str(exc), "code": exc.code}) from None
        services.execute_all(writer().update(entry, new_version, actor(request)))
        log.info(
            "marketplace_agent_updated",
            extra={"agent_id": agent_id, "version": entry.current_version, "new_version": new_version},
        )
        return {
            "agent_id": agent_id,
            "version": entry.current_version,
            "new_version": new_version,
            "release": services.releases.agent_saved(agent_id, actor(request)),
            "gateway": services.gateway_agents.agent_saved(
                with_owner(entry, existing.org_id, existing.owner_principal_id)
            ),
        }

    @app.get("/api/agents/marketplace/{agent_id}/impact")
    def marketplace_impact(request: Request, agent_id: str = AGENT_PATH):
        """What retiring the agent changes. Nothing relies on an agent, so only a protected or retired one is refused."""
        from ..lifecycle import load_lifecycle

        existing, found = find(request, agent_id), Impact()
        authorize(request, "agent.edit", existing)
        try:
            refuse_retire(existing, protect_default=load_lifecycle().protect_default_agent)
        except AgentChangeRefused as exc:
            return Impact([str(exc).rstrip(".")], []).as_dict()
        if services.gateway_agents.enabled:
            found.effects.append(
                "Its access to the AI gateway and its key are removed, so a program that uses the key stops working."
            )
        return found.as_dict()

    @app.post("/api/agents/marketplace/{agent_id}/retire")
    def marketplace_retire(request: Request, agent_id: str = AGENT_PATH):
        """Retire, never delete (ADR-037): the agent stays listed as retired with its versions, tools and history."""
        existing = find(request, agent_id)
        authorize(request, "agent.edit", existing)
        try:
            from ..lifecycle import load_lifecycle

            refuse_retire(existing, protect_default=load_lifecycle().protect_default_agent)
        except AgentChangeRefused as exc:
            raise HTTPException(409, {"message": str(exc), "code": exc.code}) from None
        services.execute_all(writer().retire(agent_id, actor(request)))
        log.info(
            "marketplace_agent_retired", extra={"agent_id": agent_id, "kpi_name": "agents_retired", "kpi_value": 1}
        )
        return {
            "agent_id": agent_id,
            "retired": True,
            "from_config": agent_id in config_ids(),
            "release": services.releases.agent_retired(agent_id, actor(request)),
            "gateway": services.gateway_agents.agent_retired(agent_id),
        }

    from .gateway_agents import install_gateway_agents  # the agent's entry and key in the AI gateway (ADR-039)

    install_gateway_agents(app, services, find, authorize, actor, AGENT_PATH)
