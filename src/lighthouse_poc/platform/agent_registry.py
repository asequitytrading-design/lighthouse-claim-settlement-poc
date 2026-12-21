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
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

import yaml

from ..exceptions import ConfigurationError
from .agent_options import agent_options

DEFAULT_AGENT_ID = "claims_copilot"
SEED_USER = "lighthouse-seed"
RUNTIMES = {
    "lighthouse_poc.agents.claims_copilot": "chat",  # agents this app can run (others are listed
    "lighthouse_poc.agents.use_case_studio": "use_case",
}  # only) -> the interface each one opens in

AGENT_COLUMNS = [
    "agent_id",
    "display_name",
    "description",
    "agent_type",
    "use_case_id",
    "owner_team",
    "risk_tier",
    "status",
    "current_version",
    "is_default",
    "runtime",
    "interface",
]
VERSION_COLUMNS = [
    "agent_id",
    "version",
    "prompt_name",
    "prompt_alias",
    "model_key",
    "judge_model_key",
    "eval_spec",
    "guardrails_json",
    "status",
    "release_decision_id",
    "notes",
]
TOOL_COLUMNS = ["agent_id", "version", "tool_name", "label", "purpose", "backend_kind", "required_feature", "position"]
# every column of the agent table since revision 0019 (SCD2, ADR-037); AGENT_COLUMNS stays as revisions 0009/0016 use it
AGENT_TABLE_COLUMNS = [
    *AGENT_COLUMNS,
    "created_by",
    "created_at",
    "updated_at",
    "org_id",
    "owner_principal_id",
    "is_active",
    "retired_at",
    "retired_by",
    "valid_from",
    "valid_to",
    "is_current",
]


@dataclass(frozen=True)
class AgentTool:
    tool_name: str
    label: str
    purpose: str
    backend_kind: str  # managed_mcp | mcp_server | builtin
    required_feature: str  # uc_functions | vector_search | genie | none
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
    agent_type: str  # assistant | workflow
    use_case_id: str | None
    owner_team: str | None
    risk_tier: str | None
    status: str  # draft | live | paused | retired
    current_version: int | None
    is_default: bool
    runtime: str
    interface: str  # chat
    version: AgentVersion | None = None
    tools: tuple[AgentTool, ...] = field(default_factory=tuple)
    org_id: str | None = None  # revision 0010 (ADR-028): the organization that owns the agent; None = Platform Team
    owner_principal_id: str | None = None  # revision 0010: who registered it (agent.edit:own)
    retired_at: str | None = None  # revision 0019 (ADR-037): when it was retired; retired is final
    retired_by: str | None = None

    @property
    def retired(self) -> bool:
        return self.status == "retired"

    def visible_in(self, org_id: str | None) -> bool:
        """Agents belong to one organization (unassigned ones to Platform Team)."""
        from ..access.model import DEFAULT_ORG_ID

        return org_id is None or (self.org_id or DEFAULT_ORG_ID) == org_id

    @property
    def opens_in(self) -> str | None:
        """Where a live agent of this app opens: "chat", or "use_case" (the studio works on the use case's own
        page). None: listed only."""
        return self.interface if self.status == "live" and RUNTIMES.get(self.runtime) == self.interface else None

    @property
    def runnable(self) -> bool:
        """Answers in the chat (the chat API refuses every other agent)."""
        return self.opens_in == "chat"

    def as_dict(self) -> dict:
        body = asdict(self)
        body["runnable"], body["opens_in"] = self.runnable, self.opens_in
        return body


