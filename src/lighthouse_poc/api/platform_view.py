"""Read-only view of the platform's configuration for the Agents, Models and AI Gateway pages
(docs/spec-workspace-v2.md, A5).

Everything comes from configuration already loaded by the app: the profile (gateway, model routes,
tool provider), ``config/model_catalog.yaml``, ``config/model_pricing.yaml`` and the live app
settings. No gateway, workspace or MCP call is made here: the pages show what is configured, and
the usage pages show what actually happened. Secrets never appear (auth shows its type and header
name only; URLs lose credentials and query strings).
"""

from __future__ import annotations

from datetime import date
from typing import Callable
from urllib.parse import urlsplit, urlunsplit

from ..config import Profile
from ..exceptions import LighthouseError
from ..platform.app_config import AppConfig
from ..prompts import resolve_prompt  # noqa: F401  in core since Q12; the API's routes keep this name
from ..platform.doctor.view import doctor_group, doctor_unavailable, doctor_view  # noqa: F401 (the Doctor page and notebook 07 share them)

TOOL_BACKENDS = {  # what serves each tool, per ToolProvider (agents/tools/providers.py)
    "databricks_managed_mcp": {
        "get_claim_case": "Unity Catalog function (managed MCP)",
        "search_guidance": "Vector Search index (managed MCP)",
        "ask_portfolio": "Genie space (managed MCP)",
    },
    "mcp_servers": {},
}


def safe_url(url: str | None) -> str | None:
    """A URL without credentials, query string or fragment (shown in the UI)."""
    if not url:
        return None
    parts = urlsplit(url)
    if not parts.scheme:
        return url.split("?")[0]
    host = parts.hostname or ""
    if parts.port:
        host = f"{host}:{parts.port}"
    return urlunsplit((parts.scheme, host, parts.path, "", ""))


def gateway_view(profile: Profile) -> dict:
    gw = profile.gateway
    return {
        "kind": gw.kind,
        "base_url": safe_url(gw.base_url),
        "auth_type": gw.auth.type,
        "auth_header": gw.auth.header,
        "timeout_seconds": gw.timeout_seconds,
        "max_retries": gw.max_retries,
        "profile": profile.name,
        "environment": profile.environment,
    }


def models_view(profile: Profile, config: AppConfig) -> list[dict]:
    """The model catalog joined with this environment's routes and the rate card."""
    from ..platform.model_admin import catalog_entries, prices_in_force

    try:
        rates = prices_in_force(profile)
    except LighthouseError:
        rates = {}
    listed, seen = [], set()
    changed = profile.catalog.get().changed if getattr(profile, "catalog", None) is not None else {}
    notices = profile.notices.get() if getattr(profile, "notices", None) is not None else {}  # MM1
    retired = {e.key for e in catalog_entries(profile) if e.status == "retired"}
    registry = _RegisterView(profile)  # MM8
    today = date.today()
    for entry in catalog_entries(profile):
        route = profile.models.get(entry.key)
        rate = rates.get(entry.key)
        seen.add(entry.key)
        listed.append(
            {
                "key": entry.key,
                "task": entry.task,
                "roles": list(entry.roles),
                "status": entry.status,
                "family": entry.family,
                "provider": entry.provider,
                "catalog_service": entry.model_service,
                "embedding_dimensions": entry.embedding_dimensions,
                "verified": entry.verified,
                "notes": entry.notes,
                "routed": route is not None,
                "via_gateway": route is not None and route.kind != "mock",
                "route": _route(route),
                "upstream_model": route.upstream_model if route else None,
                "input_usd_per_1m": rate.input_per_1m_tokens if rate else None,
                "output_usd_per_1m": rate.output_per_1m_tokens if rate else None,
                "price_from": rate.effective_from if rate else None,
                "price_source": rate.price_source if rate else None,
                "changed_by": changed.get(entry.key, (None, None))[0],
                "changed_at": changed.get(entry.key, (None, None))[1],
                "notice": _notice(notices, entry.key, retired, today),
                "register_id": entry.register_id,
                "model_version": entry.model_version,
                "platform": entry.platform,
                **registry.of(entry.key, entry),
                "in_catalog": True,
                "gateway_route": route.route if route else None,
                "default_app": entry.key == config.default_model,
                "default_judge": entry.key == profile.default_judge_model,
            }
        )
    for key, route in profile.models.items():  # routed here but not in the catalog (e.g. mock, local judges)
        if key not in seen:
            listed.append(
                {
                    "key": key,
                    "task": "chat",
                    "roles": [],
                    "status": "not in catalog",
                    "family": None,
                    "provider": None,
                    "catalog_service": None,
                    "embedding_dimensions": None,
                    "verified": None,
                    "notes": "Routed by this environment's profile only.",
                    "routed": True,
                    "via_gateway": route.kind != "mock",
                    "route": _route(route),
                    "upstream_model": route.upstream_model,
                    "input_usd_per_1m": None,
                    "output_usd_per_1m": None,
                    "price_from": None,
                    "price_source": None,
                    "changed_by": None,
                    "changed_at": None,
                    "notice": None,
                    "register_id": None,
                    "model_version": None,
                    "platform": None,
                    **registry.of(key, None),
                    "in_catalog": False,
                    "gateway_route": route.route,
                    "default_app": key == config.default_model,
                    "default_judge": key == profile.default_judge_model,
                }
            )
    return listed


