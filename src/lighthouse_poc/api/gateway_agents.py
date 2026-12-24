"""Agents in the AI gateway (ADR-039, docs/spec-ai-gateway.md).

  GET    /api/platform/gateway/agents                  each agent's state in the gateway (active organization)
  POST   /api/platform/gateway/check                   compare the gateway with the registry now and repair it
  POST   /api/agents/marketplace/{agent_id}/gateway-key   a new key, shown once (agent.edit on the agent)
  DELETE /api/agents/marketplace/{agent_id}/gateway-key   take the agent's access away (agent.edit on the agent)
  PUT    /api/agents/marketplace/{agent_id}/gateway-models   the aliases the agent may call (agent.edit on the agent)
  POST   /api/agents/marketplace/{agent_id}/gateway-stop     no more model calls (org.settings.manage)
  POST   /api/agents/marketplace/{agent_id}/gateway-resume   model calls again (org.settings.manage)
  GET    /api/platform/gateway/models                  the model behind each alias, and the models to choose from
  PUT    /api/platform/gateway/models/{route}          let an alias use another model (gateway.model.manage)

The rules live in :mod:`lighthouse_poc.platform.gateway_agents`. A key leaves the server in the answer of the POST
only; the answer is never cached and never logged.
"""

from __future__ import annotations

from typing import Callable

from fastapi import FastAPI, HTTPException, Request, Response
from pydantic import BaseModel, Field

from ..gateway import PROMPT_HEADER
from ..platform.agent_admin import AgentChangeRefused, refuse_retired_edit
from ..platform.gateway_models import ModelChangeRefused
from .org_scope import scope_of
from .platform_view import safe_url

REFUSED_STATUS = {"alias_unknown": 404, "model_not_offered": 422}  # the others: 409


class AllowedModels(BaseModel):
    models: list[str] | None = Field(max_length=100)  # None: every alias


class Stop(BaseModel):
    reason: str | None = Field(default=None, max_length=200)


class AliasModel(BaseModel):
    model: str = Field(min_length=1, max_length=200)


REASONS = {
    "unreachable": "The gateway did not answer. It is tried again automatically.",
    "not_allowed": "The gateway refused the platform's account. An administrator needs to check its access.",
    "refused": "The gateway did not accept the change. An administrator can find the cause in the log.",
    "registry_unavailable": "The Agent Registry could not be read, so the gateway was not compared.",
}
# Why a check job ended badly, by its notice code (Q6 review: a timeout is not a refusal)
CHECK_FAILED = {
    "job_timed_out": "The check took too long and was stopped. The next round runs it again.",
    "job_interrupted": "The check was interrupted twice and was not run again. Choose Check now to run it.",
}
CHECK_FAILED_OTHER = "The check did not finish. An administrator can find the cause in the log."


def behind(seen: dict, published: dict | None) -> str | None:
    """The published prompt when the agent last reported another one; None when they match or one is unknown."""
    if not seen.get("prompt_name") or not published:
        return None
    name, version = str(published["prompt_name"]).rsplit(".", 1)[-1], str(published["prompt_version"])
    same = (str(seen["prompt_name"]).rsplit(".", 1)[-1], str(seen["prompt_version"]).removeprefix("v")) == (
        name,
        version,
    )
    return None if same else f"{name}@{version}"


