"""A profile whose prompts are in open-source MLflow (no catalog.schema) and that has no dataset store of its
own (`platform.dataset_store: unity_catalog`): use cases and the datasets page still work, without datasets, and say so with a catalogued notice (ADR-023)."""
import logging
from dataclasses import replace
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from lighthouse_poc.api.app import create_app
from lighthouse_poc.api.services import AppServices
from lighthouse_poc.api.settings import AppSettings
from lighthouse_poc.config import load_profile
from lighthouse_poc.sessions.store import SqliteSessionStore

LOG = logging.getLogger("test")


@pytest.fixture(autouse=True)
def _no_usage_recording(monkeypatch):
    monkeypatch.setenv("LIGHTHOUSE_RECORD_USAGE", "false")


def _client():
    profile = load_profile("local-postgres", env={"LIGHTHOUSE_PLATFORM_PREFIX": "", "LIGHTHOUSE_RECORD_USAGE": "false"})
    profile = replace(profile, platform=replace(profile.platform, dataset_store="unity_catalog"))
    assert "." not in profile.prompt_name                     # the case this covers
    services = AppServices(profile, AppSettings(session_store="sqlite", sqlite_path=":memory:"),
                           SqliteSessionStore(":memory:"), LOG, query=lambda sql: [], 
                           registry_service=SimpleNamespace(list_prompts=lambda: []))
    return TestClient(create_app(services), raise_server_exceptions=False), services


def test_use_cases_are_listed_without_evaluation_datasets():
    client, services = _client()
    assert services.datasets_available() is False
    response = client.get("/api/usecases")
    assert response.status_code == 200
    cases = [u for u in response.json()["use_cases"] if not u.get("error")]
    assert cases and all(u["golden"]["available"] is False and u["golden"]["name"] is None for u in cases)
    assert all(u["dataset"]["cases"] > 0 for u in cases)       # seed files still counted


def test_datasets_page_lists_seed_files_with_a_notice():
    client, _ = _client()
    body = client.get("/api/datasets").json()
    assert body["notice"]["code"] == "datasets_unavailable" and body["notice"]["severity"] == "info"
    assert "could not be loaded" not in body["notice"]["message"]           # nothing failed here
    assert "docs/portability.md" not in str(body)              # never the raw exception text
    assert body["datasets"] and all(d["source"] == "golden_set" for d in body["datasets"])


def test_dataset_operations_answer_with_the_catalogued_notice():
    client, _ = _client()
    response = client.get("/api/datasets/x.y.z/versions")
    assert response.status_code == 409
    body = response.json()["detail"]
    assert body["code"] == "datasets_unavailable" and body["title"] == "Evaluation datasets are not available in this environment"
    assert "Unity Catalog prompt name" not in str(body)
