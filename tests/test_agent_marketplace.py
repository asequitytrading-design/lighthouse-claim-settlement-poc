"""Agent Registry Marketplace: agents configured in config/evals/*.yaml (one prompt per agent), the
checks on that configuration, the sync SQL, the feature switch and the two API routes."""

import logging
from types import SimpleNamespace

import pytest
import yaml

from lighthouse_poc.exceptions import ConfigurationError
from lighthouse_poc.platform.agent_registry import (
    DEFAULT_AGENT,
    AgentRegistrySync,
    marketplace_agents,
    marketplace_rows,
    seed_rows,
    shared_prompts,
)
from lighthouse_poc.platform.dialect import DatabricksDialect, PostgresDialect

LOG = logging.getLogger("test")
MINIMAL = {
    "agent_id": "a_one",
    "display_name": "A one",
    "runtime": "elsewhere.a_one",
    "tools": [{"tool_name": "t1", "label": "T1", "backend_kind": "builtin"}],
}


def _spec(folder, name, prompt="p_" + "x", agent=None, **extra):
    body = {"name": name, "adapter": "chat_prompt", "prompt_name": prompt, **extra}
    if agent is not None:
        body["agent"] = agent
    (folder / f"{name}.yaml").write_text(yaml.safe_dump(body), encoding="utf-8")


# ---------------------------------------------------------------- shipped configuration
def test_shipped_specs_configure_agents_each_on_its_own_prompt():
    entries = marketplace_agents()
    assert [e.agent_id for e in entries] == [
        "claim_evidence_request",
        "claim_intake_triage",  # sorted by file
        "studio_records",
        "studio_scorers",
    ]
    for e in entries:
        spec = yaml.safe_load(open(f"config/evals/{e.version.eval_spec}.yaml", encoding="utf-8"))
        assert e.version.prompt_name == spec["prompt_name"] and e.current_version == e.version.version == 1
        assert not e.is_default and not e.runnable  # listed in the marketplace, not opened
        assert [t.position for t in e.tools] == list(range(1, len(e.tools) + 1))
    assert shared_prompts([DEFAULT_AGENT, *entries]) == {}  # agent : prompt is one to one
    assert entries[0].version.model_key is None and entries[1].version.model_key == "small"


def test_the_studio_opens_on_the_use_cases_page_and_never_in_the_chat():
    from dataclasses import replace

    for e in (e for e in marketplace_agents() if e.agent_id.startswith("studio_")):
        assert e.opens_in == "use_case" and not e.runnable  # the chat API refuses it
        assert replace(e, status="paused").opens_in is None
        assert replace(e, interface="chat").opens_in is None  # this runtime has no chat
        assert e.as_dict()["opens_in"] == "use_case"
    assert DEFAULT_AGENT.opens_in == "chat" and DEFAULT_AGENT.runnable


def test_shipped_agents_name_models_of_the_model_catalog():
    from lighthouse_poc.platform.model_catalog import load_model_catalog

    keys = {m.key for m in load_model_catalog()}
    for e in marketplace_agents():
        assert {k for k in (e.version.model_key, e.version.judge_model_key) if k} <= keys


def test_default_entry_rows_are_unchanged_by_the_marketplace():
    assert [r["agent_id"] for r in seed_rows()["agent"]] == ["claims_copilot"]  # revision 0009 writes the same
    assert len(seed_rows()["agent_tool"]) == 4
    rows = marketplace_rows()
    assert len(rows["agent"]) == len(rows["agent_version"]) == 4 and len(rows["agent_tool"]) == 6


def test_evaluation_specs_still_load_with_an_agent_block():
    from lighthouse_poc.rubric import load_spec

    assert load_spec("claim_intake_triage").name == "claim_intake_triage"
    assert load_spec("claim_evidence_request").name == "claim_evidence_request"


# ---------------------------------------------------------------- configuration checks (edge cases)
def test_specs_without_an_agent_block_and_an_empty_folder_give_no_agents(tmp_path):
    assert marketplace_agents(tmp_path) == ()
    _spec(tmp_path, "plain")
    assert marketplace_agents(tmp_path) == ()


