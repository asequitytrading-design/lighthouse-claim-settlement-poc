"""Create, edit and retire agents from the Agent Registry Marketplace (tables of revision 0009, SCD2 since 0019).

The form's choices come from configuration and the platform, never from code lists:
  type, risk tier        config/agent_options.yaml (with how to choose a risk tier)
  status                 the registry's statuses (wording in the same file)
  model / judge model    config/model_catalog.yaml: models with the app / judge role, not retired
  evaluation spec        config/evals/*.yaml; the spec that evaluates a prompt gives its guardrails
  prompt                 the Prompt Registry; the alias an agent runs is the published one (@champion)
  owner team             the signed-in person's active organization (access control, ADR-028)

Rules (checked here, whatever the client sends):
  * the agent ID is generated (``agt_`` + 10 letters/digits) and never changes;
  * an agent and its prompt are one to one: a prompt another agent runs cannot be chosen;
  * a version is history: changing what it is made of (prompt, model, judge, spec, guardrails, tools,
    notes) needs a higher version number; the agent's own fields (name, status, ...) change in place;
  * agents are retired, never deleted (ADR-037): every change to the agent row is a new SCD2 version of it;
    retired is final (no edit, no second retire) and the built-in default agent (Claims Copilot) is not retired.
SQL is built through the profile's dialect; versions and tools are written before the agent row, so a
reader never sees an agent pointing at a version that is not there.
"""
from __future__ import annotations

import re
import secrets
import string
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable, Iterable

import yaml

from ..exceptions import ConfigurationError, LighthouseError
from .agent_options import AgentOptions
from .agent_registry import (AGENT_COLUMNS, AGENT_ID, AGENT_STATUSES, AGENT_TABLE_COLUMNS, DEFAULT_AGENT_ID,
                             RUNTIMES, TOOL_COLUMNS, VERSION_COLUMNS, AgentEntry, AgentVersion, _rows, parse_tools)
from .scd2 import Scd2Change, change_time, new_row, retire_values

PUBLISHED_ALIAS = "champion"                 # the alias an agent runs: the released prompt version (ADR-010)
NEW_ID = re.compile(r"^agt_[a-z0-9]{10}$")
INTERFACE = re.compile(r"^[a-z][a-z0-9_]{0,29}$")
LIMITS = {"display_name": 120, "description": 1000, "runtime": 200, "notes": 1000, "guardrail": 300,
          "guardrails": 20, "tools": 20, "version": 100_000}
VERSION_FIELDS = ("prompt_name", "prompt_alias", "model_key", "judge_model_key", "eval_spec", "guardrails", "notes")


class AgentFormInvalid(LighthouseError):
    """The form has errors; ``fields`` maps each field to what is wrong with it."""

    def __init__(self, fields: dict[str, str]):
        super().__init__("; ".join(f"{k}: {v}" for k, v in fields.items()))
        self.fields = fields


class AgentChangeRefused(LighthouseError):
    """A change the registry's rules do not allow (version history, the default agent)."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def new_agent_id(taken: Iterable[str], token: Callable[[], str] | None = None) -> str:
    """``agt_`` + 10 random lowercase letters and digits, not used yet."""
    alphabet = string.ascii_lowercase + string.digits
    token = token or (lambda: "".join(secrets.choice(alphabet) for _ in range(10)))
    used = set(taken)
    for _ in range(20):
        candidate = f"agt_{token()}"
        if candidate not in used:
            return candidate
    raise ConfigurationError("could not generate a free agent ID")


# ------------------------------------------------------------------ choices from configuration
@dataclass(frozen=True)
class SpecChoice:
    name: str
    prompt_name: str | None
    guardrails: tuple[str, ...]

    def as_dict(self) -> dict:
        return {"name": self.name, "prompt_name": self.prompt_name, "guardrails": list(self.guardrails)}


def _gate_statement(gate: dict) -> str | None:
    kind, name = gate.get("type"), gate.get("name") or gate.get("type")
    if kind == "json_object":
        return "Output must be a single JSON object"
    if kind == "required_fields" and gate.get("fields"):
        return "Output must include the fields: " + ", ".join(str(f) for f in gate["fields"])
    if kind == "field_equals" and gate.get("field"):
        return f"{gate['field']} must always be \"{gate.get('value')}\""
    return f"Hard gate {name} must pass" if name else None


def spec_guardrails(spec: dict) -> tuple[str, ...]:
    """What an evaluation spec enforces, as statements: its blocking hard gates, then its judge guidelines."""
    out: list[str] = []
    for gate in spec.get("hard_gates") or []:
        if isinstance(gate, dict) and (line := _gate_statement(gate)):
            out.append(line)
    judges = spec.get("judges") or {}
    for line in (judges.get("guidelines") if isinstance(judges, dict) else None) or []:
        if isinstance(line, str) and line.strip():
            out.append(" ".join(line.split()))
    return tuple(dict.fromkeys(out))


def eval_spec_choices(spec_dir: Path | None = None) -> tuple[SpecChoice, ...]:
    from ..rubric import SPEC_DIR
    choices = []
    for path in sorted(Path(spec_dir or SPEC_DIR).glob("*.yaml")):
        try:
            spec = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError) as exc:
            raise ConfigurationError(f"Cannot read evaluation spec {path.name}") from exc
        if isinstance(spec, dict):
            prompt = spec.get("prompt_name")
            choices.append(SpecChoice(str(spec.get("name") or path.stem),
                                      prompt.strip() if isinstance(prompt, str) and prompt.strip() else None,
                                      spec_guardrails(spec)))
    return tuple(choices)


def model_choices(role: str, routed: Iterable[str], aliases: dict[str, str] | None = None) -> list[dict]:
    """Catalog models with ``role`` (app | judge) that are not retired, marked when not routed here. ``value`` is
    what the form stores: the model's alias when it has one (ADR-040), else its key."""
    from ..platform.model_catalog import load_model_catalog
    here, aliases = set(routed), aliases or {}
    return [{"key": m.key, "alias": aliases.get(m.key), "value": aliases.get(m.key) or m.key, "status": m.status,
             "family": m.family, "routed": m.key in here}
            for m in load_model_catalog() if role in m.roles and m.status != "retired"]