DEFAULT_GUARDRAILS = (
    "Non-decision boundary: never decides coverage, eligibility, fraud, causation or benefit amount",
    "Case facts are checked against the case file before an answer is shown",
    "Says the knowledge base has no answer only after searching it",
    'Handoff output is validated; benefit_determination must be "Not determined"',
)
DEFAULT_TOOLS = (
    AgentTool(
        "get_claim_case",
        "Case file",
        "Reads one synthetic claim case: facts, documents received, dates.",
        "managed_mcp",
        "uc_functions",
        1,
    ),
    AgentTool(
        "search_guidance",
        "Examiner guidance",
        "Searches the examiner guidance and answers with quotes.",
        "managed_mcp",
        "vector_search",
        2,
    ),
    AgentTool(
        "ask_portfolio",
        "Portfolio questions",
        "Answers counts and lists over the claims portfolio with the SQL shown.",
        "managed_mcp",
        "genie",
        3,
    ),
    AgentTool(
        "draft_handoff",
        "Handoff draft",
        "Drafts the examiner handoff with the published prompt; never decides a claim.",
        "builtin",
        "none",
        4,
    ),
)
DEFAULT_VERSION = AgentVersion(
    version=1,
    prompt_name="claim_settlement_review",
    prompt_alias="champion",
    model_key=None,
    judge_model_key="judge",
    eval_spec="claim_settlement_review",
    guardrails=DEFAULT_GUARDRAILS,
    status="published",
    notes="Registry default entry (revision 0009); the model follows the app setting.",
)
DEFAULT_AGENT = AgentEntry(
    agent_id=DEFAULT_AGENT_ID,
    display_name="Claims Copilot",
    description=(
        "Prepares claim files for a human examiner: case facts, evidence received and missing, guidance "
        "with quotes, portfolio questions and a handoff draft. Never decides a claim."
    ),
    agent_type="assistant",
    use_case_id="claims_copilot",
    owner_team="Claims AI team",
    risk_tier="high",
    status="live",
    current_version=1,
    is_default=True,
    runtime="lighthouse_poc.agents.claims_copilot",
    interface="chat",
    version=DEFAULT_VERSION,
    tools=DEFAULT_TOOLS,
)


def _rows(entries: tuple[AgentEntry, ...]) -> dict[str, list[dict]]:
    """Entries as registry table rows (created_* columns are added by the revision that writes them)."""
    rows: dict[str, list[dict]] = {"agent": [], "agent_version": [], "agent_tool": []}
    for a in entries:
        v = a.version
        rows["agent"].append({c: getattr(a, c) for c in AGENT_COLUMNS})
        if v is None:
            continue
        rows["agent_version"].append(
            {
                "agent_id": a.agent_id,
                "version": v.version,
                "prompt_name": v.prompt_name,
                "prompt_alias": v.prompt_alias,
                "model_key": v.model_key,
                "judge_model_key": v.judge_model_key,
                "eval_spec": v.eval_spec,
                "guardrails_json": json.dumps(list(v.guardrails)),
                "status": v.status,
                "release_decision_id": v.release_decision_id,
                "notes": v.notes,
            }
        )
        rows["agent_tool"] += [{"agent_id": a.agent_id, "version": v.version, **asdict(t)} for t in a.tools]
    return rows


def seed_rows() -> dict[str, list[dict]]:
    """The default entry as table rows (revision 0009 writes these; created_* columns are added there)."""
    return _rows((DEFAULT_AGENT,))


# ------------------------------------------------------------------ marketplace entries (config, revision 0016)
# Agents of the Agent Registry Marketplace are configuration: an `agent:` block in an evaluation spec,
# config/evals/<use case>.yaml. The agent runs that spec's prompt_name and is evaluated with that spec,
# so an agent and its prompt are one to one by construction. Revision 0016 writes the entries; after an
# edit, `lighthouse platform agents sync` writes them again (another system: change the files, sync).
AGENT_ID = re.compile(r"^[a-z0-9_]{1,100}$")  # same rule as the chat API's agent_id
AGENT_STATUSES = ("draft", "live", "paused", "retired")  # fixed: `runnable` needs "live"
VERSION_STATUSES = ("draft", "published", "retired")
BACKEND_KINDS = ("managed_mcp", "mcp_server", "builtin")
REQUIRED_FEATURES = ("uc_functions", "vector_search", "genie", "none")
_AGENT_KEYS = {
    "agent_id",
    "display_name",
    "description",
    "agent_type",
    "use_case_id",
    "owner_team",
    "risk_tier",
    "status",
    "runtime",
    "interface",
    "version",
    "version_status",
    "prompt_alias",
    "model_key",
    "judge_model_key",
    "guardrails",
    "tools",
    "notes",
}
_TOOL_KEYS = {"tool_name", "label", "purpose", "backend_kind", "required_feature"}


