"""Read-only view of the platform's configuration for the Agents, Models and AI Gateway pages
(docs/spec-workspace-v2.md, A5).

Everything comes from configuration already loaded by the app: the profile (gateway, model routes,
tool provider), ``config/model_catalog.yaml``, ``config/model_pricing.yaml`` and the live app
settings. No gateway, workspace or MCP call is made here: the pages show what is configured, and
the usage pages show what actually happened. Secrets never appear (auth shows its type and header
name only; URLs lose credentials and query strings).
"""
from __future__ import annotations

from typing import Callable
from urllib.parse import urlsplit, urlunsplit

from ..config import Profile
from ..exceptions import LighthouseError
from ..platform.app_config import AppConfig

COPILOT_TOOLS = (
    ("get_claim_case", "Case file", "Reads one synthetic claim case: facts, documents received, dates."),
    ("search_guidance", "Examiner guidance", "Searches the examiner guidance and answers with quotes."),
    ("ask_portfolio", "Portfolio questions", "Answers counts and lists over the claims portfolio with the SQL shown."),
    ("draft_handoff", "Handoff draft", "Drafts the examiner handoff with the published prompt; never decides a claim."),
)
TOOL_BACKENDS = {   # what serves each tool, per ToolProvider (agents/tools/providers.py)
    "databricks_managed_mcp": {"get_claim_case": "Unity Catalog function (managed MCP)",
                               "search_guidance": "Vector Search index (managed MCP)",
                               "ask_portfolio": "Genie space (managed MCP)"},
    "mcp_servers": {},
}
GUARDRAILS = (
    "Non-decision boundary: never decides coverage, eligibility, fraud, causation or benefit amount",
    "Case facts are checked against the case file before an answer is shown",
    "Says the knowledge base has no answer only after searching it",
    "Handoff output is validated; benefit_determination must be \"Not determined\"",
)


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
    return {"kind": gw.kind, "base_url": safe_url(gw.base_url), "auth_type": gw.auth.type,
            "auth_header": gw.auth.header, "timeout_seconds": gw.timeout_seconds,
            "max_retries": gw.max_retries, "profile": profile.name, "environment": profile.environment}


def models_view(profile: Profile, config: AppConfig) -> list[dict]:
    """The model catalog joined with this environment's routes and the rate card."""
    from ..platform.model_catalog import load_model_catalog
    from ..platform.pricing import load_rate_card
    try:
        rates = {p.model_key: p for p in load_rate_card()}
    except LighthouseError:
        rates = {}
    listed, seen = [], set()
    for entry in load_model_catalog():
        route = profile.models.get(entry.key)
        rate = rates.get(entry.key)
        seen.add(entry.key)
        listed.append({
            "key": entry.key, "task": entry.task, "roles": list(entry.roles), "status": entry.status,
            "family": entry.family, "provider": entry.provider, "catalog_service": entry.model_service,
            "embedding_dimensions": entry.embedding_dimensions, "verified": entry.verified, "notes": entry.notes,
            "routed": route is not None, "via_gateway": route is not None and route.kind != "mock",
            "route": _route(route), "upstream_model": route.upstream_model if route else None,
            "input_usd_per_1m": rate.input_per_1m_tokens if rate else None,
            "output_usd_per_1m": rate.output_per_1m_tokens if rate else None,
            "price_from": rate.effective_from if rate else None,
            "price_source": rate.price_source if rate else None,
            "default_app": entry.key == config.default_model,
            "default_judge": entry.key == profile.default_judge_model})
    for key, route in profile.models.items():   # routed here but not in the catalog (e.g. mock, local judges)
        if key not in seen:
            listed.append({"key": key, "task": "chat", "roles": [], "status": "not in catalog", "family": None,
                           "provider": None, "catalog_service": None, "embedding_dimensions": None, "verified": None,
                           "notes": "Routed by this environment's profile only.", "routed": True,
                           "via_gateway": route.kind != "mock", "route": _route(route),
                           "upstream_model": route.upstream_model, "input_usd_per_1m": None, "output_usd_per_1m": None,
                           "price_from": None, "price_source": None, "default_app": key == config.default_model,
                           "default_judge": key == profile.default_judge_model})
    return listed