# ------------------------------------------------------------------ the form
@dataclass(frozen=True)
class FormContext:
    """What a submitted form is checked against (collected by the API for one request)."""
    options: AgentOptions
    app_models: frozenset[str]
    judge_models: frozenset[str]
    specs: frozenset[str]
    prompts: frozenset[str] | None          # None: the Prompt Registry could not be read
    prompt_owner: dict[str, str]            # prompt -> agent whose current version runs it


def _s(raw: dict, key: str) -> str:
    value = raw.get(key)
    if value is None:
        return ""
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return "\0invalid"
    return str(value).strip()


def agent_from_form(raw: object, agent_id: str, owner_team: str, ctx: FormContext,
                    existing: AgentEntry | None = None) -> AgentEntry:
    """A submitted form -> registry entry; every problem is reported at once, by field."""
    if not isinstance(raw, dict):
        raise AgentFormInvalid({"form": "must be an object"})
    errors: dict[str, str] = {}

    def text(key: str, limit: int) -> str:
        value = _s(raw, key)
        if value == "\0invalid":
            errors[key] = "must be text"
        elif not value:
            errors[key] = "is required"
        elif len(value) > limit:
            errors[key] = f"at most {limit} characters"
        elif any(ord(c) < 32 and c not in "\n\t" for c in value):
            errors[key] = "contains control characters"
        return value

    def choice(key: str, allowed: Iterable[str], label: str) -> str:
        value = _s(raw, key)
        if not value:
            errors[key] = "is required"
        elif value not in set(allowed):
            errors[key] = f"choose one of the listed {label}"
        return value

    name = text("display_name", LIMITS["display_name"])
    description = text("description", LIMITS["description"])
    agent_type = choice("agent_type", ctx.options.type_codes, "types")
    status = choice("status", [s for s in AGENT_STATUSES if s != "retired"], "statuses")   # retire with Retire (ADR-037)
    risk_tier = choice("risk_tier", ctx.options.tier_codes, "risk tiers")
    use_case = _s(raw, "use_case_id")
    if not use_case:
        errors["use_case_id"] = "is required"
    elif not AGENT_ID.match(use_case):
        errors["use_case_id"] = "lowercase letters, digits and _ only (at most 100)"

    version = raw.get("current_version")
    if isinstance(version, str) and version.strip().isdigit():
        version = int(version.strip())
    if isinstance(version, bool) or not isinstance(version, int) or not 1 <= version <= LIMITS["version"]:
        errors["current_version"] = "a whole number from 1"
        version = 0

    runs_here = raw.get("runs_in_app")
    if not isinstance(runs_here, bool):
        errors["runs_in_app"] = "choose yes or no"
    runtime = text("runtime", LIMITS["runtime"])
    interface = _s(raw, "interface")
    if runs_here is True:
        if runtime and runtime not in RUNTIMES:
            errors["runtime"] = "an agent that runs in this app needs one of this app's runtimes"
        if interface not in ctx.options.app_interfaces:
            errors["interface"] = f"an agent that runs in this app opens in {', '.join(ctx.options.app_interfaces)}"
        elif runtime in RUNTIMES and RUNTIMES[runtime] != interface:
            errors["interface"] = f"this runtime opens in {RUNTIMES[runtime]}"
    elif runs_here is False:
        if runtime in RUNTIMES:
            errors["runtime"] = "this is one of this app's runtimes: choose 'Runs in this app: yes'"
        if not INTERFACE.match(interface):
            errors["interface"] = "is required: lowercase letters, digits and _ (at most 30)"

    model = _s(raw, "model_key")
    if model and model not in ctx.app_models:
        errors["model_key"] = "choose a listed model (or the app setting)"
    judge = choice("judge_model_key", ctx.judge_models, "judge models")
    spec = choice("eval_spec", ctx.specs, "evaluation specs")
    prompt = _s(raw, "prompt_name")
    if not prompt:
        errors["prompt_name"] = "is required"
    elif ctx.prompts is not None and prompt not in ctx.prompts:
        errors["prompt_name"] = "is not registered in the Prompt Registry"
    elif ctx.prompt_owner.get(prompt) not in (None, agent_id):
        errors["prompt_name"] = f"agent {ctx.prompt_owner[prompt]} already runs this prompt (one prompt per agent)"
    notes = text("notes", LIMITS["notes"])

    guardrails = raw.get("guardrails")
    if not isinstance(guardrails, list) or not guardrails:
        errors["guardrails"] = "at least one guardrail is required"
        guardrails = []
    elif len(guardrails) > LIMITS["guardrails"]:
        errors["guardrails"] = f"at most {LIMITS['guardrails']}"
    elif not all(isinstance(g, str) and g.strip() and len(g) <= LIMITS["guardrail"] for g in guardrails):
        errors["guardrails"] = f"each guardrail is a statement of at most {LIMITS['guardrail']} characters"
    clean_rails = tuple(dict.fromkeys(" ".join(g.split()) for g in guardrails if isinstance(g, str) and g.strip()))

    tools: tuple = ()
    raw_tools = raw.get("tools") or []
    if isinstance(raw_tools, list) and len(raw_tools) > LIMITS["tools"]:
        errors["tools"] = f"at most {LIMITS['tools']}"
    else:
        try:
            tools = parse_tools([{k: v for k, v in t.items() if v not in (None, "")} if isinstance(t, dict) else t
                                 for t in raw_tools] if isinstance(raw_tools, list) else raw_tools, "tools")
        except ConfigurationError as exc:
            errors["tools"] = str(exc).removeprefix("tools").lstrip(" :")

    if errors:
        raise AgentFormInvalid(errors)
    entry_version = AgentVersion(version=version, prompt_name=prompt, prompt_alias=PUBLISHED_ALIAS,
                                 model_key=model or None, judge_model_key=judge, eval_spec=spec, guardrails=clean_rails,
                                 status="published" if status == "live" else "draft", notes=notes)
    return AgentEntry(agent_id=agent_id, display_name=name, description=description, agent_type=agent_type,
                      use_case_id=use_case, owner_team=owner_team, risk_tier=risk_tier, status=status,
                      current_version=version, is_default=existing.is_default if existing else False,
                      runtime=runtime, interface=interface, version=entry_version, tools=tools,
                      org_id=existing.org_id if existing else None,
                      owner_principal_id=existing.owner_principal_id if existing else None)