def _text(raw: dict, key: str, where: str, required: bool = False, default: str | None = None) -> str | None:
    value = raw.get(key)
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            raise ConfigurationError(f"{where}: '{key}' is required")
        return default
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        raise ConfigurationError(f"{where}: '{key}' must be text")
    return str(value).strip()


def _choice(raw: dict, key: str, where: str, allowed: tuple[str, ...], default: str | None) -> str | None:
    value = _text(raw, key, where, default=default)
    if value is not None and value not in allowed:
        raise ConfigurationError(f"{where}: '{key}' must be one of {list(allowed)}, not {value!r}")
    return value


def agent_from_config(raw: object, prompt_name: str, spec_name: str, where: str) -> AgentEntry:
    """One `agent:` block -> registry entry. Unknown keys and bad values fail with the file named."""
    if not isinstance(raw, dict):
        raise ConfigurationError(f"{where}: 'agent' must be a mapping")
    options = agent_options()
    unknown = sorted(set(raw) - _AGENT_KEYS)
    if unknown:
        raise ConfigurationError(f"{where}: unknown keys {unknown}; known: {sorted(_AGENT_KEYS)}")
    if "prompt_name" in raw or "eval_spec" in raw:
        raise ConfigurationError(f"{where}: the prompt and evaluation spec are this file's own")
    agent_id = _text(raw, "agent_id", where, required=True)
    if not AGENT_ID.match(agent_id):
        raise ConfigurationError(f"{where}: agent_id {agent_id!r} must match [a-z0-9_] (at most 100 characters)")
    if agent_id == DEFAULT_AGENT_ID:
        raise ConfigurationError(f"{where}: agent_id {agent_id!r} is the built-in default agent (revision 0009)")
    version = raw.get("version", 1)
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise ConfigurationError(f"{where}: 'version' must be a whole number >= 1")
    guardrails = raw.get("guardrails") or []
    if not isinstance(guardrails, list) or not all(isinstance(g, str) and g.strip() for g in guardrails):
        raise ConfigurationError(f"{where}: 'guardrails' must be a list of statements")
    tools = parse_tools(raw.get("tools"), where)
    entry_version = AgentVersion(
        version=version,
        prompt_name=prompt_name,
        prompt_alias=_text(raw, "prompt_alias", where, default="champion"),
        model_key=_text(raw, "model_key", where),
        judge_model_key=_text(raw, "judge_model_key", where),
        eval_spec=spec_name,
        guardrails=tuple(g.strip() for g in guardrails),
        status=_choice(raw, "version_status", where, VERSION_STATUSES, "published"),
        notes=_text(raw, "notes", where, default=f"Marketplace entry from config/evals/{spec_name}.yaml."),
    )
    return AgentEntry(
        agent_id=agent_id,
        display_name=_text(raw, "display_name", where, required=True),
        description=_text(raw, "description", where, default=""),
        agent_type=_choice(raw, "agent_type", where, options.type_codes, options.type_codes[0]),
        use_case_id=_text(raw, "use_case_id", where, default=spec_name),
        owner_team=_text(raw, "owner_team", where),
        risk_tier=_choice(raw, "risk_tier", where, options.tier_codes, None),
        status=_choice(raw, "status", where, AGENT_STATUSES, "draft"),
        current_version=version,
        is_default=False,
        runtime=_text(raw, "runtime", where, required=True),
        interface=_choice(raw, "interface", where, options.app_interfaces, options.app_interfaces[0]),
        version=entry_version,
        tools=tuple(tools),
    )