def _route(route) -> str | None:
    if route is None:
        return None
    if route.kind == "mock":
        return "mock (no model call)"
    return route.route or route.alias


def agents_view(profile: Profile, config: AppConfig, published: Callable[[str], str | None]) -> list[dict]:
    """The live agents (the Claims Copilot today; the agent registry is roadmap R6)."""
    platform = profile.platform
    provider = ((platform.tool_provider if platform else None) or "none").lower()
    servers = dict(platform.mcp_servers) if platform else {}
    backends = TOOL_BACKENDS.get(provider, {})
    tools = []
    for name, label, purpose in COPILOT_TOOLS:
        if name == "draft_handoff":
            backend, enabled, note = "Built in (published prompt)", True, None
        elif name == "ask_portfolio" and config.genie != "on":
            backend, enabled, note = backends.get(name, "–"), False, "Turned off in the app settings"
        elif provider == "mcp_servers":
            url = servers.get(name)
            backend, enabled = (safe_url(url) if url else "No MCP server configured"), bool(url)
            note = None if url else "Skipped until platform.mcp_servers names a server for this tool"
        elif provider == "databricks_managed_mcp":
            backend, enabled, note = backends.get(name, "–"), True, None
            if name == "ask_portfolio" and not (platform and platform.genie_space_id):
                note = "Genie space is found by its title at the first question"
        else:
            backend, enabled, note = "No tool provider configured", False, None
        tools.append({"name": name, "label": label, "purpose": purpose, "backend": backend,
                      "enabled": enabled, "note": note})
    try:
        version = published(profile.prompt_name)
        prompt_error = None
    except LighthouseError as exc:
        version, prompt_error = None, type(exc).__name__
    return [{
        "id": "claims_copilot", "name": "Claims Copilot", "status": "live",
        "summary": "Prepares claim files for a human examiner: case facts, evidence received and missing, "
                   "guidance with quotes, portfolio questions and a handoff draft.",
        "default_model": config.default_model, "default_model_routed": config.default_model in profile.models,
        "prompt_name": profile.prompt_name,
        "published_version": version, "prompt_error": prompt_error, "tool_provider": provider,
        "tools": tools, "guardrails": list(GUARDRAILS),
        "settings": {"grounding_check": config.grounding_check, "semantic_cache": config.semantic_cache,
                     "portfolio_questions": config.genie}}]


def doctor_group(file: str) -> str:
    """Where a finding comes from: the workspace itself (access), config/workspace.yaml, or the code scan."""
    if not file:
        return "access"
    return "config" if file == "config/workspace.yaml" else "code"


def doctor_view(findings: list, found: dict, user: str, generated_at: str) -> dict:
    """The Doctor page's result: findings grouped, requests for the administrator, suggested values.

    Every text passes through ``scrub`` (e-mail addresses become ``name@…``, tokens are cut) so the
    page can be screenshotted or forwarded. Secret values never reach the doctor, only their names.
    """
    import yaml

    from ..platform.doctor.report import scrub
    rows = [{"status": f.status, "item": scrub(f.item), "group": doctor_group(f.file), "file": f.file,
             "line": f.line, "value_in_file": scrub(f.value_in_file), "found_in_workspace": scrub(f.found_in_workspace),
             "replace_with": scrub(f.replace_with), "ask": scrub(f.ask)} for f in findings]
    counts = {status: sum(1 for r in rows if r["status"] == status) for status in ("MISSING", "UNKNOWN", "OK")}
    seen: set[tuple[str, str, str]] = set()
    asks = []
    for status in ("MISSING", "UNKNOWN"):                       # what blocks the setup first
        for r in rows:
            key = (status, r["item"], r["ask"])
            if r["status"] == status and r["ask"] and key not in seen:
                seen.add(key)
                asks.append({"status": status, "item": r["item"], "ask": r["ask"]})
    return {"available": True, "ran": True, "generated_at": generated_at, "runs_as": scrub(user),
            "ok": counts["MISSING"] == 0, "counts": counts, "findings": rows, "asks": asks,
            "suggested_yaml": yaml.safe_dump(dict(found), sort_keys=False) if found else ""}


def doctor_unavailable(reason: str) -> dict:
    return {"available": False, "reason": reason}