def version_changed(old: AgentEntry, new: AgentEntry) -> bool:
    """True when what the version is made of differs (prompt, model, judge, spec, guardrails, notes, tools)."""
    if old.version is None:
        return True
    a, b = old.version, new.version
    from ..config import resolve_model_alias
    same_model = lambda x: (resolve_model_alias(x) or x) if x else x     # an alias and its model are the same (ADR-040)
    differs = lambda f: (same_model(getattr(a, f)) != same_model(getattr(b, f)) if f in ("model_key", "judge_model_key")
                         else getattr(a, f) != getattr(b, f))
    return (any(differs(f) for f in VERSION_FIELDS)
            or [(t.tool_name, t.label, t.purpose, t.backend_kind, t.required_feature) for t in old.tools]
            != [(t.tool_name, t.label, t.purpose, t.backend_kind, t.required_feature) for t in new.tools])


def plan_update(old: AgentEntry, new: AgentEntry, versions: list[int]) -> bool:
    """Whether the update writes a new version; refuses changes that would rewrite history."""
    newest = max(versions, default=0)
    if new.current_version == old.current_version:
        if version_changed(old, new):
            raise AgentChangeRefused(
                "version_is_history",
                f"Version {old.current_version} is already registered and is never rewritten. To change the prompt, "
                f"model, judge, evaluation spec, guardrails, tools or notes, set the current version to "
                f"{newest + 1} or higher.")
        return False
    if new.current_version in versions:
        raise AgentChangeRefused(
            "version_exists",
            f"Version {new.current_version} is already registered for this agent. Use {newest + 1} or higher for a new "
            f"version, or keep {old.current_version}.")
    if new.current_version < newest:
        raise AgentChangeRefused(
            "version_too_low",
            f"A new version must be higher than the newest registered one ({newest}). Use {newest + 1} or higher.")
    return True