class _RegisterView:
    """What the Catalog shows of the register (MM8): the entry a model names, the day the register says it ends, and
    whether the model may be used here. Without a mode (``off``) nothing is asked and nothing is shown."""

    def __init__(self, profile: Profile):
        from ..platform.model_register import OFF, ModelPolicy

        self._found = profile.register.get() if getattr(profile, "register", None) is not None else None
        self._policy = ModelPolicy(profile)
        self._shown = profile.model_register.mode != OFF

    def of(self, key: str, entry) -> dict:
        approved = (self._found or {}).get(entry.register_id) if entry is not None and entry.register_id else None
        verdict = self._policy.model_verdict(key) if self._shown else None
        return {
            "register_label": approved.label() if approved else None,
            "register_retires_on": approved.retires_on.isoformat() if approved and approved.retires_on else None,
            "allowed": {"state": verdict.state, "reason": verdict.reason} if verdict else None,
        }


def _notice(notices: dict, key: str, retired: set[str], today) -> dict | None:
    """The model's notice (MM1) and, when the model it points to ends too or is retired, that: a recommendation made
    earlier must not read as good once the replacement itself is going."""
    notice = notices.get(key)
    if notice is None:
        return None
    shown = notice.as_dict(today)
    other = notices.get(notice.replacement_key or "")
    shown["replacement_ends_on"] = (
        other.cutoff_on.isoformat() if other is not None and other.kind == "retiring" and other.cutoff_on else None
    )
    shown["replacement_retired"] = notice.replacement_key in retired
    return shown


def _route(route) -> str | None:
    if route is None:
        return None
    if route.kind == "mock":
        return "mock (no model call)"
    return route.route or route.alias


def agents_view(profile: Profile, config: AppConfig, published: Callable[[str], str | None], entries) -> list[dict]:
    """Registered agents (Agent Registry, ADR-026) joined with this environment: which backend serves
    each tool, the published prompt version, whether the model is routed here."""
    platform = profile.platform
    provider = ((platform.tool_provider if platform else None) or "none").lower()
    servers = dict(platform.mcp_servers) if platform else {}
    backends = TOOL_BACKENDS.get(provider, {})
    listed = []
    for entry in entries:
        v = entry.version
        tools = []
        for t in entry.tools:
            if t.backend_kind == "builtin":
                backend, enabled, note = "Built in (published prompt)", True, None
            elif t.required_feature == "genie" and config.genie != "on":
                backend, enabled, note = backends.get(t.tool_name, "–"), False, "Turned off in the app settings"
            elif provider == "mcp_servers":
                url = servers.get(t.tool_name)
                backend, enabled = (safe_url(url) if url else "No MCP server configured"), bool(url)
                note = None if url else "Skipped until platform.mcp_servers names a server for this tool"
            elif provider == "databricks_managed_mcp":
                backend, enabled, note = backends.get(t.tool_name, "Managed MCP"), True, None
                if t.required_feature == "genie" and not (platform and platform.genie_space_id):
                    note = "Genie space is found by its title at the first question"
            else:
                backend, enabled, note = "No tool provider configured", False, None
            tools.append(
                {
                    "name": t.tool_name,
                    "label": t.label,
                    "purpose": t.purpose,
                    "backend": backend,
                    "backend_kind": t.backend_kind,
                    "requires": t.required_feature,
                    "enabled": enabled,
                    "note": note,
                }
            )
        prompt_name = resolve_prompt(profile, v.prompt_name) if v else None
        version, prompt_error = None, None
        if prompt_name:
            try:
                version = published(prompt_name)
            except LighthouseError as exc:
                prompt_error = type(exc).__name__
        model = (v.model_key if v and v.model_key else None) or config.default_model
        source = "pinned in the agent version" if v and v.model_key else "app setting"
        if entry.interface == "use_case":  # the studio runs the profile's model, not the chat's setting
            model, source = profile.default_app_model, "environment default"
        listed.append(
            {
                "id": entry.agent_id,
                "name": entry.display_name,
                "status": entry.status,
                "summary": entry.description,
                "agent_type": entry.agent_type,
                "use_case_id": entry.use_case_id,
                "owner_team": entry.owner_team,
                "risk_tier": entry.risk_tier,
                "is_default": entry.is_default,
                "runnable": entry.runnable,
                "opens_in": entry.opens_in,
                "interface": entry.interface,
                "version": entry.current_version,
                "default_model": model,
                "model_source": source,
                "default_model_routed": model in profile.models,
                "judge_model": v.judge_model_key if v else None,
                "eval_spec": v.eval_spec if v else None,
                "prompt_name": prompt_name,
                "prompt_alias": v.prompt_alias if v else None,
                "published_version": version,
                "prompt_error": prompt_error,
                "tool_provider": provider,
                "tools": tools,
                "guardrails": list(v.guardrails) if v else [],
                "settings": {
                    "grounding_check": config.grounding_check,
                    "semantic_cache": config.semantic_cache,
                    "portfolio_questions": config.genie,
                },
            }
        )
    return listed