def test_defaults_fill_what_a_minimal_block_leaves_out(tmp_path):
    _spec(tmp_path, "uc_one", prompt="p_one", agent=MINIMAL)
    (e,) = marketplace_agents(tmp_path)
    assert (e.status, e.agent_type, e.interface, e.use_case_id, e.version.prompt_alias) == (
        "draft",
        "assistant",
        "chat",
        "uc_one",
        "champion",
    )
    assert e.version.eval_spec == "uc_one" and e.tools[0].required_feature == "none"


@pytest.mark.parametrize(
    "change, message",
    [
        ({"agent_id": "Bad-Id"}, "must match"),
        ({"agent_id": "x" * 101}, "must match"),
        ({"agent_id": "claims_copilot"}, "built-in default agent"),
        ({"display_name": ""}, "'display_name' is required"),
        ({"runtime": None}, "'runtime' is required"),
        ({"status": "on"}, "'status' must be one of"),
        ({"agent_type": "bot"}, "'agent_type' must be one of"),
        ({"risk_tier": "extreme"}, "'risk_tier' must be one of"),
        ({"interface": "voice"}, "'interface' must be one of"),
        ({"version": 0}, "'version' must be a whole number"),
        ({"version": True}, "'version' must be a whole number"),
        ({"version": "2"}, "'version' must be a whole number"),
        ({"guardrails": "be nice"}, "'guardrails' must be a list"),
        ({"guardrails": [""]}, "'guardrails' must be a list"),
        ({"tools": {"t": 1}}, "'tools' must be a list"),
        ({"tools": ["t1"]}, "must be a mapping"),
        ({"tools": [{"tool_name": "t1", "label": "T"}]}, "'backend_kind' is required"),
        ({"tools": [{"tool_name": "t1", "label": "T", "backend_kind": "rest"}]}, "'backend_kind' must be one of"),
        ({"tools": [{"tool_name": "t1", "label": "T", "backend_kind": "builtin", "url": "x"}]}, "unknown keys"),
        ({"tools": [{"tool_name": "t1", "label": "T", "backend_kind": "builtin"}] * 2}, "tool names must be unique"),
        ({"prompt_name": "other"}, "unknown keys"),  # the prompt is the spec's own: never set twice
        ({"display_nme": "typo"}, "unknown keys"),
        ({"display_name": ["a"]}, "must be text"),
    ],
)
def test_a_bad_agent_block_fails_with_the_file_named(tmp_path, change, message):
    _spec(tmp_path, "uc_one", prompt="p_one", agent={**MINIMAL, **change})
    with pytest.raises(ConfigurationError, match=message) as caught:
        marketplace_agents(tmp_path)
    assert "uc_one.yaml" in str(caught.value) or "config/evals" in str(caught.value)


def test_agent_block_that_is_not_a_mapping_or_has_no_prompt(tmp_path):
    _spec(tmp_path, "uc_one", prompt="p_one", agent=["x"])
    with pytest.raises(ConfigurationError, match="must be a mapping"):
        marketplace_agents(tmp_path)
    _spec(tmp_path, "uc_one", prompt="", agent=MINIMAL)
    with pytest.raises(ConfigurationError, match="no prompt_name"):
        marketplace_agents(tmp_path)
    (tmp_path / "uc_one.yaml").write_text("agent: [unclosed", encoding="utf-8")
    with pytest.raises(ConfigurationError, match="Cannot read"):
        marketplace_agents(tmp_path)


def test_one_agent_per_prompt_and_unique_ids_across_files(tmp_path):
    _spec(tmp_path, "uc_one", prompt="p_same", agent=MINIMAL)
    _spec(tmp_path, "uc_two", prompt="p_same", agent={**MINIMAL, "agent_id": "a_two"})
    with pytest.raises(ConfigurationError, match=r"prompt used by more than one agent: \['p_same'\]"):
        marketplace_agents(tmp_path)
    _spec(tmp_path, "uc_two", prompt="p_two", agent=MINIMAL)  # same agent_id in two files
    with pytest.raises(ConfigurationError, match=r"agent_id used by more than one agent: \['a_one'\]"):
        marketplace_agents(tmp_path)
    _spec(tmp_path, "uc_two", prompt="claim_settlement_review", agent={**MINIMAL, "agent_id": "a_two"})
    with pytest.raises(ConfigurationError, match="claim_settlement_review"):  # the default agent's prompt
        marketplace_agents(tmp_path)


