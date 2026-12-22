"""Feature switches (ADR-027), direct serving profile, Lakebase status and the workspace host."""

import logging
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from lighthouse_poc.api.app import create_app
from lighthouse_poc.api.errors import feature_disabled_error
from lighthouse_poc.api.services import AppServices
from lighthouse_poc.api.settings import AppSettings
from lighthouse_poc.config import load_profile, workspace_host
from lighthouse_poc.exceptions import ConfigurationError
from lighthouse_poc.features import KNOWN_FEATURES, load_features
from lighthouse_poc.gateway import request_tag_headers
from lighthouse_poc.platform.runtime import catalog_route
from lighthouse_poc.sessions.status import lakebase_status, requested_mode
from lighthouse_poc.sessions.store import SqliteSessionStore

LOG = logging.getLogger("test")
# the client-demo scope, stated explicitly: config/features.yaml ships with every tab on
DEMO_SCOPE = {"LIGHTHOUSE_FEATURES": "-agents,-agents_old,-models,-gateway,-doctor,-cli_guide,-access,-roadmap"}
HOST = {"DATABRICKS_HOST": "https://h.cloud.databricks.com"}


def test_shipped_file_lists_every_feature_and_has_every_tab_on():
    """config/features.yaml is the one place that hides a tab: it names every feature, all active by default."""
    state = load_features({}).as_dict()
    assert set(state) == set(KNOWN_FEATURES)
    assert all(state.values())


def test_env_overrides_add_remove_and_all():
    state = load_features({"LIGHTHOUSE_FEATURES": "+agents, -playground ,models"})
    assert state.enabled("agents") and state.enabled("models") and not state.enabled("playground")
    assert all(load_features({"LIGHTHOUSE_FEATURES": "all"}).as_dict().values())


def test_unknown_feature_is_a_configuration_error():
    with pytest.raises(ConfigurationError, match="unknown feature 'nope'"):
        load_features({"LIGHTHOUSE_FEATURES": "+nope"})
    with pytest.raises(ConfigurationError):
        load_features({}).enabled("nope")


def test_paths_map_to_their_feature():
    f = load_features(DEMO_SCOPE)
    assert f.blocks("/api/chat") == "agents" and f.blocks("/api/sessions/abc") == "agents"
    assert f.blocks("/api/platform/gateway") == "gateway" and f.blocks("/api/platform/doctor/run") == "doctor"
    assert f.blocks("/api/prompts") is None and f.blocks("/api/health") is None
    assert f.blocks("/api/chatter") is None  # a prefix match is a path segment match


def _client(features):
    profile = load_profile(
        "databricks",
        env={
            **HOST,
            "UNITY_GATEWAY_SMALL_MODEL": "s",
            "UNITY_GATEWAY_MEDIUM_MODEL": "m",
            "UNITY_GATEWAY_JUDGE_MODEL": "j",
            "LIGHTHOUSE_RECORD_USAGE": "false",
        },
    )
    settings = AppSettings(session_store="sqlite", sqlite_path=":memory:", features=features)
    services = AppServices(
        profile,
        settings,
        SqliteSessionStore(":memory:"),
        LOG,
        registry_service=SimpleNamespace(list_prompts=lambda: []),
        query=lambda sql: [],
    )
    return TestClient(create_app(services))


def test_switched_off_routes_answer_with_a_catalogued_notice():
    client = _client(load_features(DEMO_SCOPE))
    for method, path in [
        ("get", "/api/agents"),
        ("get", "/api/sessions"),
        ("get", "/api/platform/gateway"),
        ("get", "/api/platform/doctor"),
        ("get", "/api/cache"),
    ]:
        response = getattr(client, method)(path)
        assert response.status_code == 404, path
        detail = response.json()["detail"]
        assert detail["code"] == "feature_disabled" and detail["reference"]
        assert "docs/feature-flags.md" in detail["action"]
    assert client.get("/api/prompts").status_code == 200  # a kept feature stays mounted


def test_health_reports_features_and_lakebase_status_without_failing():
    body = _client(load_features(DEMO_SCOPE)).get("/api/health/deep").json()
    assert body["features"]["agents"] is False and body["features"]["registry"] is True
    assert body["lakebase"]["connected"] is False and body["lakebase"]["requested"] == "sqlite"
    off = _client(load_features({"LIGHTHOUSE_FEATURES": "-lakebase"})).get("/api/health/deep").json()
    assert "lakebase" not in off
    live = _client(load_features(DEMO_SCOPE)).get("/api/health").json()  # liveness keeps the feature map (PF4)
    assert live["features"]["agents"] is False and "lakebase" not in live


def test_warmup_skips_the_copilot_when_agents_are_off():
    client = _client(load_features(DEMO_SCOPE))
    steps = client.post("/api/warmup").json()["steps"]
    assert "copilot" not in steps and "genie" not in steps


