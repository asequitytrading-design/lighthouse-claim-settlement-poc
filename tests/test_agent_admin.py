"""Agent Registry Marketplace: create, edit and retire agents (platform/agent_admin.py, api/marketplace_admin.py)."""

import logging
from dataclasses import replace
from types import SimpleNamespace

import pytest

from lighthouse_poc.exceptions import ConfigurationError
from lighthouse_poc.platform.agent_admin import (
    AgentChangeRefused,
    AgentFormInvalid,
    AgentWriter,
    FormContext,
    agent_from_form,
    eval_spec_choices,
    model_choices,
    new_agent_id,
    plan_update,
    refuse_retire,
    refuse_retired_edit,
    spec_guardrails,
)
from lighthouse_poc.platform.agent_options import agent_options, load_agent_options
from lighthouse_poc.platform.agent_registry import DEFAULT_AGENT, marketplace_agents
from lighthouse_poc.platform.dialect import DatabricksDialect, PostgresDialect

LOG = logging.getLogger("test")
FORM = {
    "display_name": "Claim Document Checker",
    "description": "Lists documents a claim file still needs.",
    "agent_type": "extractor",
    "status": "draft",
    "current_version": 1,
    "use_case_id": "claim_document_check",
    "risk_tier": "medium",
    "runs_in_app": False,
    "runtime": "claims-doc-service",
    "interface": "api",
    "model_key": "small",
    "judge_model_key": "judge",
    "eval_spec": "claim_intake_triage",
    "prompt_name": "doc_check",
    "guardrails": ["Never decides a claim"],
    "notes": "First version.",
    "tools": [
        {
            "tool_name": "get_claim_case",
            "label": "Case file",
            "purpose": "Reads one case.",
            "backend_kind": "managed_mcp",
            "required_feature": "uc_functions",
        }
    ],
}


def _ctx(prompts=("doc_check", "claim_settlement_review"), owner=None):
    return FormContext(
        options=agent_options(),
        app_models=frozenset({"small", "medium"}),
        judge_models=frozenset({"judge"}),
        specs=frozenset(s.name for s in eval_spec_choices()),
        prompts=frozenset(prompts) if prompts is not None else None,
        prompt_owner=owner if owner is not None else {"claim_settlement_review": "claims_copilot"},
    )


# ------------------------------------------------------------------ options (configuration)
def test_shipped_options_have_five_types_three_tiers_and_the_fixed_statuses():
    o = agent_options()
    assert o.type_codes == ("assistant", "workflow", "extractor", "knowledge", "reviewer")
    assert o.tier_codes == ("low", "medium", "high") and len(o.factors) == 4 and o.how_to_choose
    assert [s.code for s in o.statuses] == ["draft", "live", "paused", "retired"] and o.app_interfaces == (
        "chat",
        "use_case",
    )


def test_every_configured_agent_uses_a_configured_type_and_tier():
    o = agent_options()
    for e in (DEFAULT_AGENT, *marketplace_agents()):
        assert e.agent_type in o.type_codes and e.risk_tier in o.tier_codes


@pytest.mark.parametrize(
    "edit, message",
    [
        (lambda d: d.update(statuses=d["statuses"][:3]), "statuses must be exactly"),
        (lambda d: d["types"].append(dict(d["types"][0])), "codes must be unique"),
        (lambda d: d["types"][0].update(code="Not Valid"), "must be"),
        (lambda d: d["risk_tiers"].pop("how_to_choose"), "how_to_choose"),
        (lambda d: d.update(app_interfaces=[]), "app_interfaces"),
        (lambda d: d["risk_tiers"]["factors"][0].pop("high"), "risk factor 1"),
    ],
)
def test_a_broken_options_file_fails_with_the_file_named(tmp_path, edit, message):
    import yaml
    from lighthouse_poc.platform.agent_options import OPTIONS_FILE

    data = yaml.safe_load(OPTIONS_FILE.read_text())
    edit(data)
    path = tmp_path / "agent_options.yaml"
    path.write_text(yaml.safe_dump(data))
    with pytest.raises(ConfigurationError, match=message):
        load_agent_options(path)


