"""PF4: a lighter start. The UI shell waits for one call (`/api/bootstrap`); `/api/health` is a liveness check that
does no configuration work, and the full check moved to `/api/health/deep`.

The UI's part (the model list fetched once, Home's calls cancelled on leaving, no Home call for a switched-off
feature) is tested with Node's test runner in `apps/lighthouse_demo/web/src/lib/*.test.ts` (`npm test`); the checks
at the end of this file keep the components on those helpers.
"""

from __future__ import annotations

import re
from pathlib import Path

from fastapi.testclient import TestClient

from tests.test_access_enforcement import Person, _app
from tests.test_api import _client

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "apps" / "lighthouse_demo" / "web" / "src"


# ------------------------------------------------------------------ liveness and the deep check
def test_liveness_does_no_configuration_work(monkeypatch):
    client, _, seen = _client()
    calls = []
    import lighthouse_poc.gateway as gateway

    monkeypatch.setattr(gateway, "build_auth", lambda auth: calls.append("auth"))
    for _ in range(3):
        body = client.get("/api/health").json()
    assert seen == [], "liveness must not read the live settings (a warehouse query on Databricks)"
    assert calls == [], "liveness must not build model-connection credentials"
    assert body["status"] == "ok" and body["profile"] == "databricks" and body["features"]["registry"] is True
    assert {"workspace_auth", "live_settings", "lakebase", "session_store"}.isdisjoint(body)


def test_the_deep_check_reads_the_live_settings_and_reports_the_connection():
    client, _, seen = _client({"app_config": [{"config_key": "default_model", "config_value": "alt-llama"}]})
    body = client.get("/api/health/deep").json()
    assert any("app_config" in sql for sql in seen)  # the configuration refresh moved here
    assert body["live_settings"]["default_model"] == "alt-llama"
    assert {"workspace_auth", "session_store", "copilot", "features"} <= set(body)


def test_the_deep_check_needs_a_signed_in_person_when_enforced_and_liveness_does_not():
    app, _, _ = _app("enforce")
    anonymous = TestClient(app)
    assert anonymous.get("/api/health").status_code == 200
    refused = anonymous.get("/api/health/deep")
    assert refused.status_code == 401 and refused.json()["detail"]["code"] == "not_signed_in"
    assert Person(app, "ap-viewer").get("/api/health/deep").status_code == 200


# ------------------------------------------------------------------ bootstrap
def test_bootstrap_gives_the_shell_everything_in_one_call_signed_out():
    app, _, _ = _app("enforce")
    body = TestClient(app).get("/api/bootstrap").json()
    assert body["me"] == {"signed_in": False, "access_mode": "enforce"}
    assert body["providers"]["provider"] == "dev" and body["providers"]["personas"]
    assert body["features"]["registry"] is True and body["profile"] == "local"


def test_bootstrap_signed_in_equals_me_and_providers():
    app, _, _ = _app("enforce")
    person = Person(app, "ap-admin")
    body = person.get("/api/bootstrap").json()
    assert body["me"] == person.get("/api/me").json()
    assert body["providers"] == person.get("/auth/providers").json()
    assert "org.member.manage" in body["me"]["permissions"]["all"]


def test_bootstrap_with_access_control_off():
    app, _, _ = _app("off")
    body = TestClient(app).get("/api/bootstrap").json()
    assert body["me"]["access_mode"] == "off" and body["me"]["signed_in"] is False
    assert set(body) == {"me", "providers", "features", "profile"}


# ------------------------------------------------------------------ the UI uses them
def _src(path: str) -> str:
    """The source with whitespace removed, so the formatter's line breaks do not matter."""
    return re.sub(r"\s+", "", (SRC / path).read_text())


def test_the_ui_starts_with_one_bootstrap_call():
    access = _src("components/Access.tsx")
    assert "access.bootstrap()" in access
    assert "access.providers()" not in access, "the sign-in options come with the bootstrap call"
    app = _src("App.tsx")
    assert "api.models()" not in app and "api.health()" not in app, "the shell starts nothing before the bootstrap"


def test_the_model_list_is_fetched_in_one_place():
    offenders = [
        str(p.relative_to(SRC))
        for p in SRC.rglob("*.ts*")
        if "generated" not in p.parts and p.name != "api.ts" and re.search(r"\bapi\.models\(\)", p.read_text())
    ]
    assert offenders == ["lib/useModels.ts"], f"use useModels() (src/lib/useModels.ts): {offenders}"


def test_home_cards_are_planned_from_the_features_and_cancelled_on_leaving():
    home = _src("components/Home.tsx")
    assert "homeLoads(" in home and "returnqueued(fetcher" in home  # the effect returns the load's cancel
    assert "startLoad(" in _src("lib/loadQueue.ts") and "cancel?.()" in _src("lib/loadQueue.ts")  # X-109
    assert "api.health" not in home


def test_only_the_deep_check_is_read_for_status():
    for path in ("components/LakebaseTab.tsx", "App.tsx"):
        assert "api.health()" not in _src(path)
    assert 'healthDeep:()=>json<Record<string,any>>("/api/health/deep")' in _src("api.ts")


def test_the_ui_unit_tests_cover_the_start():
    for name in ("shared.test.ts", "abortScope.test.ts", "homeLoads.test.ts"):
        assert (SRC / "lib" / name).exists(), name


def test_a_failed_start_shows_a_notice_with_a_retry_instead_of_opening_the_app():
    access = _src("components/Access.tsx")
    assert "setStartError(e)" in access and "retryStart:start" in access
    assert "if(startError!=null)return<StartFailederror={startError}onRetry={retryStart}/>" in access
    assert "<ErrorNoticeerror={error}onRetry={onRetry}/>" in access  # catalogued notice (ADR-023), never raw text
