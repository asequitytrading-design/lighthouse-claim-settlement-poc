"""Models added and edited in the app (ADR-041): the form's rules, live routes, who may save."""

import logging
import threading
import time
from types import SimpleNamespace
from dataclasses import replace
from datetime import date

import pytest

from lighthouse_poc.config import load_profile
from lighthouse_poc.platform.agent_registry import DEFAULT_AGENT
from lighthouse_poc.platform.dialect import DatabricksDialect, PostgresDialect
from lighthouse_poc.platform.live import Live, live_profile, live_stamp
from lighthouse_poc.platform.model_admin import (
    LiveCatalog,
    LiveModels,
    ModelInvalid,
    OfferedModels,
    catalog_entries,
    model_from_form,
    prices_in_force,
    why_not_retire,
)

LOG = logging.getLogger("test")
DAY = date(2026, 12, 17)
FORM = {
    "key": "fast",
    "model_service": "vendor-model",
    "task": "chat",
    "roles": ["app"],
    "status": "approved",
    "gateway_route": "fast",
    "input_usd_per_1m": 1,
    "output_usd_per_1m": 2.5,
    "price_source": "list",
}


class Tables:
    """The rows the two reads of LiveCatalog answer."""

    def __init__(self):
        self.models, self.prices, self.down, self.reads = [], [], False, 0

    def query(self, sql):
        self.reads += 1
        if self.down:
            raise RuntimeError("database down")
        return list(self.models if "model_catalog" in sql else self.prices)

    def put(self, entry, by="ada@example.com"):
        row = {
            "model_key": entry.key,
            "verified_on": None,
            "edited_by": by,
            "valid_from": "2026-12-17",
            "roles": list(entry.roles),
            **{
                c: getattr(entry, c)
                for c in (
                    "model_service",
                    "task",
                    "family",
                    "provider",
                    "status",
                    "embedding_dimensions",
                    "notes",
                    "gateway_route",
                    "gateway_model",
                    "register_id",
                    "model_version",
                    "platform",
                )
            },
        }
        self.models = [r for r in self.models if r["model_key"] != entry.key] + [row]


def _profile(name="local-postgres", tables=None):
    tables = tables or Tables()
    base = load_profile(name)
    catalog = LiveCatalog(tables.query, lambda t: f"c.m.{t}", PostgresDialect(), LOG)
    return replace(base, catalog=catalog, models=LiveModels(base.models, catalog)), tables


def _errors(form, profile=None, key=None, **kw):
    with pytest.raises(ModelInvalid) as wrong:
        model_from_form(form, profile or _profile()[0], key, today=DAY, **kw)
    return wrong.value.fields


# ------------------------------------------------------------------ the form
def test_a_complete_form_gives_a_model_and_its_price_from_today():
    entry, price = model_from_form(FORM, _profile()[0], today=DAY)
    assert (entry.key, entry.roles, entry.gateway_route, entry.gateway_model) == ("fast", ("app",), "fast", None)
    assert (price.effective_from, price.input_per_1m_tokens, price.output_per_1m_tokens) == ("2026-12-17", 1.0, 2.5)


@pytest.mark.parametrize(
    "change, field",
    [
        ({"key": "Has Space"}, "key"),
        ({"key": "small"}, "key"),
        ({"key": "mock"}, "key"),
        ({"key": ""}, "key"),
        ({"model_service": " "}, "model_service"),
        ({"roles": []}, "roles"),
        ({"roles": ["boss"]}, "roles"),
        ({"status": "great"}, "status"),
        ({"task": "images"}, "task"),
        ({"gateway_route": "../admin"}, "gateway_route"),
        ({"gateway_route": "a/b?x"}, "gateway_route"),
        ({"roles": ["judge"]}, "gateway_model"),
        ({"notes": "x" * 1001}, "notes"),
        ({"input_usd_per_1m": -1}, "input_usd_per_1m"),
        ({"input_usd_per_1m": None}, "input_usd_per_1m"),
        ({"output_usd_per_1m": True}, "output_usd_per_1m"),
        ({"output_usd_per_1m": float("nan")}, "output_usd_per_1m"),
        ({"price_source": "guess"}, "price_source"),
        ({"task": "embeddings"}, "embedding_dimensions"),
    ],
)
def test_what_is_wrong_is_named_per_field(change, field):
    assert list(_errors({**FORM, **change})) == [field]


def test_a_price_can_be_left_out_for_a_new_model_but_not_taken_away():
    none = {"input_usd_per_1m": None, "output_usd_per_1m": None}
    assert model_from_form({**FORM, **none}, _profile()[0], today=DAY)[1] is None
    assert "input_usd_per_1m" in _errors({**FORM, **none}, key="small")
    assert list(_errors({**FORM, **none, "key": "small"})) == ["key"]  # a taken name is the only problem