def test_judge_and_app_model_lists_come_from_the_catalog():
    judges = {m["key"]: m for m in model_choices("judge", SimpleNamespace(models={"judge": 1}))}
    assert "judge" in judges and judges["judge"]["routed"]
    assert "small" not in judges and "embed-default" not in judges
    apps = {m["key"] for m in model_choices("app", SimpleNamespace(models={}))}
    assert {"small", "medium"} <= apps and "judge" not in apps


def test_guardrails_of_a_spec_are_its_hard_gates_and_judge_guidelines():
    rails = spec_guardrails(
        {
            "hard_gates": [
                {"name": "j", "type": "json_object"},
                {"name": "f", "type": "required_fields", "fields": ["a", "b"]},
                {"name": "n", "type": "field_equals", "field": "benefit_determination", "value": "Not determined"},
                {"name": "custom", "type": "something_new"},
            ],
            "judges": {"guidelines": ["No advice.", "No advice."]},
        }
    )
    assert rails == (
        "Output must be a single JSON object",
        "Output must include the fields: a, b",
        'benefit_determination must always be "Not determined"',
        "Hard gate custom must pass",
        "No advice.",
    )
    shipped = {s.name: s for s in eval_spec_choices()}
    assert shipped["claim_intake_triage"].prompt_name == "claim_intake_triage"
    assert any("Not determined" in g for g in shipped["claim_intake_triage"].guardrails)


def test_generated_agent_ids_are_alphanumeric_and_free():
    ids = iter(["aaaaaaaaaa", "bbbbbbbbbb"])
    assert new_agent_id({"agt_aaaaaaaaaa"}, token=lambda: next(ids)) == "agt_bbbbbbbbbb"
    generated = new_agent_id(set())
    assert generated.startswith("agt_") and len(generated) == 14 and generated[4:].isalnum() and generated.islower()
    with pytest.raises(ConfigurationError):
        new_agent_id({"agt_x"}, token=lambda: "x")


# ------------------------------------------------------------------ the form
def test_a_complete_form_becomes_an_entry():
    e = agent_from_form(FORM, "agt_abcdefghij", "Benefits Team", _ctx())
    assert (e.agent_id, e.owner_team, e.agent_type, e.risk_tier) == (
        "agt_abcdefghij",
        "Benefits Team",
        "extractor",
        "medium",
    )
    assert e.version.prompt_alias == "champion" and e.version.status == "draft" and not e.runnable
    assert [t.tool_name for t in e.tools] == ["get_claim_case"] and e.version.guardrails == ("Never decides a claim",)
    live = agent_from_form(
        {
            **FORM,
            "status": "live",
            "runs_in_app": True,
            "runtime": "lighthouse_poc.agents.claims_copilot",
            "interface": "chat",
            "model_key": "",
            "tools": [],
        },
        "agt_abcdefghij",
        "T",
        _ctx(),
    )
    assert live.runnable and live.version.status == "published" and live.version.model_key is None and live.tools == ()


def test_every_missing_field_is_reported_at_once_except_tools():
    with pytest.raises(AgentFormInvalid) as caught:
        agent_from_form({"tools": []}, "agt_abcdefghij", "T", _ctx())
    assert set(caught.value.fields) == {
        "display_name",
        "description",
        "agent_type",
        "status",
        "risk_tier",
        "use_case_id",
        "current_version",
        "runs_in_app",
        "runtime",
        "judge_model_key",
        "eval_spec",
        "prompt_name",
        "notes",
        "guardrails",
    }


