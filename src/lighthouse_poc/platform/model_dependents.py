"""Who depends on a model (MM2): what of the platform uses one model of the catalog, and whether that stops retiring it.

Five kinds of things use a model:

- ``agent``: an agent that is not retired, with the model as its own model or judge, or with no model of its own while
  the app's default is this model (it follows the default; said so);
- ``default``: the app's default model (an app setting), the profile's default app and judge models, the embeddings
  model of the knowledge index (it stops retiring while the index holds chunks embedded with it, X-124);
- ``configuration``: a saved evaluation configuration that is not archived, running or judging with the model;
- ``published_prompt``: the published prompt version an agent runs, whose approval run used the model
  (``prompt_release.model_key``).

The Catalog's retire refusal (:func:`retire_refusal`, ``why_not_retire``) is read from the same rows, so the page that
lists them and the refusal always agree. Only app chat models can be replaced by an upgrade (MM-D7): a judge or an
embeddings model is listed with a note saying why not. A part that could not be read is named in ``missing``: a
shorter list is never passed off as the whole one.
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Iterable, Sequence

AGENT, DEFAULT, CONFIGURATION, PUBLISHED_PROMPT = "agent", "default", "configuration", "published_prompt"
KINDS = (AGENT, DEFAULT, CONFIGURATION, PUBLISHED_PROMPT)

# what the thing uses the model as
MODEL, JUDGE, FOLLOWS_DEFAULT, MODEL_AND_JUDGE = "model", "judge", "follows_default", "model_and_judge"
DEFAULT_CHAT, DEFAULT_APP, DEFAULT_JUDGE, EMBEDDINGS = "default_chat", "default_app", "default_judge", "embeddings"

# parts that may be missing from an answer
AGENTS, CONFIGURATIONS, PUBLISHED_PROMPTS, KNOWLEDGE_INDEX = (
    "agents",
    "configurations",
    "published_prompts",
    "knowledge_index",
)

NOT_REPLACED = {
    JUDGE: "A judge is not replaced by an upgrade: another judge would change every score.",
    MODEL_AND_JUDGE: "A judge is not replaced by an upgrade: another judge would change every score.",
    DEFAULT_JUDGE: "A judge is not replaced by an upgrade: another judge would change every score.",
    EMBEDDINGS: "An embeddings model is not replaced by an upgrade: another one needs a new index.",
}
BLOCKING_DEFAULTS = (DEFAULT_CHAT, DEFAULT_APP, DEFAULT_JUDGE)  # the defaults retiring has always refused
# the embeddings model also refuses, but only while the knowledge index uses it (X-124): see ``default_dependents``


@dataclass(frozen=True)
class Defaults:
    """The models the platform uses when nothing else is chosen."""

    chat: str | None = None  # app setting default_model: an agent without a model of its own follows it
    app: str | None = None  # profile default app model
    judge: str | None = None  # profile default judge model
    embeddings: str | None = None  # the knowledge index's embeddings model

    def keys(self) -> tuple[str, ...]:
        """The defaults retiring refuses (as ``why_not_retire`` always did)."""
        return tuple(k for k in (self.chat, self.app, self.judge) if k)


@dataclass(frozen=True)
class Dependent:
    """One thing that uses the model."""

    kind: str
    id: str
    name: str
    used_as: str
    use_case_id: str | None = None
    org_id: str | None = None  # None: the whole platform (a default)
    owner_id: str | None = None  # principal ID; the API turns it into a name
    owner_team: str | None = None
    version: str | None = None
    agent_id: str | None = None  # a published prompt: the agent that runs it
    blocks_retire: bool = False

    @property
    def replaceable(self) -> bool:
        return self.used_as not in NOT_REPLACED

    @property
    def note(self) -> str | None:
        return NOT_REPLACED.get(self.used_as)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self) | {"replaceable": self.replaceable, "note": self.note}


@dataclass
class Found:
    """What uses a model, and which parts could not be read."""

    model_key: str
    rows: list[Dependent] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)

    def counts(self) -> dict[str, int]:
        return {k: sum(r.kind == k for r in self.rows) for k in KINDS}


def _uses(key: str, model: str | None, judge: str | None) -> str | None:
    if model == key and judge == key:
        return MODEL_AND_JUDGE
    return MODEL if model == key else JUDGE if judge == key else None


def default_dependents(key: str, defaults: Defaults, index_uses: bool = False) -> list[Dependent]:
    """The defaults that are the model. ``index_uses``: the knowledge index holds chunks embedded with it, so its
    embeddings row stops retiring (X-124); without an index (embeddings skipped) it is listed only."""
    named = {
        DEFAULT_CHAT: (defaults.chat, "App default model"),
        DEFAULT_APP: (defaults.app, "Default model of this environment"),
        DEFAULT_JUDGE: (defaults.judge, "Default judge"),
        EMBEDDINGS: (defaults.embeddings, "Embeddings model of the knowledge index"),
    }
    return [
        Dependent(
            DEFAULT,
            used_as,
            label,
            used_as,
            blocks_retire=used_as in BLOCKING_DEFAULTS or (used_as == EMBEDDINGS and index_uses),
        )
        for used_as, (model, label) in named.items()
        if model == key
    ]


def agent_dependents(key: str, agents: Iterable[Any], default_chat: str | None) -> list[Dependent]:
    """Agents that are not retired and use the model; one without a model of its own follows the app's default."""
    found = []
    for a in agents:
        if a.retired or a.version is None:
            continue
        used_as = _uses(key, a.version.model_key, a.version.judge_model_key)
        if used_as is None and not a.version.model_key and default_chat == key:
            used_as = FOLLOWS_DEFAULT
        if used_as is None:
            continue
        found.append(
            Dependent(
                AGENT,
                a.agent_id,
                a.display_name,
                used_as,
                use_case_id=a.use_case_id,
                org_id=a.org_id,
                owner_id=a.owner_principal_id,
                owner_team=a.owner_team,
                version=str(a.current_version) if a.current_version is not None else None,
                blocks_retire=used_as != FOLLOWS_DEFAULT,  # the default's own row stops it
            )
        )
    return found


