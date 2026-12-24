"""Model aliases and which agents may use them (AG4): what reaches Kong, what is refused, what the check repairs."""

import logging
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from lighthouse_poc.config import ModelRoute, _gateway_admin, load_profile
from lighthouse_poc.exceptions import ConfigurationError, GatewayAdminError
from lighthouse_poc.platform.dialect import PostgresDialect
from lighthouse_poc.platform.gateway_models import GatewayAlias, GatewayModels, ModelChangeRefused, aliases_of
from tests.test_gateway_agents import FakeKong, _admin, _agent, _app, _service

LOG = logging.getLogger("test-gateway-models")
ALIASES = (
    GatewayAlias("small", ("small",)),
    GatewayAlias("medium", ("medium",)),
    GatewayAlias("judge", ("judge",), "g4"),
)


def _models(kong, choices=("m4", "m9", "g4"), aliases=ALIASES):
    """The service over rows in memory: each insert becomes the newest change of its route."""
    rows, clock = {}, [datetime(2026, 12, 17, tzinfo=timezone.utc)]

    def execute(statements):
        values = statements[0].split("SELECT ", 1)[1].split(", ")
        route, model, before = (v.strip("'") for v in values[1:4])
        clock[0] += timedelta(seconds=1)
        rows[route] = {
            "route": route,
            "model": model,
            "previous_model": before,
            "changed_by": "p",
            "changed_at": clock[0],
        }

    service = GatewayModels(
        _admin(kong),
        aliases,
        choices,
        lambda sql: list(rows.values()),
        execute,
        lambda: "c.mkt.gateway_model",
        PostgresDialect,
        LOG,
        clock=lambda: clock[0],
    )
    return service, rows


# ------------------------------------------------------------------ aliases
def test_an_alias_moves_to_another_model_and_only_its_name_changes():
    kong = FakeKong()
    service, rows = _models(kong)
    assert service.change("small", "m9", "p") == "in_sync"
    assert kong.routes["small"][0]["config"]["model"] == {"name": "m9", "options": {"upstream_url": "http://up"}}
    assert rows["small"]["previous_model"] == "m4" and kong.model("medium") == "m9"


@pytest.mark.parametrize(
    "route, model, code",
    [("judge", "m4", "alias_fixed"), ("small", "other", "model_not_offered"), ("nope", "m4", "alias_unknown")],
)
def test_changes_that_are_refused_reach_neither_kong_nor_the_table(route, model, code):
    kong = FakeKong()
    service, rows = _models(kong)
    with pytest.raises(ModelChangeRefused) as refused:
        service.change(route, model, "p")
    assert refused.value.code == code and not rows and not [c for c in kong.calls if c[0] != "GET"]


def test_a_change_kong_did_not_take_is_written_by_the_next_check():
    kong = FakeKong()
    service, rows = _models(kong)
    real = service.admin.set_model

    def fail(*_):
        raise GatewayAdminError("no")

    service.admin.set_model = fail
    assert service.change("small", "m9", "p") == "failed" and kong.model("small") == "m4"
    assert [(a["status"], a["wanted"]) for a in service.listed() if a["route"] == "small"] == [("waiting", "m9")]
    service.admin.set_model = real
    assert service.check() == (1, 0) and kong.model("small") == "m9" and service.check() == (0, 0)


def test_the_check_repairs_chosen_aliases_only():
    kong = FakeKong()
    service, rows = _models(kong)
    service.change("small", "m9", "p")
    for route in ("small", "medium"):
        kong.routes[route][0]["config"]["model"]["name"] = "by-hand"
    assert service.check() == (1, 0) and (kong.model("small"), kong.model("medium")) == ("m9", "by-hand")
    service._choices = lambda: ("m4",)  # m9 was withdrawn: the gateway keeps what it has
    kong.routes["small"][0]["config"]["model"]["name"] = "m4"
    assert service.check() == (0, 0)


def test_choosing_the_same_model_writes_nothing_and_a_missing_route_is_refused():
    kong = FakeKong()
    service, rows = _models(kong, aliases=(*ALIASES, GatewayAlias("gone", ("gone",))))
    assert service.change("small", "m4", "p") == "in_sync" and not rows
    with pytest.raises(ModelChangeRefused, match="no single model"):
        service.change("gone", "m4", "p")
    assert [a["changeable"] for a in service.listed()] == [True, True, False, False]


def test_the_list_survives_a_gateway_that_does_not_answer():
    kong = FakeKong()
    service, _ = _models(kong)
    kong.fail = 503
    listed = service.listed()
    assert {a["status"] for a in listed} == {"failed"} and listed[0]["reason"] == "unreachable" and len(kong.calls) == 1