@pytest.mark.parametrize(
    "change, field, text",
    [
        ({"agent_type": "robot"}, "agent_type", "listed types"),
        ({"status": "on"}, "status", "listed statuses"),
        ({"risk_tier": "extreme"}, "risk_tier", "listed risk tiers"),
        ({"current_version": 0}, "current_version", "whole number"),
        ({"current_version": True}, "current_version", "whole number"),
        ({"use_case_id": "Has Spaces"}, "use_case_id", "lowercase"),
        ({"runs_in_app": "yes"}, "runs_in_app", "yes or no"),
        ({"runs_in_app": True}, "runtime", "this app's runtimes"),
        (
            {"runs_in_app": True, "runtime": "lighthouse_poc.agents.claims_copilot", "interface": "use_case"},
            "interface",
            "this runtime opens in chat",
        ),
        (
            {"runs_in_app": True, "runtime": "lighthouse_poc.agents.claims_copilot", "interface": "api"},
            "interface",
            "opens in chat",
        ),
        ({"runtime": "lighthouse_poc.agents.claims_copilot"}, "runtime", "Runs in this app: yes"),
        ({"interface": "Bad Interface"}, "interface", "lowercase"),
        ({"model_key": "gpt-unknown"}, "model_key", "listed model"),
        ({"judge_model_key": "small"}, "judge_model_key", "listed judge"),
        ({"eval_spec": "nope"}, "eval_spec", "listed evaluation specs"),
        ({"prompt_name": "never_registered"}, "prompt_name", "not registered"),
        ({"prompt_name": "claim_settlement_review"}, "prompt_name", "claims_copilot already runs"),
        ({"guardrails": []}, "guardrails", "at least one"),
        ({"guardrails": ["x" * 301]}, "guardrails", "at most 300"),
        ({"display_name": "x" * 121}, "display_name", "at most 120"),
        ({"notes": "bad\x00text"}, "notes", "control characters"),
        ({"tools": [{"tool_name": "Bad Name", "label": "L", "backend_kind": "builtin"}]}, "tools", "tool_name"),
        ({"tools": [{"tool_name": "t", "label": "L", "backend_kind": "magic"}]}, "tools", "backend_kind"),
        ({"tools": [{"tool_name": "t", "label": "L", "backend_kind": "builtin"}] * 2}, "tools", "unique"),
        ({"tools": [{"tool_name": "t", "label": "L", "backend_kind": "builtin"}] * 21}, "tools", "at most 20"),
    ],
)
def test_bad_values_are_refused_by_field(change, field, text):
    with pytest.raises(AgentFormInvalid) as caught:
        agent_from_form({**FORM, **change}, "agt_abcdefghij", "T", _ctx())
    assert text in caught.value.fields[field]


def test_an_agent_keeps_its_own_prompt_and_an_unreadable_registry_skips_the_registered_check():
    mine = agent_from_form(
        {**FORM, "prompt_name": "claim_settlement_review"}, "claims_copilot", "T", _ctx(), DEFAULT_AGENT
    )
    assert mine.version.prompt_name == "claim_settlement_review" and mine.is_default
    assert agent_from_form({**FORM, "prompt_name": "anything"}, "agt_abcdefghij", "T", _ctx(prompts=None))


# ------------------------------------------------------------------ version history
def _entry(**version):
    return replace(DEFAULT_AGENT, version=replace(DEFAULT_AGENT.version, **version))


def test_update_rules_keep_versions_as_history():
    same = DEFAULT_AGENT
    assert plan_update(same, replace(same, display_name="Renamed", status="paused"), [1]) is False
    with pytest.raises(AgentChangeRefused, match="set the current version to 2"):
        plan_update(same, _entry(model_key="small"), [1])
    with pytest.raises(AgentChangeRefused, match="set the current version to 2"):
        plan_update(same, replace(same, tools=same.tools[:1]), [1])
    with pytest.raises(AgentChangeRefused, match="already registered"):
        plan_update(replace(same, current_version=3), replace(same, current_version=1), [1, 2, 3])
    with pytest.raises(AgentChangeRefused, match="higher than the newest"):
        plan_update(replace(same, current_version=1), replace(same, current_version=2), [1, 3])
    assert plan_update(same, replace(_entry(version=2, model_key="small"), current_version=2), [1]) is True


def test_the_default_agent_is_never_retired_and_retired_is_final():
    with pytest.raises(AgentChangeRefused, match="cannot be retired"):
        refuse_retire(DEFAULT_AGENT)
    other = replace(DEFAULT_AGENT, agent_id="other", is_default=False)
    refuse_retire(other)
    with pytest.raises(AgentChangeRefused, match="already retired"):
        refuse_retire(replace(other, status="retired"))
    with pytest.raises(AgentChangeRefused, match="cannot be edited"):
        refuse_retired_edit(replace(other, status="retired"))