def parse_tools(raw_tools: object, where: str) -> tuple[AgentTool, ...]:
    """A version's tools (optional): unique [a-z0-9_] names, known kinds; position follows the list."""
    raw_tools = raw_tools or []
    if not isinstance(raw_tools, list):
        raise ConfigurationError(f"{where}: 'tools' must be a list")
    tools = []
    for position, t in enumerate(raw_tools, start=1):
        at = f"{where} tool {position}"
        if not isinstance(t, dict):
            raise ConfigurationError(f"{at}: must be a mapping")
        bad = sorted(set(t) - _TOOL_KEYS)
        if bad:
            raise ConfigurationError(f"{at}: unknown keys {bad}; known: {sorted(_TOOL_KEYS)}")
        name = _text(t, "tool_name", at, required=True)
        if not AGENT_ID.match(name):
            raise ConfigurationError(f"{at}: tool_name {name!r} must match [a-z0-9_]")
        tools.append(
            AgentTool(
                name,
                _text(t, "label", at, required=True),
                _text(t, "purpose", at, default=""),
                _choice(t, "backend_kind", at, BACKEND_KINDS, None) or _missing(at, "backend_kind"),
                _choice(t, "required_feature", at, REQUIRED_FEATURES, "none"),
                position,
            )
        )
    names = [t.tool_name for t in tools]
    if len(names) != len(set(names)):
        raise ConfigurationError(f"{where}: tool names must be unique ({names})")
    return tuple(tools)


def _missing(where: str, key: str):
    raise ConfigurationError(f"{where}: '{key}' is required")


def marketplace_agents(spec_dir: Path | None = None) -> tuple[AgentEntry, ...]:
    """Every `agent:` block in config/evals/*.yaml (sorted by file), checked across files: agent IDs and
    prompts are unique, and no entry takes the default agent's ID or prompt (one agent : one prompt)."""
    from ..rubric import SPEC_DIR

    folder = Path(spec_dir or SPEC_DIR)
    entries: list[AgentEntry] = []
    for path in sorted(folder.glob("*.yaml")):
        where = f"config/evals/{path.name} agent"
        try:
            spec = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError) as exc:
            raise ConfigurationError(f"Cannot read evaluation spec {path.name}") from exc
        if not isinstance(spec, dict) or spec.get("agent") is None:
            continue
        prompt = spec.get("prompt_name")
        if not isinstance(prompt, str) or not prompt.strip():
            raise ConfigurationError(f"{where}: the spec has no prompt_name for the agent to run")
        entries.append(agent_from_config(spec["agent"], prompt.strip(), str(spec.get("name") or path.stem), where))
    for label, key in (("agent_id", lambda e: e.agent_id), ("prompt", lambda e: e.version.prompt_name)):
        seen: dict[str, int] = {}
        for e in (DEFAULT_AGENT, *entries):
            seen[key(e)] = seen.get(key(e), 0) + 1
        twice = sorted(k for k, n in seen.items() if n > 1)
        if twice:
            raise ConfigurationError(
                f"config/evals: {label} used by more than one agent: {twice} (an agent and its prompt are one to one)"
            )
    return tuple(entries)


def marketplace_rows(spec_dir: Path | None = None) -> dict[str, list[dict]]:
    """The marketplace entries as table rows (revision 0016 and `platform agents sync` write these)."""
    return _rows(marketplace_agents(spec_dir))


KEYS = {
    "agent": ("agent_id",),
    "agent_version": ("agent_id", "version"),
    "agent_tool": ("agent_id", "version", "tool_name"),
}
COLUMNS = {"agent": AGENT_COLUMNS, "agent_version": VERSION_COLUMNS, "agent_tool": TOOL_COLUMNS}
TABLES = ("agent", "agent_version", "agent_tool")