def test_shared_prompts_flags_two_agents_on_one_prompt():
    from dataclasses import replace

    triage = next(e for e in marketplace_agents() if e.agent_id == "claim_intake_triage")
    twin = replace(triage, agent_id="intake_twin")
    assert shared_prompts([triage, twin, DEFAULT_AGENT]) == {
        "claim_intake_triage": ["claim_intake_triage", "intake_twin"]
    }


# ---------------------------------------------------------------- sync SQL
def test_sync_statements_update_the_agent_and_insert_missing_versions_and_tools():
    entries = marketplace_agents()
    for dialect in (PostgresDialect(), DatabricksDialect()):
        sql = AgentRegistrySync("c.mkt", LOG, dialect).statements(entries)
        labels = [label for label, _ in sql]
        assert labels.count("updated") == 4 and labels.count("agent_tool_inserted") == 6
        update = dict(sql)["updated"]  # SCD2 (ADR-037): a new version of the row when it differs
        assert update.startswith("INSERT INTO c.mkt.agent (") and "IS DISTINCT FROM" in update
        assert "status <> 'retired'" in update and "is_current = TRUE" in update  # a retired agent stays retired
        assert labels.count("") == 4 and all(
            s.startswith("UPDATE c.mkt.agent SET is_current") for label, s in sql if label == ""
        )
        new_agents = [s for label, s in sql if label == "agent_inserted"]
        assert all("valid_from" in s and "is_current" in s for s in new_agents)
        inserts = [s for label, s in sql if label.endswith("_inserted")]
        assert all("WHERE NOT EXISTS (SELECT 1 FROM c.mkt." in s for s in inserts)
        assert not any("UPDATE c.mkt.agent_version" in s or "UPDATE c.mkt.agent_tool" in s for _, s in sql)


def test_sync_escapes_colons_so_text_is_never_a_bind_parameter():
    seen = []

    class Connection:
        def execute(self, statement):
            seen.append(str(statement))
            return SimpleNamespace(rowcount=1)

    class Engine:
        def execution_options(self, **_):
            return self

        def begin(self):
            class Ctx:
                def __enter__(self_inner):
                    return Connection()

                def __exit__(self_inner, *a):
                    return False

            return Ctx()

    counts = AgentRegistrySync("c.mkt", LOG, PostgresDialect()).sync(Engine(), marketplace_agents())
    assert counts["agent_inserted"] == 4 and counts["updated"] == 4
    assert any("Non-decision boundary: never" in s for s in seen)  # ':text' survives as text


# ---------------------------------------------------------------- feature switch and settings
def test_marketplace_routes_belong_to_their_own_feature():
    from lighthouse_poc.features import Features, KNOWN_FEATURES

    on = Features({n: True for n in KNOWN_FEATURES})
    assert on.feature_for_path("/api/agents/marketplace") == "agent_marketplace"
    assert on.feature_for_path("/api/agents/marketplace/x/prompt") == "agent_marketplace"
    assert on.feature_for_path("/api/agents") == "agents_old"
    assert on.feature_for_path("/api/agents/marketplacex") == "agents_old"  # a prefix match, not a substring
    assert on.feature_for_path("/api/chat") == "agents" and on.feature_for_path("/api/sessions/s1") == "agents"
    only_market_off = Features({**on.state, "agent_marketplace": False})
    assert only_market_off.blocks("/api/agents/marketplace") == "agent_marketplace"
    assert only_market_off.blocks("/api/agents") is None
    only_old_off = Features({**on.state, "agents_old": False})
    assert only_old_off.blocks("/api/agents") == "agents_old"
    assert all(
        only_old_off.blocks(p) is None
        for p in (
            "/api/agents/marketplace",
            "/api/agents/marketplace/options",
            "/api/chat",
            "/api/sessions",
            "/api/cache",
        )
    )
    chat_off = Features({**on.state, "agents": False})
    assert chat_off.blocks("/api/chat") == "agents" and chat_off.blocks("/api/agents/marketplace") is None