def test_local_aliases_judges_are_fixed_and_share_no_route_with_an_app_model():
    profile = load_profile("local-postgres", env={})
    aliases = {a.route: a for a in aliases_of(profile)}
    assert {r for r, a in aliases.items() if not a.fixed_model} == {"small", "medium"}
    assert all(a.fixed_model in profile.gateway.admin.models for a in aliases.values() if a.fixed_model)
    shared = aliases_of(
        SimpleNamespace(
            models={
                "a": ModelRoute("a", route="r"),
                "j": ModelRoute("j", route="r", upstream_model="x"),
                "mock": ModelRoute("mock", kind="mock"),
            }
        )
    )
    assert shared == (GatewayAlias("r", ("a", "j"), "x"),)


def test_a_wrong_model_list_is_refused():
    with pytest.raises(ConfigurationError, match="gateway.admin.models"):
        _gateway_admin({"kind": "kong", "url": "http://k", "models": "m4"}, "local")


# ------------------------------------------------------------------ which agent may use which
def test_an_agent_is_limited_to_its_aliases_and_others_are_not():
    kong = FakeKong()
    service, _, _ = _service(kong, [_agent("a"), _agent("b")], models=_models(kong)[0])
    service.check()
    assert service.set_models(_agent("a"), ["small"], "p") == "in_sync"
    assert [kong.may_call("a", r) for r in ("small", "medium", "judge")] == [True, False, False]
    assert all(kong.may_call("b", r) for r in kong.routes)
    service.issue_key(_agent("a"), "p")
    service.agent_saved(_agent("a"))  # neither a new key nor an edit opens the others
    assert not kong.may_call("a", "medium") and service.check().changes == 0
    service.set_models(_agent("a"), ["medium"], "p")
    assert [kong.may_call("a", r) for r in ("small", "medium")] == [False, True]
    service.set_models(_agent("a"), None, "p")
    assert all(kong.may_call("a", r) for r in kong.routes) and not kong.acls


def test_the_check_closes_what_was_opened_by_hand():
    kong = FakeKong()
    service, _, _ = _service(kong, [_agent("a")], models=_models(kong)[0])
    service.set_models(_agent("a"), ["small"], "p")
    kong.acls.clear()
    assert kong.may_call("a", "medium") and service.check().corrected == 1 and not kong.may_call("a", "medium")
    kong.routes["medium"] = [p for p in kong.routes["medium"] if p["name"] != "acl"]
    assert kong.may_call("a", "medium") and service.check().corrected == 1 and not kong.may_call("a", "medium")
    next(p for p in kong.routes["medium"] if p["name"] == "acl")["enabled"] = False
    assert service.check().corrected == 1 and not kong.may_call("a", "medium") and service.check().changes == 0


def test_an_access_list_of_someone_else_is_not_touched_and_the_agent_shows_failed():
    kong = FakeKong()
    theirs = {"id": "x", "name": "acl", "enabled": True, "tags": ["other-team"], "config": {"allow": ["vip"]}}
    kong.routes["medium"].append(dict(theirs))
    service, _, _ = _service(kong, [_agent("a")], models=_models(kong)[0])
    assert service.set_models(_agent("a"), ["small"], "p") == "failed"
    assert kong.routes["medium"][-1] == theirs and service.check().failed == 1
    assert service.status_of([_agent("a")])[0]["status"] == "failed"


# ------------------------------------------------------------------ API
def test_api_lists_changes_and_refuses_politely():
    kong = FakeKong()
    client = _app(kong, [_agent("a")], models=_models(kong)[0])
    body = client.get("/api/platform/gateway/models").json()
    assert [(a["route"], a["model"], a["changeable"], a["fixed"]) for a in body["aliases"]] == [
        ("small", "m4", True, False),
        ("medium", "m9", True, False),
        ("judge", "g4", False, True),
    ]
    assert body["choices"] == ["m4", "m9", "g4"] and body["judges"] == ["g4"]
    assert client.put("/api/platform/gateway/models/small", json={"model": "m9"}).json()["status"] == "in_sync"
    for route, model, status in (("judge", "m4", 409), ("nope", "m4", 404), ("small", "x", 422)):
        assert client.put(f"/api/platform/gateway/models/{route}", json={"model": model}).status_code == status
    allow = "/api/agents/marketplace/a/gateway-models"
    assert client.put(allow, json={"models": ["small"]}).json()["status"] == "in_sync" and not kong.may_call(
        "a", "medium"
    )
    assert client.get("/api/platform/gateway/agents").json()["agents"][0]["models"] == ["small"]
    assert [client.put(allow, json=b).status_code for b in ({"models": []}, {"models": ["x"]}, {})] == [422, 422, 422]
    assert (
        _app(kong, [_agent("a")], "viewer", models=_models(kong)[0]).put(allow, json={"models": None}).status_code
        == 403
    )
    assert _app(None, [_agent("a")]).get("/api/platform/gateway/models").json()["enabled"] is False


