"""X-89 and X-90: a registered agent runs with its own prompt, model and tools, built the same way in the app and in a
worker service, and the Claims Copilot is built as before."""

from __future__ import annotations

import logging
from dataclasses import replace
from types import SimpleNamespace

import pytest
from test_agent_core import _Model, _Tool, _turn
from test_api import _client, _events

from lighthouse_poc import chat_jobs
from lighthouse_poc.agents import runtimes
from lighthouse_poc.agents.claims_copilot import agent as claims
from lighthouse_poc.agents.core.agent import Agent, AgentConfig
from lighthouse_poc.agents.core.tools import ToolResult
from lighthouse_poc.config import load_profile
from lighthouse_poc.platform.agent_registry import DEFAULT_AGENT, RUNTIMES, AgentTool, AgentVersion
from lighthouse_poc.platform.app_config import AppConfig

LOG = logging.getLogger("test")
LETTERS = "tests.letters_runtime"
PROMPTS = {"letters_intake": "You sort incoming policyholder letters."}
LETTER_AGENT = replace(
    DEFAULT_AGENT,
    agent_id="letters_agent",
    display_name="Letters agent",
    use_case_id="letters",
    is_default=False,
    runtime=LETTERS,
    version=AgentVersion(1, "letters_intake", model_key="large"),
    tools=(AgentTool("lookup_letter", "Letter", "Reads a letter.", "builtin", "none", 1),),
)


@pytest.fixture
def letters():
    """A second runtime: it builds its agent from the registry entry alone."""
    model = _Model([_turn(calls=[("lookup_letter", {})]), _turn("The letter asks for a new address.")])
    asked_for: list[str] = []
    letter = _Tool("lookup_letter", ToolResult("lookup_letter", "ok", {"letter": "move"}, "one letter"))

    def build(entry, deps):
        def models(key):
            asked_for.append(key)
            return model

        return Agent(
            AgentConfig(entry.agent_id, PROMPTS[entry.version.prompt_name], default_model=entry.version.model_key),
            {tool.tool_name: letter for tool in entry.tools},
            models,
            deps.logger,
        )

    runtimes.register(runtimes.AgentRuntime(LETTERS, "chat", build))
    yield SimpleNamespace(model=model, asked_for=asked_for, tool=letter)
    runtimes.unregister(LETTERS)


def _registry(*entries):
    by_id = {e.agent_id: e for e in entries}
    return SimpleNamespace(entries=lambda: (list(entries), {"source": "registry"}), get=by_id.get)


def _chat(client, agent_id, message):
    response = client.post("/api/chat", json={"message": message, "agent_id": agent_id})
    return _events(response)


def test_a_second_agent_answers_with_its_own_prompt_model_and_tools(letters):
    client, copilot, _ = _client()
    client.services._agent_registry = _registry(DEFAULT_AGENT, LETTER_AGENT)

    events = _chat(client, "letters_agent", "What does this letter ask?")

    assert [e["text"] for e in events if e["type"] == "answer"] == ["The letter asks for a new address."]
    messages, tools = letters.model.seen[0]
    assert messages[0] == {"role": "system", "content": "You sort incoming policyholder letters."}
    assert tools == ["lookup_letter"] and letters.tool.calls == [{}]
    assert letters.asked_for == ["large"]
    # the claims copilot is still its own agent
    assert [e["text"] for e in _chat(client, "claims_copilot", "hello") if e["type"] == "answer"]
    assert len(letters.model.seen) == 2


def test_the_second_agent_does_not_need_the_claims_copilot_to_be_buildable(letters, monkeypatch):
    """A deployment without the claims tools still runs its other agents."""
    from lighthouse_poc.exceptions import ConfigurationError

    def broken(*args, **kwargs):
        raise ConfigurationError("the claims tools are not set up here")

    monkeypatch.setattr(claims, "build_copilot", broken)
    client, _, _ = _client()
    client.services.chats._copilot_factory, client.services.chats._copilot = None, None
    client.services._agent_registry = _registry(DEFAULT_AGENT, LETTER_AGENT)

    events = _chat(client, "letters_agent", "What does this letter ask?")

    assert [e["text"] for e in events if e["type"] == "answer"] == ["The letter asks for a new address."]


def test_a_registered_runtime_is_runnable_and_unknown_ones_are_not(letters):
    assert LETTER_AGENT.runnable and RUNTIMES[LETTERS] == "chat"
    assert not replace(LETTER_AGENT, runtime="tests.nobody").runnable


# ------------------------------------------------------------------ the Claims Copilot is built as before
def _built_with(monkeypatch):
    seen: list[dict] = []
    monkeypatch.setattr(claims, "build_copilot", lambda profile, logger, **kwargs: seen.append(kwargs) or object())
    return seen