def test_switching_off_the_old_page_breaks_nothing_else():
    """agents_old off: the earlier list answers "turned off"; the Agent Registry, its form and chat stay."""
    from dataclasses import replace

    from fastapi.testclient import TestClient

    from lighthouse_poc.api.app import create_app
    from lighthouse_poc.features import KNOWN_FEATURES, Features

    client, _ = _client([DEFAULT_AGENT])
    services = client.services
    object.__setattr__(
        services,
        "settings",
        replace(services.settings, features=Features({**{n: True for n in KNOWN_FEATURES}, "agents_old": False})),
    )
    off = TestClient(create_app(services))
    assert off.get("/api/agents").status_code == 404
    assert off.get("/api/agents/marketplace").status_code == 200
    assert off.get("/api/agents/marketplace/options").status_code == 200
    assert off.get("/api/sessions").status_code == 200
    assert off.get("/api/health").json()["features"]["agents_old"] is False


@pytest.mark.parametrize("raw, expected", [(None, 8.0), ("", 8.0), ("  ", 8.0), ("2.5", 2.5), ("300", 300.0)])
def test_prompt_lookup_timeout_setting(raw, expected):
    from lighthouse_poc.api.settings import AppSettings

    env = {} if raw is None else {"LIGHTHOUSE_PROMPT_LOOKUP_TIMEOUT": raw}
    assert AppSettings.from_env(env).prompt_lookup_timeout_s == expected


@pytest.mark.parametrize("raw", ["0", "-1", "301", "nan", "inf", "soon"])
def test_prompt_lookup_timeout_setting_refuses_nonsense(raw):
    from lighthouse_poc.api.settings import AppSettings

    with pytest.raises(ConfigurationError, match="LIGHTHOUSE_PROMPT_LOOKUP_TIMEOUT"):
        AppSettings.from_env({"LIGHTHOUSE_PROMPT_LOOKUP_TIMEOUT": raw})


# ---------------------------------------------------------------- API
@pytest.fixture(autouse=True)
def _no_usage_recording(monkeypatch):
    monkeypatch.setenv("LIGHTHOUSE_RECORD_USAGE", "false")


def _client(entries=None, timeout=8.0):
    from dataclasses import replace

    from test_api_registry import _client as registry_client

    client, store, _, _ = registry_client()
    services = client.services
    if entries is not None:
        services._agent_registry = SimpleNamespace(
            entries=lambda: (list(entries), {"source": "registry", "detail": None}),
            get=lambda agent_id: next((e for e in entries if e.agent_id == agent_id), None),
        )
    object.__setattr__(services, "settings", replace(services.settings, prompt_lookup_timeout_s=timeout))
    return client, store


def test_list_never_calls_the_prompt_registry():
    client, _ = _client([DEFAULT_AGENT, *marketplace_agents()])

    def down(*_a, **_k):
        raise AssertionError("the list must not call the Prompt Registry")

    client.services.registry_service.versions = down
    client.services.registry_service.champion = down
    body = client.get("/api/agents/marketplace").json()
    assert [a["id"] for a in body["agents"]] == [
        "claims_copilot",
        "claim_evidence_request",
        "claim_intake_triage",
        "studio_records",
        "studio_scorers",
    ]
    studio = body["agents"][4]  # shows the model the studio really runs
    assert (studio["default_model"], studio["model_source"]) == (
        client.services.profile.default_app_model,
        "environment default",
    )
    assert studio["default_model_routed"] and studio["opens_in"] == "use_case"
    triage = body["agents"][2]
    assert triage["prompt"] == {
        "name": triage["prompt_name"],
        "short_name": "claim_intake_triage",
        "alias": "champion",
        "shared_with": [],
    }
    assert triage["runtime"] == "lighthouse_poc.agents.claim_intake_triage" and not triage["runnable"]
    assert "published_version" not in triage and body["shared_prompts"] == {} and body["prompt_lookup_timeout_s"] == 8.0