def test_an_unchanged_price_and_the_profiles_own_route_are_not_saved_again():
    profile, _ = _profile()
    now = prices_in_force(profile, DAY)["judge"]
    own = profile.models["judge"]
    entry, price = model_from_form(
        {
            **FORM,
            "roles": ["judge"],
            "gateway_route": own.route,
            "gateway_model": own.upstream_model,
            "input_usd_per_1m": now.input_per_1m_tokens,
            "output_usd_per_1m": now.output_per_1m_tokens,
            "price_source": now.price_source,
        },
        profile,
        "judge",
        today=DAY,
    )
    assert price is None and entry.gateway_route is None and entry.gateway_model is None


def test_a_default_model_stays_usable():
    assert "default model" in _errors({**FORM, "status": "retired"}, key="small", defaults=("small", "judge"))["status"]


def test_without_kong_the_model_is_named_to_the_gateway_instead_of_a_route():
    profile, _ = _profile("databricks")
    entry, _ = model_from_form({**FORM, "gateway_model": "endpoint-a"}, profile, today=DAY)
    assert (entry.gateway_route, entry.gateway_model) == (None, "endpoint-a")


# ------------------------------------------------------------------ live
def test_a_saved_model_can_be_called_and_an_edit_moves_its_route():
    profile, tables = _profile()
    entry, _ = model_from_form(FORM, profile, today=DAY)
    assert "fast" not in profile.models
    tables.put(entry)
    stamp = live_stamp(profile)
    profile.catalog.refresh()
    assert profile.model("fast").route == "fast" and profile.base_url_for(profile.model("fast")).endswith("/ai/fast")
    assert live_stamp(profile) != stamp and [e.key for e in catalog_entries(profile)][-1] == "fast"
    tables.put(replace(entry, key="small", gateway_route="elsewhere"))
    profile.catalog.refresh()
    assert (
        profile.model("small").route == "elsewhere"
        and profile.model("small").params == profile.models.file["small"].params
    )
    tables.put(replace(entry, key="small", gateway_route=None))  # edited, but the route is the profile's
    profile.catalog.refresh()
    assert (
        profile.model("small").route == "small"
        and "mock" in profile.models
        and len(profile.models) == len(dict(profile.models))
    )


def test_a_model_routed_by_the_profile_alone_joins_the_catalog_but_the_test_model_does_not():
    profile, tables = _profile()
    route = next(
        k for k, r in profile.models.items() if r.kind != "mock" and k not in {e.key for e in catalog_entries(profile)}
    )
    entry, _ = model_from_form({**FORM, "key": route, "gateway_route": profile.models[route].route}, profile, today=DAY)
    tables.put(entry)
    profile.catalog.refresh()
    assert (
        route in [e.key for e in catalog_entries(profile)]
        and profile.model(route).route == profile.models.file[route].route
    )
    with pytest.raises(ModelInvalid) as no:
        model_from_form({**FORM, "key": "mock"}, profile, today=DAY)
    assert "already used" in no.value.fields["key"]


def test_tables_that_do_not_answer_change_nothing():
    profile, tables = _profile()
    tables.down = True
    assert profile.model("small").route == "small"
    tables.down = False
    tables.put(model_from_form(FORM, profile, today=DAY)[0])
    profile.catalog.refresh()
    tables.down = True
    profile.catalog.refresh()
    assert profile.model("fast").route == "fast"  # the last answer stays
    reads = tables.reads
    _ = [profile.models["small"] for _ in range(20)]
    assert tables.reads == reads  # and a failure is not repeated per call


def test_a_slow_warehouse_is_read_in_the_background():
    go = threading.Event()
    live = Live(lambda: go.wait(5) and "table", "file", LOG, "t", wait=False)
    assert live.get() == "file"
    go.set()
    until = time.monotonic() + 5
    while live.get() != "table" and time.monotonic() < until:
        time.sleep(0.01)
    assert live.get() == "table" and live.version == 1


def test_a_read_that_reads_the_profile_does_not_wait_for_itself():
    holder = []
    live = Live(lambda: ("seen", holder[0].get()), "file", LOG, "t")
    holder.append(live)
    assert live.get() == ("seen", "file")


def test_without_platform_tables_the_profile_stays_as_it_is():
    profile = load_profile("local")
    assert live_profile(profile, LOG) is profile and "small" in {e.key for e in catalog_entries(profile)}