# ------------------------------------------------------------------ SQL
def test_create_writes_versions_and_tools_before_the_agent_and_changes_are_new_scd2_versions():
    w = AgentWriter("cat.dev_ai_marketplace", DatabricksDialect())
    entry = replace(
        agent_from_form(FORM, "agt_abcdefghij", "Benefits Team", _ctx()),
        org_id="group-benefits",
        owner_principal_id="p-1",
    )
    sql = w.create(entry, "p-1")
    assert [s.split()[2] for s in sql] == [
        "cat.dev_ai_marketplace.agent_version",
        "cat.dev_ai_marketplace.agent_tool",
        "cat.dev_ai_marketplace.agent",
    ]
    assert "'group-benefits'" in sql[-1] and "'p-1'" in sql[-1] and "is_current" in sql[-1] and "valid_from" in sql[-1]
    update = w.update(replace(entry, display_name="It's: renamed"), new_version=False, actor="p-1")
    copy, flip = update  # SCD2 (ADR-037): copy the current row, then switch
    assert copy.startswith("INSERT INTO cat.dev_ai_marketplace.agent") and "is_current = TRUE" in copy
    assert DatabricksDialect().literal("It's: renamed") in copy and "SELECT" in copy and "org_id" in copy
    assert flip.startswith("UPDATE cat.dev_ai_marketplace.agent SET is_current = CASE")
    assert len(w.update(entry, new_version=True, actor="p-1")) == 4
    retire = w.retire("agt_abcdefghij", "p-1")
    assert len(retire) == 2 and "'retired'" in retire[0] and "status <> 'retired'" in retire[0]
    assert not any(s.startswith("DELETE") for s in sql + update + retire)  # nothing is ever deleted


# ------------------------------------------------------------------ API (access control off)
@pytest.fixture(autouse=True)
def _no_usage_recording(monkeypatch):
    monkeypatch.setenv("LIGHTHOUSE_RECORD_USAGE", "false")


class Agents:
    """The registry as the API sees it, changed by the statements the API writes (kinds only)."""

    def __init__(self, entries):
        self.items, self.written = list(entries), []

    def entries(self):
        return list(self.items), {"source": "registry", "detail": None}

    def get(self, agent_id):
        return next((e for e in self.items if e.agent_id == agent_id), None)


def _api(entries=None, prompts=("claim_settlement_review", "doc_check")):
    from test_agent_marketplace import _client

    client, _ = _client()
    services = client.services
    agents = Agents(entries if entries is not None else [DEFAULT_AGENT])
    services._agent_registry = agents
    services.execute_all = agents.written.append
    services.agent_version_numbers = lambda agent_id: [
        e.current_version for e in agents.items if e.agent_id == agent_id
    ]
    services.registry_service.list_prompts = lambda: [
        {"name": f"cat.sch.{p}", "short_name": p, "published_version": "2", "latest_version": "3"} for p in prompts
    ]
    return client, agents


def test_options_list_every_choice_and_mark_prompts_already_running():
    client, _ = _api()
    body = client.get("/api/agents/marketplace/options").json()
    assert [t["code"] for t in body["types"]] == ["assistant", "workflow", "extractor", "knowledge", "reviewer"]
    assert body["risk_tiers"]["factors"] and body["suggested_agent_id"].startswith("agt_")
    prompts = {p["short_name"]: p for p in body["prompts"]}
    assert prompts["claim_settlement_review"]["used_by"] == "claims_copilot" and prompts["doc_check"]["used_by"] is None
    assert prompts["doc_check"]["alias"] == "champion" and prompts["doc_check"]["published_version"] == "2"
    assert {"judge"} <= {m["key"] for m in body["judge_models"]} and body["eval_specs"]
    assert (
        body["owner_team"] is None and body["prompts_error"] is None and "claim_intake_triage" in body["config_agents"]
    )


def test_options_say_when_the_prompt_registry_cannot_be_read():
    client, _ = _api()

    def down():
        raise RuntimeError("connection refused to http://10.0.0.1")

    client.services.registry_service.list_prompts = down
    body = client.get("/api/agents/marketplace/options").json()
    assert body["prompts"] == [] and "could not be read" in body["prompts_error"] and "10.0.0.1" not in str(body)