def test_prompt_route_shows_the_version_the_alias_points_to():
    from test_api_registry import NAME

    client, store = _client([DEFAULT_AGENT])
    body = client.get("/api/agents/marketplace/claims_copilot/prompt").json()
    prompt = body["prompt"]
    assert body["error"] is None and prompt["name"] == NAME and prompt["registered"]
    assert (
        prompt["published_version"] is None and prompt["shown_version"] == prompt["latest_version"]
    )  # nothing published
    store.alias["champion"] = 1
    client.services.registry_service._cache.clear()
    prompt = client.get("/api/agents/marketplace/claims_copilot/prompt").json()["prompt"]
    assert prompt["published_version"] == prompt["alias_version"] == prompt["shown_version"] == "1"
    assert prompt["shown_status"] == "published" and prompt["template"] == "System prompt v1. Return JSON only."


def test_prompt_route_follows_an_alias_other_than_champion():
    from dataclasses import replace

    candidate = replace(DEFAULT_AGENT, version=replace(DEFAULT_AGENT.version, prompt_alias="candidate"))
    client, store = _client([candidate])
    store.versions[1].aliases = ["candidate"]  # the agent runs v1; v2 is published
    store.alias["champion"] = 2
    prompt = client.get("/api/agents/marketplace/claims_copilot/prompt").json()["prompt"]
    assert prompt["alias"] == "candidate" and prompt["alias_version"] == "1" and prompt["shown_version"] == "1"
    assert prompt["published_version"] == "2"


def test_prompt_route_for_a_prompt_not_registered_here():
    client, _ = _client([*marketplace_agents()])
    body = client.get("/api/agents/marketplace/claim_intake_triage/prompt").json()
    assert body["error"] is None and body["prompt"]["registered"] is False and body["prompt"]["template"] is None


def test_prompt_route_answers_within_its_time_limit_when_the_registry_hangs():
    import threading

    release = threading.Event()
    client, _ = _client([DEFAULT_AGENT], timeout=0.2)
    client.services.registry_service.versions = lambda name: release.wait(30) and []
    try:
        body = client.get("/api/agents/marketplace/claims_copilot/prompt").json()
        assert not release.is_set()  # answered while the registry was still hanging
    finally:
        release.set()
    assert body["error"]["code"] == "prompt_registry_slow" and "0.2 s" in body["error"]["detail"]
    assert body["prompt"]["alias"] == "champion"


def test_prompt_route_reports_an_unreachable_registry_without_raw_text():
    from lighthouse_poc.exceptions import PromptRegistryError

    client, _ = _client([DEFAULT_AGENT])

    def broken(name):
        raise PromptRegistryError("connection refused at http://secret-host:5000")

    client.services.registry_service.versions = broken
    body = client.get("/api/agents/marketplace/claims_copilot/prompt").json()
    assert body["error"]["code"] == "prompt_registry_unavailable" and "secret-host" not in str(body)


def test_prompt_route_for_unknown_bad_and_versionless_agents():
    from dataclasses import replace

    client, _ = _client(
        [
            DEFAULT_AGENT,
            replace(
                DEFAULT_AGENT, agent_id="no_version", version=None, current_version=None, tools=(), is_default=False
            ),
        ]
    )
    assert client.get("/api/agents/marketplace/nobody/prompt").status_code == 404
    assert client.get("/api/agents/marketplace/Bad-Id/prompt").status_code == 422
    assert client.get("/api/agents/marketplace/no_version/prompt").json() == {
        "agent_id": "no_version",
        "prompt": None,
        "error": None,
    }
    listed = {a["id"]: a for a in client.get("/api/agents/marketplace").json()["agents"]}
    assert listed["no_version"]["prompt"] is None and listed["no_version"]["tools"] == []


def test_list_flags_a_registry_that_breaks_one_agent_per_prompt():
    from dataclasses import replace

    twin = replace(DEFAULT_AGENT, agent_id="copilot_twin", is_default=False)
    client, _ = _client([DEFAULT_AGENT, twin])
    body = client.get("/api/agents/marketplace").json()
    assert body["shared_prompts"] == {"claim_settlement_review": ["claims_copilot", "copilot_twin"]}
    assert {a["id"]: a["prompt"]["shared_with"] for a in body["agents"]} == {
        "claims_copilot": ["copilot_twin"],
        "copilot_twin": ["claims_copilot"],
    }