def insert_missing_sql(table: str, row: dict, schema: str, quote: Callable[[object], str], now: str) -> str:
    """INSERT ... SELECT ... WHERE NOT EXISTS on the table's key: re-runnable, never overwrites (every dialect)."""
    columns = COLUMNS[table] + ["created_by", "created_at"] + (["updated_at"] if table == "agent" else [])
    values = [quote(row[c]) for c in COLUMNS[table]] + [quote(SEED_USER), now] + ([now] if table == "agent" else [])
    key = " AND ".join(f"{k} = {quote(row[k])}" for k in KEYS[table])
    return (
        f"INSERT INTO {schema}.{table} ({', '.join(columns)})\nSELECT {', '.join(values)}\n"
        f"WHERE NOT EXISTS (SELECT 1 FROM {schema}.{table} WHERE {key})"
    )


def update_agent_sql(row: dict, schema: str, quote: Callable[[object], str], at) -> list[str]:
    """The agent row follows its configuration as a new SCD2 version, only when something differs (ADR-037;
    versions and their tools are history: never rewritten). A retired agent stays retired."""
    from .scd2 import Scd2Change

    changes = [c for c in AGENT_COLUMNS if c != "agent_id"]
    differs = " OR ".join(f"{c} IS DISTINCT FROM {quote(row[c])}" for c in changes)
    values = {c: row[c] for c in changes} | {"updated_at": at, "is_active": row["status"] != "retired"}
    change = Scd2Change(f"{schema}.agent", {"agent_id": row["agent_id"]}, AGENT_TABLE_COLUMNS, quote)
    return change.statements(values, at, only_if=f"status <> 'retired' AND ({differs})")


def insert_agent_sql(row: dict, schema: str, quote: Callable[[object], str], at) -> str:
    """A configured agent not registered yet, as its first SCD2 version (``insert_missing_sql`` is revision 0016's)."""
    from .scd2 import new_row

    values = {c: row[c] for c in AGENT_COLUMNS} | {
        "created_by": SEED_USER,
        "created_at": at,
        "updated_at": at,
        **new_row(at, row["status"]),
    }
    columns = list(values)
    return (
        f"INSERT INTO {schema}.agent ({', '.join(columns)})\nSELECT {', '.join(quote(values[c]) for c in columns)}\n"
        f"WHERE NOT EXISTS (SELECT 1 FROM {schema}.agent WHERE agent_id = {quote(row['agent_id'])})"
    )


class AgentRegistrySync:
    """`lighthouse platform agents sync`: writes the configured marketplace agents into the registry tables.
    New agents, versions and tools are inserted; an agent's own row (name, owner, status, current version,
    ...) is updated to its configuration; an existing version is never rewritten (raise `version` instead).
    An agent taken out of the files stays registered (history): retire it with `status: retired` first."""

    def __init__(self, schema: str, logger: logging.Logger, dialect):
        self.schema, self.logger, self.dialect = schema, logger, dialect

    def statements(self, entries: tuple[AgentEntry, ...]) -> list[tuple[str, str]]:
        """Versions and tools first, the agent rows last: a reader never sees current_version pointing at a
        version that is not there yet (Databricks has no transaction around them)."""
        from .scd2 import change_time

        rows, q, now, at = _rows(entries), self.dialect.literal, self.dialect.now(), change_time()
        listed = []
        for table in ("agent_version", "agent_tool"):
            listed += [(f"{table}_inserted", insert_missing_sql(table, r, self.schema, q, now)) for r in rows[table]]
        listed += [("agent_inserted", insert_agent_sql(r, self.schema, q, at)) for r in rows["agent"]]
        for r in rows["agent"]:  # copy (counted as "updated"), then make it current (not counted)
            copy, flip = update_agent_sql(r, self.schema, q, at)
            listed += [("updated", copy), ("", flip)]
        return listed

    def missing(self, engine, entries: tuple[AgentEntry, ...]) -> tuple[AgentEntry, ...]:
        """The configured agents that are not registered yet."""
        from sqlalchemy import text

        with engine.connect() as connection:
            known = {row[0] for row in connection.execute(text(f"SELECT agent_id FROM {self.schema}.agent"))}
        return tuple(e for e in entries if e.agent_id not in known)

    def sync(self, engine, entries: tuple[AgentEntry, ...]) -> dict[str, int]:
        from sqlalchemy import text

        counts: dict[str, int] = {}
        if self.dialect.transactional_ddl:  # Postgres: all or nothing, even on an autocommit engine
            engine = engine.execution_options(isolation_level="READ COMMITTED")
        with engine.begin() as connection:  # Databricks: statement by statement (re-runnable)
            for label, sql in self.statements(entries):
                result = connection.execute(text(sql.replace(":", "\\:")))  # ':' in text is not a bind parameter
                if label:
                    counts[label] = counts.get(label, 0) + max(int(getattr(result, "rowcount", 0) or 0), 0)
        self.logger.info("agent_registry_synced", extra={"agents": len(entries), **counts})
        return counts