def install_gateway_agents(
    app: FastAPI, services, find: Callable, authorize: Callable, actor: Callable, agent_path
) -> None:
    """``find``, ``authorize`` and ``actor`` are the Agent Registry's own (api/marketplace_admin.py)."""

    def last_check() -> dict | None:
        """The newest check: this process's own (the schedule in the embedded worker) or the newest finished
        ``platform.gateway_check`` job started with *Check now* (Q6), whichever ended later."""
        last = services.gateway_agents.last
        own = None
        if last.at is not None:
            own = {
                "at": last.at.isoformat(),
                "error": REASONS.get(last.error, REASONS["refused"]) if last.error else None,
                "changes": last.result.changes if last.result else 0,
                "failed": last.result.failed if last.result else 0,
            }
        job = next(
            (
                j
                for j in services.job_service.for_resource("platform.gateway_check", "gateway", "agents", limit=5)
                if j.finished_at is not None and j.status.value in ("succeeded", "failed")
            ),
            None,
        )
        if job is None or (last.at is not None and last.at >= job.finished_at):
            return own
        result = job.result or {}
        changes = sum(int(result.get(k) or 0) for k in ("added", "corrected", "removed"))
        return {
            "at": job.finished_at.isoformat(),
            "error": None
            if job.status.value == "succeeded"
            else CHECK_FAILED.get(job.notice_code or "", CHECK_FAILED_OTHER),
            "changes": changes,
            "failed": int(result.get("failed") or 0),
        }

    def usage() -> dict[str, dict] | None:
        """Each agent's logged calls of the last 7 days; None where the gateway's log is not read."""
        if getattr(services.profile.platform, "usage_source", "none") == "none":
            return None
        try:
            return {r["agent_id"]: r for r in services.sql.query(services.queries.gateway_agent_usage(), ttl=15)}
        except Exception as exc:  # the list still shows; the calls stay empty
            services.logger.warning("gateway_agent_usage_unavailable", extra={"error_type": type(exc).__name__})
            return None

    def published() -> dict[str, dict]:
        try:
            return {r["agent_id"]: r for r in services.sql.query(services.queries.published_prompts(), ttl=15)}
        except Exception as exc:  # the list still shows, without the comparison
            services.logger.warning("published_prompts_unavailable", extra={"error_type": type(exc).__name__})
            return {}

    @app.get("/api/platform/gateway/agents")
    def gateway_agents_list(request: Request):
        gateway = services.gateway_agents
        body = {
            "enabled": gateway.enabled,
            "gateway": gateway.admin.label,
            "agents": [],
            "last_check": None,
            "base_url": safe_url(services.profile.gateway.base_url),
            "key_header": services.profile.gateway.auth.header,
            "prompt_header": PROMPT_HEADER,
            "aliases": list(gateway.routes),
        }
        if not gateway.enabled:
            return body
        entries, registry = services.agent_registry.entries()
        if registry.get("source") != "registry":
            return {
                **body,
                "last_check": {"at": None, "error": REASONS["registry_unavailable"], "changes": 0, "failed": 0},
            }
        scope = scope_of(request)
        listed = gateway.status_of(e for e in entries if scope is None or e.visible_in(scope.org_id))
        calls = usage()
        live = published() if calls else {}
        for row in listed:
            seen = (calls or {}).get(row["agent_id"]) or {}
            row["calls"] = int(seen.get("calls") or 0) if calls is not None else None  # None: not measured here
            row["errors"] = int(seen.get("errors") or 0) if calls is not None else None
            row["prompt_seen"] = f"{seen['prompt_name']}@{seen['prompt_version']}" if seen.get("prompt_name") else None
            row["prompt_behind"] = behind(seen, live.get(row["agent_id"]))
            row["reason"] = REASONS.get(row["reason"], REASONS["refused"]) if row["status"] == "failed" else None
        return {**body, "agents": listed, "last_check": last_check()}

    @app.post("/api/platform/gateway/check", status_code=202)
    def gateway_check(request: Request):
        """*Check now* (Q6, QD-1): a ``platform.gateway_check`` job; the page follows it and reads the result."""
        from .job_routes import job_started, requester_of

        return job_started(services, services.enqueue_operation(requester_of(request), "platform.gateway_check"))

    def editable(request: Request, agent_id: str):
        entry = find(request, agent_id)
        authorize(request, "agent.edit", entry)
        return not_retired(entry)

    def not_retired(entry):
        try:
            refuse_retired_edit(entry)
        except AgentChangeRefused as exc:
            raise HTTPException(409, {"message": str(exc), "code": exc.code}) from None
        return entry

    @app.post("/api/agents/marketplace/{agent_id}/gateway-key", status_code=201)
    def gateway_key_create(request: Request, response: Response, agent_id: str = agent_path):
        issued = services.gateway_agents.issue_key(editable(request, agent_id), actor(request))
        response.headers["Cache-Control"] = "no-store"
        return {
            "agent_id": agent_id,
            "key": issued.key,
            "created_at": issued.created_at.isoformat(),
            "replaced": issued.replaced,
            "old_key_removed": issued.old_key_removed,
        }

    @app.delete("/api/agents/marketplace/{agent_id}/gateway-key")
    def gateway_key_remove(request: Request, agent_id: str = agent_path):
        services.gateway_agents.remove_keys(editable(request, agent_id), actor(request))
        return {"agent_id": agent_id, "removed": True}

    @app.put("/api/agents/marketplace/{agent_id}/gateway-models")
    def gateway_models_allow(request: Request, body: AllowedModels, agent_id: str = agent_path):
        entry, gateway = editable(request, agent_id), services.gateway_agents
        unknown = sorted(set(body.models or ()) - set(gateway.routes))
        if unknown or body.models == []:
            raise HTTPException(
                422,
                {
                    "code": "models_not_valid",
                    "message": f"There is no model {unknown[0]} in this gateway."
                    if unknown
                    else "Choose at least one model, or remove the agent's key instead.",
                },
            )
        return {
            "agent_id": agent_id,
            "models": body.models,
            "status": gateway.set_models(entry, body.models, actor(request)),
        }

    # the route's own permission is an administrator's (api/permissions.py); ``find`` keeps to the active organization
    @app.post("/api/agents/marketplace/{agent_id}/gateway-stop")
    def gateway_stop(request: Request, body: Stop, agent_id: str = agent_path):
        entry = not_retired(find(request, agent_id))
        return {"agent_id": agent_id, "status": services.gateway_agents.stop(entry, actor(request), body.reason)}

    @app.post("/api/agents/marketplace/{agent_id}/gateway-resume")
    def gateway_resume(request: Request, agent_id: str = agent_path):
        entry = not_retired(find(request, agent_id))
        return {"agent_id": agent_id, "status": services.gateway_agents.resume(entry, actor(request))}

    @app.get("/api/platform/gateway/models")
    def gateway_models_list():
        models = services.gateway_agents.models
        if not services.gateway_agents.enabled:
            return {"enabled": False, "aliases": [], "choices": [], "judges": []}
        rows = models.listed()
        for row in rows:
            row["reason"] = REASONS.get(row["reason"], REASONS["refused"]) if row["reason"] else None
        return {
            "enabled": True,
            "aliases": rows,
            "choices": list(models.choices),
            "judges": sorted({a.fixed_model for a in models.aliases if a.fixed_model}),
        }

    @app.put("/api/platform/gateway/models/{route}")
    def gateway_model_change(request: Request, route: str, body: AliasModel):
        try:
            status = services.gateway_agents.models.change(route, body.model, actor(request))
        except ModelChangeRefused as exc:
            raise HTTPException(REFUSED_STATUS.get(exc.code, 409), {"message": str(exc), "code": exc.code}) from None
        return {"route": route, "model": body.model, "status": status}
