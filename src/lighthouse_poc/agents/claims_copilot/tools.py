"""The claims copilot's tool set, wired from the profile (Databricks platform section).

Names come from the platform config (catalog + schema prefix): claims data and the tool function
in <prefix>ai_claims, the knowledge index in <prefix>ai_knowledge, the Genie space from
platform.genie_space_id or found by title (create it with `lighthouse platform genie ensure`).
"""

from __future__ import annotations

import logging
from typing import Any

from ...config import Profile, workspace_host
from ...exceptions import ConfigurationError
from ..core.tools import Tool, ToolSpec
from ..tools.databricks_tools import GuidanceSearchTool, PortfolioTool, RecordTool
from ..tools.providers import DatabricksManagedMcp, tool_provider_for


# what the model reads about each tool: the claims wording lives with the claims agent (X-112)
CASE_SPEC = ToolSpec(
    "get_claim_case",
    "Fetch one synthetic claim case file by case ID (e.g. CSET-LTD-002): product line, status, "
    "dates, a short summary and every document with its status (received, missing, "
    "conflicting). Use it before saying anything about a specific claim.",
    {
        "type": "object",
        "properties": {"case_id": {"type": "string", "description": "Claim case ID, e.g. CSET-LTD-002"}},
        "required": ["case_id"],
    },
)
GUIDANCE_SPEC = ToolSpec(
    "search_guidance",
    "Search the claims examiner guidance (evidence checklists per product, handoff format). "
    "Returns passages with their source document; returns nothing when the guidance does "
    "not cover the question.",
    {
        "type": "object",
        "properties": {"query": {"type": "string", "description": "What to look up, in plain words"}},
        "required": ["query"],
    },
)
PORTFOLIO_SPEC = ToolSpec(
    "ask_portfolio",
    "Answer aggregate questions across all synthetic claims (counts, lists, statuses, missing "
    "documents by product) by asking the claims Genie space, which writes and runs SQL on "
    "Unity Catalog. Not for a single claim's details (use get_claim_case).",
    {
        "type": "object",
        "properties": {"question": {"type": "string", "description": "The aggregate question"}},
        "required": ["question"],
    },
)


def _answerer(profile: Profile, logger: logging.Logger):
    """Grounding check for guidance (small through Unity Gateway, tracked by the run)."""
    from ...gateway import build_chat_model
    from ...platform.grounding import GroundedAnswerer
    from ...platform.model_catalog import load_model_catalog

    entry = {m.key: m for m in load_model_catalog()}["small"]
    return GroundedAnswerer(
        entry,
        build_chat_model(profile, entry.key, logger),
        logger,
        environment=profile.platform.environment,
        own_events=False,
    )


def build_tools(
    profile: Profile,
    logger: logging.Logger,
    auth: Any = None,
    embedder: Any = None,
    workspace: Any = None,
    http: Any = None,
    answerer: Any = None,
    cache: Any = None,
    cache_threshold: float = 0.95,
    grounding: bool = True,
    portfolio: bool = True,
) -> dict[str, Tool]:
    from ...gateway import build_auth
    from ...platform.genie import GenieSpaces, space_title
    from ...platform.runtime import platform_names

    platform = profile.platform
    if platform is None:
        raise ConfigurationError(f"Profile '{profile.name}' has no platform section (Databricks only)")
    names = platform_names(profile)
    host = workspace_host(profile)
    auth = auth or build_auth(profile.gateway.auth)
    if embedder is None:
        from ...gateway import build_embedding_model

        embedder = build_embedding_model(profile, platform.embedding_model, logger)
    # ToolProvider port (R13): the profile decides which MCP servers answer each tool
    provider_key = (platform.tool_provider or DatabricksManagedMcp.key).lower()
    space_id = platform.genie_space_id
    if not portfolio:
        space_id = None
    elif not space_id and provider_key == DatabricksManagedMcp.key:
        if workspace is None:
            from databricks.sdk import WorkspaceClient

            workspace = WorkspaceClient()
        space_id = GenieSpaces(workspace, logger).find(space_title(names))
    provider = tool_provider_for(profile, names, host, space_id)
    tools: dict[str, Tool] = {}
    claims = provider.endpoint("get_claim_case")
    if claims:
        tools["get_claim_case"] = RecordTool(
            claims.client(auth, logger, http=http), CASE_SPEC, key="case_id", label="case ID", noun="case"
        )
    guidance = provider.endpoint("search_guidance")
    if guidance:
        tools["search_guidance"] = GuidanceSearchTool(
            guidance.client(auth, logger, http=http),
            embedder,
            GUIDANCE_SPEC,
            answerer=(answerer if answerer is not None else _answerer(profile, logger)) if grounding else None,
            cache=cache,
            cache_threshold=cache_threshold,
            # grounded and ungrounded results differ: separate cache namespaces
            cache_namespace=f"guidance:{names.vector_index}:{platform.embedding_model}:"
            f"{'grounded' if grounding else 'raw'}",
        )
    sql = provider.endpoint("ask_portfolio") if portfolio else None
    if sql:
        tools["ask_portfolio"] = PortfolioTool(sql.client(auth, logger, http=http), PORTFOLIO_SPEC)
    elif portfolio:
        reason = (
            f"no Genie space '{space_title(names)}': run lighthouse platform genie ensure"
            if provider.key == DatabricksManagedMcp.key
            else f"no ask_portfolio server in {provider.key}"
        )
        logger.warning("portfolio_tool_unavailable", extra={"reason": reason})
    missing = [t for t in ("get_claim_case", "search_guidance") if t not in tools]
    if missing:
        logger.warning(
            "agent_tools_skipped",
            extra={
                "tools": missing,
                "provider": provider.key,
                "reason": "SKIPPED: no MCP server configured for these tools",
            },
        )
    return tools