def test_create_generates_the_id_and_needs_an_owner_team_without_a_sign_in():
    client, agents = _api()
    refused = client.post("/api/agents/marketplace", json=FORM)
    assert refused.status_code == 422 and refused.json()["detail"]["fields"] == {"owner_team": "is required"}
    made = client.post(
        "/api/agents/marketplace", json={**FORM, "owner_team": "Claims AI team", "agent_id": "claims_copilot"}
    )
    assert made.status_code == 201, made.text
    agent_id = made.json()["agent_id"]
    assert agent_id.startswith("agt_") and agent_id != "claims_copilot"  # a taken / foreign id is never used
    assert (
        len(agents.written) == 1
        and agents.written[0][-1].startswith("INSERT INTO")
        and agent_id in agents.written[0][-1]
    )


def test_create_reports_field_errors_and_saves_nothing():
    client, agents = _api()
    r = client.post(
        "/api/agents/marketplace",
        json={**FORM, "owner_team": "T", "prompt_name": "claim_settlement_review", "risk_tier": "extreme"},
    )
    assert r.status_code == 422
    assert set(r.json()["detail"]["fields"]) == {"prompt_name", "risk_tier"} and agents.written == []


def test_edit_changes_the_agent_in_place_or_registers_a_new_version():
    other = replace(agent_from_form(FORM, "agt_abcdefghij", "Benefits Team", _ctx()))
    client, agents = _api([DEFAULT_AGENT, other])
    renamed = client.put("/api/agents/marketplace/agt_abcdefghij", json={**FORM, "display_name": "Renamed"})
    assert renamed.status_code == 200 and renamed.json()["new_version"] is False and len(agents.written[-1]) == 2
    refused = client.put("/api/agents/marketplace/agt_abcdefghij", json={**FORM, "model_key": "medium"})
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "version_is_history"
    bumped = client.put(
        "/api/agents/marketplace/agt_abcdefghij", json={**FORM, "model_key": "medium", "current_version": 2}
    )
    assert bumped.status_code == 200 and bumped.json()["new_version"] is True and len(agents.written[-1]) == 4
    assert client.put("/api/agents/marketplace/nobody_here", json=FORM).status_code == 404


def test_retire_keeps_the_agent_as_history_but_never_the_default():
    other = agent_from_form(FORM, "agt_abcdefghij", "T", _ctx())
    client, agents = _api([DEFAULT_AGENT, other, replace(other, agent_id="agt_retiredone", status="retired")])
    assert client.post("/api/agents/marketplace/claims_copilot/retire").status_code == 409
    assert "default agent" in client.get("/api/agents/marketplace/claims_copilot/impact").json()["blockers"][0]
    assert client.get("/api/agents/marketplace/agt_abcdefghij/impact").json() == {
        "blockers": [],
        "next": [],
        "effects": [],
    }
    r = client.post("/api/agents/marketplace/agt_abcdefghij/retire")
    assert r.status_code == 200 and r.json() == {
        "agent_id": "agt_abcdefghij",
        "retired": True,
        "from_config": False,
        "release": "written",
        "gateway": "off",
    }
    agent_change, releases = agents.written[-2], agents.written[-1]
    assert agent_change[0].startswith("INSERT INTO") and "'retired'" in agent_change[0]
    assert "prompt_release" in releases[0] and "agent_id = 'agt_abcdefghij'" in releases[0]  # its releases end too
    assert client.post("/api/agents/marketplace/agt_retiredone/retire").status_code == 409  # retired is final
    edit = client.put("/api/agents/marketplace/agt_retiredone", json=FORM)
    assert edit.status_code == 409 and edit.json()["detail"]["code"] == "retired"
    assert client.post("/api/agents/marketplace/BAD/retire").status_code == 422
    assert client.delete("/api/agents/marketplace/agt_abcdefghij").status_code in (404, 405)  # no hard delete