def test_the_default_entry_is_built_from_the_app_settings_alone(monkeypatch):
    seen = _built_with(monkeypatch)
    cache = object()
    config = AppConfig(
        default_model="small", grounding_check="off", semantic_cache="on", cache_threshold="0.9", genie="off"
    )
    deps = runtimes.AgentDeps(load_profile("local", env={}), LOG, config, cache)
    runtimes.build_agent(DEFAULT_AGENT, deps)
    assert seen == [
        {
            "cache": cache,
            "default_model": "small",
            "cache_threshold": 0.9,
            "grounding": False,
            "portfolio": False,
            "prompt_name": None,  # the profile's prompt, as before
            "allowed_tools": {"get_claim_case", "search_guidance", "ask_portfolio", "draft_handoff"},
        }
    ]


def test_an_entry_with_its_own_model_prompt_and_tools_gets_them(monkeypatch):
    seen = _built_with(monkeypatch)
    entry = replace(
        DEFAULT_AGENT,
        version=replace(DEFAULT_AGENT.version, model_key="large", prompt_name="other_review"),
        tools=DEFAULT_AGENT.tools[:1],
    )
    deps = runtimes.AgentDeps(load_profile("local", env={}), LOG, AppConfig(default_model="small"))
    runtimes.build_agent(entry, deps)
    assert seen[0]["default_model"] == "large" and seen[0]["allowed_tools"] == {"get_claim_case"}
    assert seen[0]["prompt_name"].endswith("other_review")


def test_the_tools_of_the_copilot_are_limited_to_the_registered_ones():
    case = _Tool("get_claim_case", ToolResult("get_claim_case", "ok", {}, ""))
    guide = _Tool("search_guidance", ToolResult("search_guidance", "ok", {}, ""))

    def built(allowed):
        return claims.build_copilot(
            load_profile("local", env={}),
            LOG,
            tools={"get_claim_case": case, "search_guidance": guide},
            model_factory=lambda k: None,
            assistant_factory=lambda: None,
            allowed_tools=allowed,
        )

    assert set(built(None).tools) == {"get_claim_case", "search_guidance", "draft_handoff"}
    assert set(built({"get_claim_case"}).tools) == {"get_claim_case"}


# ------------------------------------------------------------------ the pool
def test_an_agent_is_rebuilt_when_its_entry_or_the_saved_settings_change(letters):
    held = {"entry": LETTER_AGENT, "config": AppConfig()}
    pool = runtimes.AgentPool(
        load_profile("local", env={}), LOG, lambda agent_id: held["entry"], lambda: held["config"]
    )
    first = pool.get("letters_agent")
    assert pool.get("letters_agent") is first
    held["config"] = AppConfig(genie="off")
    second = pool.get("letters_agent")
    assert second is not first
    held["entry"] = replace(LETTER_AGENT, version=AgentVersion(2, "letters_intake", model_key="small"))
    assert pool.get("letters_agent").config.default_model == "small"


def test_an_agent_nobody_registered_is_refused():
    pool = runtimes.AgentPool(load_profile("local", env={}), LOG, lambda agent_id: None, AppConfig)
    with pytest.raises(runtimes.AgentUnavailable):
        pool.get("nobody")


# ------------------------------------------------------------------ a worker service (X-90)
def test_a_worker_service_builds_agents_with_the_settings_saved_in_the_app(monkeypatch):
    seen = _built_with(monkeypatch)
    saved = [
        {"config_key": "default_model", "config_value": "medium"},
        {"config_key": "grounding_check", "config_value": "off"},
        {"config_key": "semantic_cache", "config_value": "on"},
        {"config_key": "genie", "config_value": "off"},
    ]

    def query(sql):
        return saved if "app_config" in sql else []  # no registry rows: the built-in default entry

    import lighthouse_poc.platform.runtime as platform_runtime
    import lighthouse_poc.sessions.factory as sessions

    cache = object()
    monkeypatch.setattr(platform_runtime, "platform_sql", lambda profile, logger: (query, None))
    monkeypatch.setattr(sessions, "make_store", lambda mode, path, logger: ("store", cache, mode))
    monkeypatch.setenv("LIGHTHOUSE_SESSION_STORE", "postgres")
    chat_jobs.use_runtime(None)

    profile = load_profile("local-postgres", env={"LIGHTHOUSE_PG_DSN": "postgresql://x@localhost/x"})
    store, agent_of = chat_jobs.runtime(profile, LOG)
    agent_of("claims_copilot")

    assert store == "store"
    assert seen[0]["default_model"] == "medium" and seen[0]["cache"] is cache
    assert seen[0]["grounding"] is False and seen[0]["portfolio"] is False


def test_a_worker_service_opens_one_database_engine_however_long_it_runs(monkeypatch):
    import lighthouse_poc.platform.runtime as platform_runtime

    opened: list[int] = []
    monkeypatch.setattr(platform_runtime, "platform_sql", lambda p, log: opened.append(1) or (lambda sql: [], None))
    _built_with(monkeypatch)
    now = [0.0]
    monkeypatch.setattr(runtimes.time, "monotonic", lambda: now[0])
    profile = load_profile("local-postgres", env={"LIGHTHOUSE_PG_DSN": "postgresql://x@localhost/x"})
    pool = runtimes.pool_from_platform(profile, LOG)
    for minute in range(5):
        now[0] = minute * 61.0
        pool.get("claims_copilot")
    assert len(opened) == 1