def test_switching_off_the_marketplace_leaves_the_agent_registry_alone():
    from dataclasses import replace

    from lighthouse_poc.api.app import create_app
    from lighthouse_poc.features import KNOWN_FEATURES, Features
    from fastapi.testclient import TestClient

    client, _ = _client([DEFAULT_AGENT])
    services = client.services
    object.__setattr__(
        services,
        "settings",
        replace(
            services.settings, features=Features({**{n: True for n in KNOWN_FEATURES}, "agent_marketplace": False})
        ),
    )
    off = TestClient(create_app(services))
    assert off.get("/api/agents/marketplace").status_code == 404
    assert off.get("/api/agents/marketplace/claims_copilot/prompt").status_code == 404
    assert off.get("/api/agents").status_code == 200
    assert off.get("/api/health").json()["features"]["agent_marketplace"] is False


def test_a_stuck_lookup_runs_on_a_daemon_thread_and_frees_its_slot(monkeypatch):
    import threading
    from dataclasses import replace

    from lighthouse_poc.api import system_routes as app_module

    calls, entered, release = [], threading.Event(), threading.Event()

    def stuck(name):
        calls.append(threading.current_thread().daemon)
        entered.set()
        release.wait(30)  # held by the test, not by a clock
        return []

    client, _ = _client([DEFAULT_AGENT], timeout=0.1)
    slots = threading.BoundedSemaphore(1)
    monkeypatch.setattr(app_module, "_LOOKUP_SLOTS", slots)
    client.services.registry_service.versions = stuck
    url = "/api/agents/marketplace/claims_copilot/prompt"
    try:
        assert client.get(url).json()["error"]["code"] == "prompt_registry_slow"
        assert entered.wait(5) and calls == [True]  # a daemon: never delays the app's shutdown
        assert client.get(url).json()["error"]["code"] == "prompt_registry_slow"
        assert calls == [True]  # the one slot is taken: answered without a second lookup
    finally:
        release.set()
    assert slots.acquire(timeout=5)  # the stuck lookup ended and freed its slot
    slots.release()
    client.services.registry_service.versions = lambda name: []
    # this lookup answers at once; a busy machine must not turn that into a time-out
    object.__setattr__(client.services, "settings", replace(client.services.settings, prompt_lookup_timeout_s=30))
    assert client.get(url).json()["error"] is None


# ------------------------------------------------------------------ access control (enforce mode)
def test_marketplace_lists_only_the_active_orgs_agents():
    from tests.test_access_agents import Person, _agents_app

    app, _, _ = _agents_app()
    ap = Person(app, "ap-viewer")
    assert [a["id"] for a in ap.get("/api/agents/marketplace").json()["agents"]] == ["claims_copilot"]
    gb = Person(app, "gb-admin", org="group-benefits")
    assert [a["id"] for a in gb.get("/api/agents/marketplace").json()["agents"]] == ["dental_copilot"]


def test_another_orgs_agent_prompt_answers_like_an_unknown_agent():
    from tests.test_access_agents import Person, _agents_app

    app, _, _ = _agents_app()
    ap = Person(app, "ap-viewer")
    assert ap.get("/api/agents/marketplace/dental_copilot/prompt").status_code == 404
    assert ap.get("/api/agents/marketplace/no_such_agent/prompt").status_code == 404


def test_marketplace_routes_declare_agent_view():
    from lighthouse_poc.api.permissions import rule_for

    assert rule_for("GET", "/api/agents/marketplace").permission == "agent.view"
    assert rule_for("GET", "/api/agents/marketplace/{agent_id}/prompt").permission == "agent.view"


def test_a_lookup_frees_the_slot_it_took_not_the_pool_in_place_when_it_ends(monkeypatch):
    import threading

    from lighthouse_poc.api import system_routes

    first, later, release = threading.BoundedSemaphore(1), threading.BoundedSemaphore(1), threading.Event()
    monkeypatch.setattr(system_routes, "_LOOKUP_SLOTS", first)
    with pytest.raises(system_routes.LookupTimeout):
        system_routes._within(0.05, release.wait, 30)
    monkeypatch.setattr(system_routes, "_LOOKUP_SLOTS", later)  # as a test does while an earlier lookup still runs
    release.set()
    assert first.acquire(timeout=5)  # its own slot is free again
    assert later.acquire(blocking=False) and not later.acquire(blocking=False)  # the other pool is untouched