def marketplace_view(profile: Profile, config: AppConfig, entries) -> list[dict]:
    """Agent Registry Marketplace: every registered agent with its details and the prompt it runs (an
    agent and its prompt are one to one). Registry tables and configuration only: the Prompt Registry
    is not called here, so the page lists the agents even while MLflow is down (see prompt_view)."""
    from ..platform.agent_registry import shared_prompts

    shared = shared_prompts(list(entries))
    by_id = {e.agent_id: e for e in entries}
    listed = []
    for agent in agents_view(profile, config, lambda _name: None, entries):
        entry = by_id[agent["id"]]
        v = entry.version
        agent = {k: val for k, val in agent.items() if k not in ("published_version", "prompt_error")}
        prompt = (
            None
            if v is None
            else {
                "name": agent["prompt_name"],
                "short_name": v.prompt_name,
                "alias": v.prompt_alias,
                "shared_with": [a for a in shared.get(v.prompt_name, []) if a != entry.agent_id],
            }
        )
        listed.append(
            {
                **agent,
                "runtime": entry.runtime,
                "current_version": entry.current_version,
                "version_status": v.status if v else None,
                "version_notes": v.notes if v else None,
                "prompt": prompt,
                # what the edit form starts from (raw keys, not the resolved display values)
                "model_key": v.model_key if v else None,
                "judge_model_key": v.judge_model_key if v else None,
                "org_id": entry.org_id,
                "owner_principal_id": entry.owner_principal_id,
                "retired_at": entry.retired_at,
                "retired_by": entry.retired_by,  # ADR-037
                "tool_specs": [
                    {
                        "tool_name": t.tool_name,
                        "label": t.label,
                        "purpose": t.purpose,
                        "backend_kind": t.backend_kind,
                        "required_feature": t.required_feature,
                    }
                    for t in entry.tools
                ],
            }
        )
    return listed


def prompt_view(name: str, alias: str, versions: Callable[[str], list[dict]]) -> dict:
    """One agent's prompt from the Prompt Registry: the version the agent's alias points to (what it runs),
    else the latest, with its template; the published (@champion) version is reported next to it. A prompt
    that is not registered in this environment is reported (registered: false), not an error."""
    rows = versions(name)
    published = next((r["version"] for r in rows if r["status"] == "published"), None)
    aliased = next((r["version"] for r in rows if alias in (r.get("aliases") or [])), None)
    body = {
        "name": name,
        "alias": alias,
        "published_version": published,
        "alias_version": aliased,
        "latest_version": None,
        "versions": len(rows),
        "shown_version": None,
        "shown_status": None,
        "template": None,
        "is_chat": False,
        "variables": [],
        "commit_message": None,
        "registered": bool(rows),
    }
    if rows:
        shown = next((r for r in rows if r["version"] == aliased), rows[0])
        body.update(
            latest_version=rows[0]["version"],
            shown_version=shown["version"],
            shown_status=shown["status"],
            template=shown["template"],
            is_chat=shown["is_chat"],
            variables=shown["variables"],
            commit_message=shown["commit_message"],
        )
    return body
