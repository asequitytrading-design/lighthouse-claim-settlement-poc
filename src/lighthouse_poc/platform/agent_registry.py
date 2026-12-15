"""Agent Registry (ADR-026, revision 0009): which agents exist, what each published version is made
of, and which tools it may call.

Tables in the marketplace schema:
  agent          one row per registered agent: identity, owner, use case, status, the runtime that
                 runs it, the interface it opens in (chat), the published version, the default flag
  agent_version  what a version is made of: prompt (name + alias), model (NULL = the app setting),
                 judge, evaluation spec, guardrails; published versions point to the release decision
  agent_tool     the tools of a version: name, purpose, backend kind and the workspace feature it needs

Relationships (logical keys; the warehouse does not enforce them):
  agent.use_case_id            -> use_case.use_case_id (= request tag lh_use_case on every model call)
  agent_version.agent_id       -> agent.agent_id;  agent.current_version -> agent_version.version
  agent_version.prompt_name    -> prompt registry (resolved with the profile's prefix, alias @champion)
  agent_version.model_key      -> model_catalog.model_key (NULL: app_config.default_model)
  agent_version.judge_model_key-> model_catalog.model_key
  agent_version.release_decision_id -> release_decision.decision_id
  agent_tool (agent_id, version) -> agent_version
  chat_session.agent_id (conversation store, SQLite / Lakebase) -> agent.agent_id

The Claims Copilot is the registry's default entry: revision 0009 writes it from :data:`DEFAULT_AGENT`
and :data:`DEFAULT_TOOLS`, and the app falls back to the same definition when the registry cannot be
read (a workspace behind on migrations, the warehouse asleep): the page says so instead of going empty.
"""
from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, field
from typing import Callable

DEFAULT_AGENT_ID = "claims_copilot"
SEED_USER = "lighthouse-seed"
RUNTIMES = {"lighthouse_poc.agents.claims_copilot"}     # agents this app can run (others are listed only)

AGENT_COLUMNS = ["agent_id", "display_name", "description", "agent_type", "use_case_id", "owner_team",
                 "risk_tier", "status", "current_version", "is_default", "runtime", "interface"]
VERSION_COLUMNS = ["agent_id", "version", "prompt_name", "prompt_alias", "model_key", "judge_model_key",
                   "eval_spec", "guardrails_json", "status", "release_decision_id", "notes"]
TOOL_COLUMNS = ["agent_id", "version", "tool_name", "label", "purpose", "backend_kind", "required_feature",
                "position"]


@dataclass(frozen=True)
class AgentTool:
    tool_name: str
    label: str
    purpose: str
    backend_kind: str            # managed_mcp | mcp_server | builtin
    required_feature: str        # uc_functions | vector_search | genie | none
    position: int


@dataclass(frozen=True)
class AgentVersion:
    version: int
    prompt_name: str
    prompt_alias: str = "champion"
    model_key: str | None = None
    judge_model_key: str | None = None
    eval_spec: str | None = None
    guardrails: tuple[str, ...] = ()
    status: str = "published"
    release_decision_id: str | None = None
    notes: str | None = None


@dataclass(frozen=True)
class AgentEntry:
    agent_id: str
    display_name: str
    description: str
    agent_type: str              # assistant | workflow
    use_case_id: str | None
    owner_team: str | None
    risk_tier: str | None
    status: str                  # draft | live | paused | retired
    current_version: int | None
    is_default: bool
    runtime: str
    interface: str               # chat
    version: AgentVersion | None = None
    tools: tuple[AgentTool, ...] = field(default_factory=tuple)
    org_id: str | None = None    # revision 0010 (ADR-028): the organization that owns the agent; None = AgenticPlatform

    def visible_in(self, org_id: str | None) -> bool:
        """Agents belong to one organization (unassigned ones to AgenticPlatform)."""
        from ..access.model import DEFAULT_ORG_ID
        return org_id is None or (self.org_id or DEFAULT_ORG_ID) == org_id

    @property
    def runnable(self) -> bool:
        return self.runtime in RUNTIMES and self.interface == "chat" and self.status == "live"

    def as_dict(self) -> dict:
        body = asdict(self)
        body["runnable"] = self.runnable
        return body


DEFAULT_GUARDRAILS = (
    "Non-decision boundary: never decides coverage, eligibility, fraud, causation or benefit amount",
    "Case facts are checked against the case file before an answer is shown",
    "Says the knowledge base has no answer only after searching it",
    "Handoff output is validated; benefit_determination must be \"Not determined\"",
)
DEFAULT_TOOLS = (
    AgentTool("get_claim_case", "Case file", "Reads one synthetic claim case: facts, documents received, dates.",
              "managed_mcp", "uc_functions", 1),
    AgentTool("search_guidance", "Examiner guidance", "Searches the examiner guidance and answers with quotes.",
              "managed_mcp", "vector_search", 2),
    AgentTool("ask_portfolio", "Portfolio questions", "Answers counts and lists over the claims portfolio with the SQL shown.",
              "managed_mcp", "genie", 3),
    AgentTool("draft_handoff", "Handoff draft", "Drafts the examiner handoff with the published prompt; never decides a claim.",
              "builtin", "none", 4),
)
DEFAULT_VERSION = AgentVersion(version=1, prompt_name="claim_settlement_review", prompt_alias="champion",
                               model_key=None, judge_model_key="claims-judge", eval_spec="claim_settlement_review",
                               guardrails=DEFAULT_GUARDRAILS, status="published",
                               notes="Registry default entry (revision 0009); the model follows the app setting.")