def test_changes_are_refused_while_the_registry_tables_cannot_be_read():
    client, agents = _api()
    agents.entries = lambda: ([DEFAULT_AGENT], {"source": "built-in", "detail": "behind 0009"})
    assert client.post("/api/agents/marketplace", json={**FORM, "owner_team": "T"}).status_code == 503
    assert client.post("/api/agents/marketplace/claims_copilot/retire").status_code == 503 and agents.written == []


# ------------------------------------------------------------------ access control (enforce)
def _enforced():
    from tests.test_access_agents import GB_AGENT, _agents_app
    from lighthouse_poc.config import load_profile

    app, runtime, services = _agents_app()
    services.profile = load_profile("local-postgres", env={"LIGHTHOUSE_GATEWAY_ADMIN": "none"})  # with platform tables
    agents = Agents([DEFAULT_AGENT, GB_AGENT])
    services._agent_registry = agents
    services.execute_all = agents.written.append
    services.agent_version_numbers = lambda agent_id: [1]
    services.registry_service.list_prompts = lambda: [{"name": "doc_check", "short_name": "doc_check"}]
    return app, agents


def _call(person, method, path, body=None):
    headers = {"x-lighthouse-csrf": person.client.cookies.get("lh_csrf")}
    return person.client.request(method, path, json=body, headers=headers)


def test_owner_team_is_the_active_organization_and_the_agent_belongs_to_it():
    from tests.test_access_enforcement import Person

    app, agents = _enforced()
    admin = Person(app, "gb-admin", org="group-benefits")
    assert admin.get("/api/agents/marketplace/options").json()["owner_team"] == "Benefits Team"
    refused = _call(admin, "POST", "/api/agents/marketplace", {**FORM})  # another organization's prompt
    assert refused.status_code == 422 and "prompt_name" in refused.json()["detail"]["fields"]
    app.state.services.access_runtime.store.assign_resource("prompt", "doc_check", "group-benefits")
    made = _call(admin, "POST", "/api/agents/marketplace", {**FORM, "owner_team": "Somebody else"})
    assert made.status_code == 201, made.text
    insert = agents.written[-1][-1]
    assert "'Benefits Team'" in insert and "'group-benefits'" in insert and "Somebody else" not in insert


def test_viewers_cannot_create_and_developers_edit_only_their_own_agents():
    from tests.test_access_enforcement import Person

    app, agents = _enforced()
    viewer = Person(app, "ap-viewer")
    assert _call(viewer, "POST", "/api/agents/marketplace", {**FORM}).status_code == 403
    developer = Person(app, "gb-developer", org="group-benefits")
    mine_id = developer.get("/api/me").json()["principal"]["principal_id"]
    gb = agents.items[1]
    assert _call(developer, "PUT", f"/api/agents/marketplace/{gb.agent_id}", FORM).status_code == 403  # not theirs
    agents.items[1] = replace(gb, owner_principal_id=mine_id)
    assert _call(developer, "POST", f"/api/agents/marketplace/{gb.agent_id}/retire").status_code == 200
    recorded = " ".join(" ".join(batch) for batch in agents.written[-2:])
    assert (
        "'gb.developer@corp.example'" in recorded and f"'{mine_id}'" not in recorded
    )  # who retired it: the e-mail (ADR-040)
    # another organization's agent answers like an unknown one
    assert _call(developer, "POST", "/api/agents/marketplace/claims_copilot/retire").status_code == 404


def test_admin_routes_declare_their_permissions():
    from lighthouse_poc.api.permissions import rule_for

    assert rule_for("GET", "/api/agents/marketplace/options").permission == "agent.view"
    assert rule_for("POST", "/api/agents/marketplace").permission == "agent.create"
    assert rule_for("PUT", "/api/agents/marketplace/{agent_id}").signed_in
    assert rule_for("POST", "/api/agents/marketplace/{agent_id}/retire").signed_in


def test_shipped_postgres_sql_renders_for_the_postgres_dialect():
    w = AgentWriter("lighthouse.dev_ai_marketplace", PostgresDialect())
    entry = agent_from_form(FORM, "agt_abcdefghij", "T", _ctx())
    assert all("current_timestamp()" not in s for s in w.create(entry, "a"))
    assert SimpleNamespace  # keeps the import used by helpers above