def shared_prompts(entries: list[AgentEntry]) -> dict[str, list[str]]:
    """Prompts used by more than one agent's current version. An agent and its prompt are one to one,
    so this is empty in a consistent registry; the marketplace flags any entry listed here."""
    users: dict[str, list[str]] = {}
    for e in entries:
        if e.version is not None:
            users.setdefault(e.version.prompt_name, []).append(e.agent_id)
    return {prompt: agents for prompt, agents in users.items() if len(agents) > 1}


def entries_from_rows(agents: list[dict], versions: list[dict], tools: list[dict]) -> list[AgentEntry]:
    """Registry rows -> entries with their current version and its tools (default first, then by name)."""
    by_version = {(r["agent_id"], int(r["version"])): r for r in versions}
    tools_of: dict[tuple[str, int], list[AgentTool]] = {}
    for t in tools:
        tools_of.setdefault((t["agent_id"], int(t["version"])), []).append(
            AgentTool(
                t["tool_name"],
                t["label"],
                t.get("purpose") or "",
                t["backend_kind"],
                t.get("required_feature") or "none",
                int(t.get("position") or 0),
            )
        )
    entries = []
    for a in agents:
        current = int(a["current_version"]) if a.get("current_version") is not None else None
        row = by_version.get((a["agent_id"], current)) if current is not None else None
        version = None
        if row:
            version = AgentVersion(
                int(row["version"]),
                row["prompt_name"],
                row.get("prompt_alias") or "champion",
                row.get("model_key"),
                row.get("judge_model_key"),
                row.get("eval_spec"),
                tuple(json.loads(row.get("guardrails_json") or "[]")),
                row.get("status") or "published",
                row.get("release_decision_id"),
                row.get("notes"),
            )
        entries.append(
            AgentEntry(
                a["agent_id"],
                a["display_name"],
                a.get("description") or "",
                a.get("agent_type") or "assistant",
                a.get("use_case_id"),
                a.get("owner_team"),
                a.get("risk_tier"),
                a.get("status") or "draft",
                current,
                bool(a.get("is_default")),
                a.get("runtime") or "",
                a.get("interface") or "chat",
                version,
                tuple(sorted(tools_of.get((a["agent_id"], current), []), key=lambda t: t.position)),
                org_id=a.get("org_id"),
                owner_principal_id=a.get("owner_principal_id"),
                retired_at=str(a["retired_at"]) if a.get("retired_at") else None,
                retired_by=a.get("retired_by"),
            )
        )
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
        except Exception as exc:  # tables missing (behind 0009), warehouse asleep, no access, bad rows
            self.logger.warning("agent_registry_unavailable", extra={"error_type": type(exc).__name__})
            return [DEFAULT_AGENT], {
                "source": "built-in",
                "detail": f"The agent registry could not be read ({type(exc).__name__}); showing the built-in default entry.",
            }
        if not entries:
            return [DEFAULT_AGENT], {
                "source": "built-in",
                "detail": "The agent registry is empty; showing the built-in default entry until revision 0009 is applied.",
            }
        return entries, {"source": "registry", "detail": None}

    def get(self, agent_id: str) -> AgentEntry | None:
        return next((e for e in self.entries()[0] if e.agent_id == agent_id), None)