def configuration_dependents(key: str, rows: Iterable[dict]) -> list[Dependent]:
    """Configurations (not archived) that run or judge with the model: retiring it stops them from running."""
    found = []
    for row in rows:
        try:
            models = [str(m) for m in json.loads(row.get("models") or "[]")]
        except (TypeError, ValueError):
            models = []
        used_as = _uses(key, key if key in models else None, row.get("judge_model"))
        if used_as is not None:
            found.append(
                Dependent(
                    CONFIGURATION,
                    str(row["config_id"]),
                    str(row.get("name") or row["config_id"]),
                    used_as,
                    use_case_id=row.get("use_case_id"),
                    org_id=row.get("org_id"),
                    owner_id=row.get("created_by"),
                )
            )
    return found


def release_dependents(rows: Iterable[dict], agents: dict[str, Any]) -> list[Dependent]:
    """Published prompt versions approved on the model, one per organization, prompt and version; the agents that
    run them give the organization, so they are read only with the registry."""
    found: dict[tuple, Dependent] = {}
    for row in rows:
        agent = agents.get(row["agent_id"])
        if agent is None or agent.retired:
            continue  # its agent is gone: nothing runs this release
        name, version = str(row["prompt_name"]), str(row.get("prompt_version") or "")
        if (agent.org_id, name, version) in found:
            continue
        found[(agent.org_id, name, version)] = Dependent(
            PUBLISHED_PROMPT,
            f"{name}@{version}",
            name,
            MODEL,
            use_case_id=agent.use_case_id,
            org_id=agent.org_id,
            owner_id=agent.owner_principal_id,
            owner_team=agent.owner_team,
            version=version,
            agent_id=agent.agent_id,
        )
    return list(found.values())


def retire_refusal(key: str, rows: Iterable[Dependent]) -> str | None:
    """Why the model has to stay, or None: read from the rows the page lists (``blocks_retire``)."""
    blocking = [r for r in rows if r.blocks_retire]
    if any(r.kind == DEFAULT and r.used_as != EMBEDDINGS for r in blocking):
        return f"{key} is a default model. Choose another default first."
    if any(r.kind == DEFAULT for r in blocking):  # set in the environment's profile, not in the app (X-124)
        return (
            f"{key} is the embeddings model of the knowledge index, and knowledge search uses it. "
            "An administrator changes it in the environment's settings, together with a new index."
        )
    users = sorted({r.name for r in blocking if r.kind == AGENT})
    if users:
        more = f" and {len(users) - 3} more" if len(users) > 3 else ""
        return f"{key} is used by {', '.join(users[:3])}{more}. Give these agents another model first."
    return None


class ModelDependents:
    """Reads what uses a model. ``agents`` gives (entries, info) as ``AgentRegistry.entries`` does; ``query`` runs a
    named query of ``queries``. Nothing here filters by organization: the caller shows a person only their own rows,
    while the retire check counts every organization."""

    def __init__(
        self,
        query: Callable[[str], list[dict]] | None,
        queries: Any,
        agents: Callable[[], tuple[Sequence[Any], dict]],
        defaults: Callable[[], Defaults],
        logger: logging.Logger,
    ):
        self._query, self._queries, self._agents, self._defaults, self.logger = (
            query,
            queries,
            agents,
            defaults,
            logger,
        )

    def _read(self, name: str, *args: Any) -> list[dict] | None:
        if self._query is None:
            return []  # no platform tables in this environment: nothing of this kind exists
        try:
            return self._query(getattr(self._queries, name)(*args))
        except Exception as exc:  # tables missing, warehouse asleep: named in ``missing``, never "nothing there"
            self.logger.warning("model_dependents_not_read", extra={"what": name, "error_type": type(exc).__name__})
            return None

    def index_uses(self, key: str) -> bool | None:
        """Whether the knowledge index holds chunks embedded with the model (X-124); None: it could not be read."""
        chunks = self._read("knowledge_index_uses", key)
        if chunks is None:
            return None
        return bool(chunks) and int(chunks[0].get("chunks") or 0) > 0

    def of(self, key: str) -> Found:
        found = Found(key)
        defaults = self._defaults()
        index_uses = self.index_uses(key) if defaults.embeddings == key else False
        if index_uses is None:
            found.missing.append(KNOWLEDGE_INDEX)
        found.rows += default_dependents(key, defaults, bool(index_uses))
        entries, info = self._agents()
        registry = info.get("source") == "registry"
        if registry:
            found.rows += agent_dependents(key, entries, defaults.chat)
        else:
            found.missing.append(AGENTS)
        configs = self._read("eval_config_dependents")
        if configs is None:
            found.missing.append(CONFIGURATIONS)
        else:
            found.rows += configuration_dependents(key, configs)
        releases = self._read("model_releases", key) if registry else None  # the agents say whose they are
        if releases is None:
            found.missing.append(PUBLISHED_PROMPTS)
        else:
            found.rows += release_dependents(releases, {a.agent_id: a for a in entries})
        self.logger.info(
            "model_dependents_read",
            extra={"model_key": key, "count": len(found.rows), "unreadable": ",".join(found.missing) or None},
        )
        return found