def test_feature_disabled_notice_wording():
    notice = feature_disabled_error("agents", "ref1")
    assert notice.status == 404 and not notice.retryable and notice.reference == "ref1"


# --- direct serving endpoints (no gateway) -------------------------------------------------------
def test_databricks_serving_profile_has_no_gateway_and_no_usage_source():
    profile = load_profile("databricks-serving", env=HOST)
    assert profile.gateway.kind == "databricks_serving"
    assert profile.gateway.base_url == "https://h.cloud.databricks.com/serving-endpoints"
    assert profile.model("judge").request_model().startswith("databricks-")
    assert profile.platform.usage_source == "none"
    assert profile.environment == "databricks"  # still reads config/workspace.yaml
    assert request_tag_headers(profile.gateway.kind, {"lh_use_case": "x"}) == {}  # tags are Unity Gateway only
    assert profile.base_url_for(profile.model("medium")) == profile.gateway.base_url


def test_serving_endpoint_names_can_be_set_by_environment(tmp_path):
    absent = tmp_path / "absent.yaml"  # config/workspace.yaml model_routes would win over the variable
    profile = load_profile(
        "databricks-serving", env={**HOST, "SERVING_JUDGE_ENDPOINT": "my-judge"}, workspace_file=absent
    )
    assert profile.model("judge").request_model() == "my-judge"


def test_catalog_route_uses_the_profile_endpoint_when_serving_directly(tmp_path):
    absent = tmp_path / "absent.yaml"
    entry = SimpleNamespace(key="judge", model_service="system.ai.gpt-oss-120b", task="chat")
    serving = load_profile(
        "databricks-serving", env={**HOST, "SERVING_JUDGE_ENDPOINT": "my-judge"}, workspace_file=absent
    )
    assert catalog_route(entry, profile=serving).upstream_model == "my-judge"
    gateway = load_profile("databricks", env={**HOST, "UNITY_GATEWAY_JUDGE_MODEL": "x"})
    assert catalog_route(entry, profile=gateway).upstream_model == "system.ai.gpt-oss-120b"
    assert catalog_route(entry).upstream_model == "system.ai.gpt-oss-120b"


def test_workspace_host_does_not_depend_on_the_gateway_url():
    serving = load_profile("databricks-serving", env=HOST)
    assert workspace_host(serving, {}) == "https://h.cloud.databricks.com"
    unity = load_profile("databricks", env=HOST)
    assert workspace_host(unity, {}) == "https://h.cloud.databricks.com"


def test_workspace_host_falls_back_to_the_environment_for_other_gateways():
    from dataclasses import replace

    kong = load_profile("local", env={"KONG_PROXY_URL": "http://kong:8000/ai"})
    assert workspace_host(kong, {"DATABRICKS_HOST": "h.cloud.databricks.com/"}) == "https://h.cloud.databricks.com"
    with pytest.raises(ConfigurationError, match="DATABRICKS_HOST"):
        workspace_host(replace(kong), {})


# --- Lakebase status -----------------------------------------------------------------------------
class _PgStore:
    def __init__(self, fail=False):
        self.fail = fail

    def describe(self):
        return "lakebase:host/db"

    def probe(self):
        if self.fail:
            raise RuntimeError("password authentication failed for user secret-user")
        return {
            "database": "databricks_postgres",
            "user": "sp",
            "schema": "lighthouse_app",
            "pgvector": True,
            "tables": {"chat_session": 0, "semantic_cache": None},
        }


def test_lakebase_status_connected():
    status = lakebase_status(_PgStore(), "lakebase", LOG)
    assert status["connected"] and not status["fallback"] and status["tables"]["chat_session"] == 0


def test_lakebase_status_failure_is_reported_by_type_only():
    status = lakebase_status(_PgStore(fail=True), "lakebase", LOG)
    assert status["connected"] is False and status["error"] == "RuntimeError"
    assert "secret-user" not in str(status)


def test_lakebase_status_reports_the_sqlite_fallback():
    effective = "sqlite (fallback: lakebase unavailable, OperationalError)"
    assert requested_mode(effective) == "lakebase"
    status = lakebase_status(SqliteSessionStore(":memory:"), effective, LOG)
    assert status["fallback"] and not status["connected"] and "fell back" in status["detail"]


def test_default_means_no_change():
    """X-70: a deploy sends "default" (Databricks refuses an empty app setting); it changes nothing."""
    from lighthouse_poc.features import load_features

    assert load_features({"LIGHTHOUSE_FEATURES": "default"}).as_dict() == load_features({}).as_dict()
    assert load_features({"LIGHTHOUSE_FEATURES": "Default, -playground"}).enabled("playground") is False