# ------------------------------------------------------------------ SQL (dialect-built)
class AgentWriter:
    """Statements for one change, in a safe order for warehouses without transactions."""

    def __init__(self, schema: str, dialect, clock=change_time):
        self.schema, self.q, self.now, self.clock = schema, dialect.literal, dialect.now(), clock

    def _insert(self, table: str, row: dict, extra: dict) -> str:
        cols = list(row) + list(extra)
        values = [self.q(row[c]) for c in row] + list(extra.values())
        return f"INSERT INTO {self.schema}.{table} ({', '.join(cols)}) VALUES ({', '.join(values)})"

    def _version_rows(self, entry: AgentEntry, actor: str) -> list[str]:
        rows = _rows((entry,))
        made = {"created_by": self.q(actor), "created_at": self.now}
        return ([self._insert("agent_version", {c: r[c] for c in VERSION_COLUMNS}, made) for r in rows["agent_version"]]
                + [self._insert("agent_tool", {c: r[c] for c in TOOL_COLUMNS}, made) for r in rows["agent_tool"]])

    def _change(self, agent_id: str) -> Scd2Change:
        return Scd2Change(f"{self.schema}.agent", {"agent_id": agent_id}, AGENT_TABLE_COLUMNS, self.q)

    def create(self, entry: AgentEntry, actor: str) -> list[str]:
        at = self.clock()
        row = {c: getattr(entry, c) for c in AGENT_COLUMNS}
        agent = self._insert("agent", {**row, "org_id": entry.org_id, "owner_principal_id": entry.owner_principal_id,
                                       **new_row(at, entry.status)},
                             {"created_by": self.q(actor), "created_at": self.q(at), "updated_at": self.q(at)})
        return self._version_rows(entry, actor) + [agent]

    def update(self, entry: AgentEntry, new_version: bool, actor: str) -> list[str]:
        """The agent's own fields as a new SCD2 version of its row (the previous one is closed, never rewritten)."""
        at = self.clock()
        changes = {c: getattr(entry, c) for c in AGENT_COLUMNS if c not in ("agent_id", "is_default")}
        values = {**changes, "updated_at": at, "is_active": entry.status != "retired",
                  **({"retired_at": at, "retired_by": actor[:200] or None} if entry.status == "retired" else {})}
        return (self._version_rows(entry, actor) if new_version else []) + self._change(entry.agent_id).statements(values, at)

    def retire(self, agent_id: str, actor: str) -> list[str]:
        """Retire: a new current version with status retired, is_active FALSE and retired_at (ADR-037); its versions
        and tools stay as they are. Nothing is deleted."""
        at = self.clock()
        return self._change(agent_id).statements(retire_values(actor, at), at, only_if="status <> 'retired'")


def refuse_retire(entry: AgentEntry, protect_default: bool = True) -> None:
    """Retired is final, and the registry's default agent is never retired (Home and links open it) unless
    config/lifecycle.yaml says otherwise (retire.protected.default_agent)."""
    if entry.retired:
        raise AgentChangeRefused("already_retired", f"{entry.display_name} is already retired. Retired agents stay "
                                 "retired and are kept for history.")
    if protect_default and (entry.is_default or entry.agent_id == DEFAULT_AGENT_ID):
        raise AgentChangeRefused("default_agent", f"{entry.display_name} is the registry's default agent and cannot "
                                 "be retired: Home and links without an agent open it.")


def refuse_retired_edit(entry: AgentEntry) -> None:
    if entry.retired:
        raise AgentChangeRefused("retired", f"{entry.display_name} is retired. Retired agents stay retired and cannot "
                                 "be edited; create a new agent instead.")


def with_owner(entry: AgentEntry, org_id: str | None, principal_id: str | None) -> AgentEntry:
    return replace(entry, org_id=org_id, owner_principal_id=principal_id)
