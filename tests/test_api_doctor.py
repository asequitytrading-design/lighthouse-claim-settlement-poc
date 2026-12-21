"""Doctor page API: GET the last result, POST to run it (offline; fake workspace)."""

import json
import logging
from types import SimpleNamespace

from fakes_doctor import FakeWorkspaceProbe, write_workspace
from fastapi.testclient import TestClient

from lighthouse_poc.api.app import create_app
from lighthouse_poc.api.services import AppServices
from lighthouse_poc.api.settings import AppSettings
from lighthouse_poc.config import load_profile
from lighthouse_poc.exceptions import ConfigurationError
from lighthouse_poc.platform.access_check import MISSING as A_MISSING, OK as A_OK, AccessResult
from lighthouse_poc.platform.doctor.code_scan import CodeScanner
from lighthouse_poc.platform.doctor.runner import DoctorRunner
from lighthouse_poc.platform.workspace_config import load_workspace_config
from lighthouse_poc.sessions.store import SqliteSessionStore

LOG = logging.getLogger("test")
ENV = {
    "DATABRICKS_HOST": "https://h",
    "UNITY_GATEWAY_SMALL_MODEL": "system.ai.s",
    "UNITY_GATEWAY_MEDIUM_MODEL": "system.ai.m",
    "UNITY_GATEWAY_JUDGE_MODEL": "system.ai.j",
    "LIGHTHOUSE_RECORD_USAGE": "false",
}


class _Access:
    user = "name@corp.com"

    def run(self):
        return [
            AccessResult("identity", A_OK, "signed in as name@…"),
            AccessResult(
                "catalog", A_MISSING, "x: missing CREATE_SCHEMA", "GRANT CREATE SCHEMA ON CATALOG x TO `name@corp.com`"
            ),
        ]


def _client(tmp_path, profile="databricks", factory="runner", probe=None):
    workspace = write_workspace(tmp_path)
    (tmp_path / "repo").mkdir(exist_ok=True)

    def runner():
        return DoctorRunner(
            lambda: load_workspace_config(workspace),
            probe or FakeWorkspaceProbe(),
            _Access(),
            CodeScanner(tmp_path / "repo"),
            LOG,
        )

    services = AppServices(
        load_profile(profile, env=ENV),
        AppSettings(session_store="sqlite", sqlite_path=":memory:"),
        SqliteSessionStore(":memory:"),
        LOG,
        copilot_factory=lambda: SimpleNamespace(),
        registry_service=SimpleNamespace(list_prompts=lambda: []),
        doctor_factory=runner if factory == "runner" else factory,
    )
    return TestClient(create_app(services))


def test_state_before_any_run(tmp_path):
    assert _client(tmp_path).get("/api/platform/doctor").json() == {"available": True, "ran": False}


def test_run_returns_counts_groups_asks_and_suggested_values(tmp_path):
    body = _client(tmp_path, probe=FakeWorkspaceProbe(secrets={})).post("/api/platform/doctor/run").json()
    assert body["available"] and body["ran"] and body["ok"] is False
    assert body["runs_as"] == "name@…"
    assert body["counts"]["MISSING"] >= 2 and body["counts"]["OK"] >= 1
    groups = {f["group"] for f in body["findings"]}
    assert {"access", "config"} <= groups
    secret = next(f for f in body["findings"] if f["item"] == "secret")
    assert secret["file"] == "config/workspace.yaml" and secret["line"] and secret["status"] == "MISSING"
    asks = {(a["item"], a["status"]) for a in body["asks"]}
    assert ("catalog", "MISSING") in asks and ("secret", "MISSING") in asks
    assert "host: https://adb-1.azuredatabricks.net" in body["suggested_yaml"]


def test_result_never_contains_a_full_email_address(tmp_path):
    body = _client(tmp_path).post("/api/platform/doctor/run").json()
    assert "name@corp.com" not in json.dumps(body)


def test_state_after_a_run_returns_the_same_result(tmp_path):
    client = _client(tmp_path)
    ran = client.post("/api/platform/doctor/run").json()
    assert client.get("/api/platform/doctor").json() == ran


def test_clean_workspace_is_ok(tmp_path):
    workspace = write_workspace(tmp_path)
    (tmp_path / "repo").mkdir(exist_ok=True)

    class Clean:
        user = "name@corp.com"

        def run(self):
            return [AccessResult("identity", A_OK, "signed in")]

    clean = lambda: DoctorRunner(
        lambda: load_workspace_config(workspace), FakeWorkspaceProbe(), Clean(), CodeScanner(tmp_path / "repo"), LOG
    )
    body = _client(tmp_path, factory=clean).post("/api/platform/doctor/run").json()
    assert body["ok"] is True and body["counts"]["MISSING"] == 0 and body["asks"] == []


def test_local_profile_is_unavailable_not_an_error(tmp_path):
    client = _client(tmp_path, profile="local")
    for response in (client.get("/api/platform/doctor"), client.post("/api/platform/doctor/run")):
        assert response.status_code == 200
        body = response.json()
        assert body["available"] is False and "Databricks" in body["reason"]


def test_runner_that_cannot_be_built_is_unavailable_with_a_reason(tmp_path):
    def broken():
        raise ConfigurationError("Profile 'x' has no 'platform' section")

    body = _client(tmp_path, factory=broken).post("/api/platform/doctor/run").json()
    assert body["available"] is False and "platform" in body["reason"]


def test_unexpected_build_failure_gives_a_generic_reason(tmp_path):
    def broken():
        raise ValueError("cannot configure default credentials: token=abc123")

    body = _client(tmp_path, factory=broken).post("/api/platform/doctor/run").json()
    assert body["available"] is False and "abc123" not in json.dumps(body)