DEFAULT_AGENT = AgentEntry(
    agent_id=DEFAULT_AGENT_ID, display_name="Claims Copilot",
    description=("Prepares claim files for a human examiner: case facts, evidence received and missing, guidance "
                 "with quotes, portfolio questions and a handoff draft. Never decides a claim."),
    agent_type="assistant", use_case_id="claims_copilot", owner_team="Claims AI team", risk_tier="high",
    status="live", current_version=1, is_default=True, runtime="lighthouse_poc.agents.claims_copilot",
    interface="chat", version=DEFAULT_VERSION, tools=DEFAULT_TOOLS)


def seed_rows() -> dict[str, list[dict]]:
    """The default entry as table rows (revision 0009 writes these; created_* columns are added there)."""
    a, v = DEFAULT_AGENT, DEFAULT_VERSION
    return {
        "agent": [{c: getattr(a, c) for c in AGENT_COLUMNS}],
        "agent_version": [{"agent_id": a.agent_id, "version": v.version, "prompt_name": v.prompt_name,
                           "prompt_alias": v.prompt_alias, "model_key": v.model_key, "judge_model_key": v.judge_model_key,
                           "eval_spec": v.eval_spec, "guardrails_json": json.dumps(list(v.guardrails)),
                           "status": v.status, "release_decision_id": v.release_decision_id, "notes": v.notes}],
        "agent_tool": [{"agent_id": a.agent_id, "version": v.version, **asdict(t)} for t in DEFAULT_TOOLS],
    }


def entries_from_rows(agents: list[dict], versions: list[dict], tools: list[dict]) -> list[AgentEntry]:
    """Registry rows -> entries with their current version and its tools (default first, then by name)."""
    by_version = {(r["agent_id"], int(r["version"])): r for r in versions}
    tools_of: dict[tuple[str, int], list[AgentTool]] = {}
    for t in tools:
        tools_of.setdefault((t["agent_id"], int(t["version"])), []).append(AgentTool(
            t["tool_name"], t["label"], t.get("purpose") or "", t["backend_kind"], t.get("required_feature") or "none",
            int(t.get("position") or 0)))
    entries = []
    for a in agents:
        current = int(a["current_version"]) if a.get("current_version") is not None else None
        row = by_version.get((a["agent_id"], current)) if current is not None else None
        version = None
        if row:
            version = AgentVersion(int(row["version"]), row["prompt_name"], row.get("prompt_alias") or "champion",
                                   row.get("model_key"), row.get("judge_model_key"), row.get("eval_spec"),
                                   tuple(json.loads(row.get("guardrails_json") or "[]")), row.get("status") or "published",
                                   row.get("release_decision_id"), row.get("notes"))
        entries.append(AgentEntry(
            a["agent_id"], a["display_name"], a.get("description") or "", a.get("agent_type") or "assistant",
            a.get("use_case_id"), a.get("owner_team"), a.get("risk_tier"), a.get("status") or "draft", current,
            bool(a.get("is_default")), a.get("runtime") or "", a.get("interface") or "chat", version,
            tuple(sorted(tools_of.get((a["agent_id"], current), []), key=lambda t: t.position)),
            org_id=a.get("org_id")))
    return sorted(entries, key=lambda e: (not e.is_default, e.display_name.lower()))


class AgentRegistry:
    """Reads the registry through the platform's named queries; falls back to the built-in default
    entry (and says why) when the tables cannot be read."""

    def __init__(self, query: Callable[[str], list[dict]], queries, logger: logging.Logger):
        self._query, self._queries, self.logger = query, queries, logger

    def entries(self) -> tuple[list[AgentEntry], dict]:
        try:
            agents = self._query(self._queries.agents())
            versions = self._query(self._queries.agent_versions())
            tools = self._query(self._queries.agent_tools())
            entries = entries_from_rows(agents, versions, tools)
        except Exception as exc:                  # tables missing (behind 0009), warehouse asleep, no access, bad rows
            self.logger.warning("agent_registry_unavailable", extra={"error_type": type(exc).__name__})
            return [DEFAULT_AGENT], {"source": "built-in", "detail":
                    f"The agent registry could not be read ({type(exc).__name__}); showing the built-in default entry."}
        if not entries:
            return [DEFAULT_AGENT], {"source": "built-in", "detail":
                    "The agent registry is empty; showing the built-in default entry until revision 0009 is applied."}
        return entries, {"source": "registry", "detail": None}

    def get(self, agent_id: str) -> AgentEntry | None:
        return next((e for e in self.entries()[0] if e.agent_id == agent_id), None)