def test_only_the_platform_team_moves_an_alias():
    from lighthouse_poc.access.catalog import RoleCatalog

    catalog = RoleCatalog.load()
    assert [r.name for r in catalog.roles.values() if r.grants("gateway.model.manage")] == ["superadmin"]


# ------------------------------------------------------------------ stop and resume (AG7)
def test_a_stopped_agent_calls_nothing_until_it_is_resumed():
    kong = FakeKong()
    service, table, _ = _service(kong, [_agent("a"), _agent("b")], models=_models(kong)[0])
    service.check()
    service.set_models(_agent("a"), ["small"], "p")
    assert service.stop(_agent("a"), "p-admin", "  ") == "in_sync" and table.rows["a"]["stop_reason"] is None
    service.issue_key(_agent("a"), "p")  # a new key, an edit, a wider choice: still stopped
    service.agent_saved(_agent("a"))
    service.set_models(_agent("a"), None, "p")
    service.check()
    assert not any(kong.may_call("a", r) for r in kong.routes) and all(kong.may_call("b", r) for r in kong.routes)
    assert service.is_stopped("a") and not service.is_stopped("b")
    assert service.resume(_agent("a"), "p-admin") == "in_sync" and all(kong.may_call("a", r) for r in kong.routes)


def test_a_paused_agent_is_stopped_too():
    kong, agents = FakeKong(), [_agent("a")]
    service, _, _ = _service(kong, agents, models=_models(kong)[0])
    service.check()
    service.agent_saved(_agent("a", status="paused"))
    assert not kong.may_call("a", "small")
    agents[0] = _agent("a", status="paused")
    assert service.check().changes == 0 and service.status_of(agents)[0]["paused"]
    service.agent_saved(_agent("a"))
    assert kong.may_call("a", "small")


def test_a_stop_kong_did_not_take_says_so_and_is_written_by_the_check():
    kong = FakeKong()
    service, _, _ = _service(kong, [_agent("a")], models=_models(kong)[0])
    service.check()
    kong.fail = 503
    assert service.stop(_agent("a"), "p") == "failed" and service.status_of([_agent("a")])[0]["status"] == "failed"
    kong.fail = None
    assert kong.may_call("a", "small") and service.check().corrected and not kong.may_call("a", "small")


def test_a_stop_that_cannot_be_read_does_not_take_the_app_down():
    kong = FakeKong()
    service, _, _ = _service(kong, [_agent("a")], models=_models(kong)[0])

    def broken(sql):
        raise RuntimeError("database down")

    service._query = broken
    assert service.is_stopped("a") is False


def test_api_stops_and_resumes_and_is_for_administrators():
    from lighthouse_poc.api.permissions import ROUTES

    kong = FakeKong()
    client = _app(kong, [_agent("a"), _agent("gone", status="retired")], models=_models(kong)[0])
    at = "/api/agents/marketplace/{}/gateway-{}"
    assert client.post(at.format("a", "stop"), json={"reason": "budget"}).json()["status"] == "in_sync"
    agent = client.get("/api/platform/gateway/agents").json()["agents"][0]
    assert agent["stop_reason"] == "budget" and agent["stopped_at"] and not kong.may_call("a", "small")
    assert client.post(at.format("a", "resume")).json()["status"] == "in_sync" and kong.may_call("a", "small")
    assert client.post(at.format("gone", "stop"), json={}).status_code == 409
    for action in ("stop", "resume"):
        assert (
            ROUTES[("POST", f"/api/agents/marketplace/{{agent_id}}/gateway-{action}")].permission
            == "org.settings.manage"
        )


def test_agents_inside_the_app_are_refused_as_well():
    """They call with the platform's key, so Kong cannot tell them apart."""
    from lighthouse_poc.api.chat_service import ChatService
    from lighthouse_poc.api.errors import CATALOG
    from lighthouse_poc.api.studio_service import StudioService
    from lighthouse_poc.exceptions import AgentStopped

    agent, stopped = _agent("drafter"), {"drafter"}
    app = SimpleNamespace(
        gateway_agents=SimpleNamespace(enabled=True, is_stopped=lambda a: a in stopped),
        agent_registry=SimpleNamespace(entries=lambda: ([agent], {"source": "registry"}), get=lambda a: agent),
    )
    prompt = agent.version.prompt_name
    with pytest.raises(AgentStopped) as refused:
        StudioService(app).refuse_stopped(prompt)
    assert CATALOG.classify(refused.value).code == "agent_stopped"
    StudioService(app).refuse_stopped("another_prompt")
    assert [(e["type"], e["category"]) for e in ChatService(app, None).chat("hello", agent_id="drafter")] == [
        ("error", "agent_stopped")
    ]
    stopped.clear()
    StudioService(app).refuse_stopped(prompt)