@pytest.mark.parametrize("dialect", [DatabricksDialect(), PostgresDialect()])
def test_values_are_quoted_in_both_dialects(dialect):
    profile, _ = _profile()
    entry, price = model_from_form({**FORM, "notes": "it's"}, profile, today=DAY)
    catalog = LiveCatalog(None, lambda t: f"c.m.{t}", dialect, LOG)
    sql = "\n".join(catalog.statements(entry, price, "o'neil@example.com"))
    assert dialect.literal("it's") in sql and dialect.literal("o'neil@example.com") in sql and "DELETE" not in sql


def test_a_retired_model_is_not_offered_and_keeps_its_route():
    profile, tables = _profile()
    small = next(e for e in catalog_entries(profile) if e.key == "small")
    offered = OfferedModels(profile)
    assert "small" in offered and "mock" in offered
    tables.put(replace(small, status="retired"))
    profile.catalog.refresh()
    assert "small" not in offered and "small" not in dict(offered) and len(offered) == len(profile.models) - 1
    assert profile.model("small").route == "small"  # the gateway's rules about the route stay


def test_a_default_or_used_model_is_not_retired():
    agent = lambda name, model=None, judge=None, retired=False: replace(
        DEFAULT_AGENT,
        display_name=name,
        status="retired" if retired else "live",
        version=replace(DEFAULT_AGENT.version, model_key=model, judge_model_key=judge),
    )
    assert "default model" in why_not_retire("small", ("small",), [])
    assert "Helper" in why_not_retire("fast", (), [agent("Helper", judge="fast")])
    assert "and 1 more" in why_not_retire("fast", (), [agent(f"A{i}", "fast") for i in range(4)])
    assert why_not_retire("fast", ("small",), [agent("Old", "fast", retired=True), agent("Other", "medium")]) is None


# ------------------------------------------------------------------ the API
def test_only_platform_administrators_add_and_edit(monkeypatch):
    from test_access_enforcement import Person
    from test_access_enforcement import _app as app

    made = app()
    application = made[0] if isinstance(made, tuple) else made
    for who, status in (
        ("gb-admin", 403),
        ("ap-developer", 403),
        ("ap-viewer", 403),
        ("auditor", 403),
        ("ap-admin", 409),
        ("platform-admin", 409),
    ):
        person = Person(application, who)
        assert person.post("/api/platform/models", FORM).status_code == status, who  # 409: this test app has no tables
        assert person.post("/api/platform/models/small/retire", {}).status_code == status, who


def test_the_list_says_why_a_model_stays_and_the_server_checks_again(monkeypatch):
    from test_access_enforcement import Person
    from test_access_enforcement import _app as app

    application, _, _ = app()
    services, (profile, tables) = application.state.services, _profile()
    services.profile, done = profile, []
    used = replace(DEFAULT_AGENT, version=replace(DEFAULT_AGENT.version, model_key="small"))
    monkeypatch.setattr(type(services), "agent_registry", SimpleRegistry([used]))
    source = {"source": "registry"}
    monkeypatch.setattr(type(services), "fresh_agents", lambda self: ([used], source))
    monkeypatch.setattr(services, "execute_all", done.append)
    person, path = Person(application, "ap-admin"), "/api/platform/models"
    tables.put(model_from_form(FORM, profile, today=DAY)[0])
    profile.catalog.refresh()
    notes = {m["key"]: m["retire_note"] for m in person.get(path).json()["models"]}
    assert notes["fast"] is None and "used by" in notes["small"] and "default" in notes["judge"]
    assert (
        "used by" in person.get(f"{path}/small/impact").json()["blockers"][0]
        and person.get(f"{path}/fast/impact").json()["blockers"] == []
    )
    configs = [  # X-46: a warning, not a refusal; read by the same service as the page (MM2)
        {
            "config_id": f"c{i}",
            "org_id": "o",
            "use_case_id": "u",
            "name": f"C{i}",
            "models": '["fast"]',
            "judge_model": "judge",
            "created_by": None,
        }
        for i in range(2)
    ]
    monkeypatch.setattr(
        services, "sql", SimpleNamespace(read=lambda sql: configs if "eval_config" in sql else [], query=None)
    )
    assert person.get(f"{path}/fast/impact").json()["effects"] == [
        "2 saved configurations use it and can no longer run."
    ]
    assert Person(application, "ap-developer").get(f"{path}/fast/impact").status_code == 403 and done == []
    for key, status in (("small", 409), ("judge", 409), ("nothing", 404), ("fast", 200)):
        assert person.post(f"{path}/{key}/retire", {}).status_code == status, key
    assert len(done) == 1 and "'retired'" in "".join(done[0]) and "model_price" not in "".join(done[0])
    source["source"] = "built-in"  # who uses it is not known: nothing is retired
    assert person.post(f"{path}/fast/retire", {}).status_code == 503 and len(done) == 1


class SimpleRegistry:
    def __init__(self, agents):
        self._agents = agents

    def entries(self):
        return self._agents, {"source": "registry"}
