"""What is shown before something is retired or revoked (X-46): the same checks as the action, and nothing changes."""

import json
from types import SimpleNamespace

import pytest
from test_access_enforcement import Person, give
from test_eval_config import BASE, BODY, PROMPT, app, world  # noqa: F401  (fixtures)
from test_eval_config import CASE
from test_prompt_sharing import MINE, SHARES
from test_prompt_sharing import world as shared  # noqa: F401  (fixture)

from lighthouse_poc.api.registry import PromptRegistryService
from lighthouse_poc.exceptions import PromptRetireRefused
from lighthouse_poc.impact import count, named

SCORER = f"/api/usecases/{CASE}/scorers/reply_no_amount/versions/1"


def test_a_scorer_a_configuration_uses_is_not_retired(app):  # noqa: F811
    """Retiring it would leave a configuration that cannot run; archived, it is free."""
    dev = Person(app, "ap-developer")
    give(app.state.services.access_runtime, PROMPT, dev)
    admin = Person(app, "ap-admin")
    assert admin.get(f"{SCORER}/impact").json() == {"blockers": [], "next": [], "effects": []}
    saved = dev.post(BASE, BODY).json()
    shown = admin.get(f"{SCORER}/impact").json()
    assert shown["blockers"] == ["saved configurations use version 1 (First test)"] and "archive" in shown["next"][0]
    retire = {"decision": "retired", "note": "too strict"}
    refused = admin.post(f"{SCORER}/decision", retire)
    assert refused.status_code == 409 and "First test" in refused.json()["detail"]
    assert admin.get(f"/api/usecases/{CASE}/scorers/reply_no_amount").json()["versions"][0]["status"] == "approved"
    assert dev.post(f"{BASE}/{saved['config_id']}/archive", {}).status_code == 200
    assert admin.post(f"{SCORER}/decision", retire).status_code == 200


def test_a_use_case_names_what_becomes_read_only(app, monkeypatch):  # noqa: F811
    admin = Person(app, "ap-admin")
    dev = Person(app, "ap-developer")
    give(app.state.services.access_runtime, PROMPT, dev)
    dev.post(BASE, BODY)
    open_prompt = admin.get(f"/api/usecases/{CASE}/impact").json()
    assert "not retired" in " ".join(open_prompt["blockers"]) and open_prompt["effects"] == []
    refused = admin.post(f"/api/usecases/{CASE}/retire", {})
    assert refused.status_code == 409 and all(
        b in refused.json()["detail"] for b in open_prompt["blockers"]
    )  # one check, not two
    app.state.services.registry_service.list_prompts = lambda: []
    free = admin.get(f"/api/usecases/{CASE}/impact").json()
    assert (
        free["blockers"] == []
        and any("First test" in e for e in free["effects"])
        and any("reply_no_amount" in e for e in free["effects"])
    )
    assert Person(app, "ap-viewer").get(f"/api/usecases/{CASE}/impact").status_code == 403


def test_configurations_are_counted_by_model(world):  # noqa: F811
    rows = [
        {"config_id": "a", "models": '["small", "big"]', "judge_model": "judge"},
        {"config_id": "b", "models": '["big"]', "judge_model": "small"},
        {"config_id": "c", "models": None, "judge_model": "judge"},
    ]
    world.configs._query, world.configs._queries = (
        (lambda sql: rows),
        lambda: SimpleNamespace(eval_config_models=lambda: "sql"),
    )
    assert [world.configs.using_model(k) for k in ("small", "big", "judge", "other")] == [2, 2, 2, 0]


def _registry(rows):
    changed = []
    service = PromptRegistryService.__new__(PromptRegistryService)
    service._versions = lambda name: rows
    service.logger = SimpleNamespace(info=lambda *a, **k: changed.append(a[0]))
    service.registry = SimpleNamespace(delete_alias=lambda *a: changed.append(a))
    service.invalidate = lambda: changed.append("invalidate")
    return service, changed


def test_asking_about_a_prompt_changes_and_counts_nothing():
    rows = [
        {"version": "2", "status": "published", "aliases": ["champion"]},
        {"version": "1", "status": "approved", "aliases": []},
    ]
    service, changed = _registry(rows)
    assert service.retire_versions("lh.p", ["2"], check=True)["unpublished"] is True
    assert service.retire_prompt("lh.p", check=True)["versions"] == ["2", "1"]
    with pytest.raises(PromptRetireRefused) as no:
        service.retire_prompt("lh.p", agents_using=lambda n: ["Triage"], check=True)
    assert no.value.reasons == ["it is attached to the agent Triage"] and len(no.value.steps) == 1
    assert changed == []


def test_the_prompt_dialog_hears_of_agents_and_shares(shared):  # noqa: F811
    owner, seen = shared.owner, []

    def retire(name, **checks):
        seen.append(checks["check"])
        return {"versions": ["2"], "unpublished": False}

    shared.registry.retire_prompt = retire
    Person(shared.app, "gb-developer")  # known after a first sign-in
    owner.post(SHARES, {"access": "view", "email": "gb.developer@corp.example"})
    found = owner.get(f"/api/prompts/{MINE}/impact").json()
    assert seen == [True] and found["blockers"] == [] and "1 person" in found["effects"][0]
    assert Person(shared.app, "ap-viewer").get(f"/api/prompts/{MINE}/impact").status_code == 403
    assert owner.get(f"/api/prompts/{MINE}/impact?versions=x").status_code == 422


def test_revoking_a_role_names_the_prompts_left_behind(shared):  # noqa: F811
    viewer, admin = Person(shared.app, "ap-viewer"), Person(shared.app, "ap-admin")
    members = admin.get("/api/access/orgs/agenticplatform/members?limit=100").json()["members"]
    of = {m["email"]: m for m in members}
    url = "/api/access/bindings/{}/impact"
    found = admin.get(url.format(of["ap.developer@corp.example"]["binding_id"])).json()
    assert found["blockers"] == [] and any("own 1 prompt" in e for e in found["effects"])
    mine = admin.get(url.format(of["ap.admin@corp.example"]["binding_id"])).json()
    assert mine["blockers"] == ["nobody changes their own roles"]
    assert viewer.get(url.format(of["ap.developer@corp.example"]["binding_id"])).status_code in (403, 409)
    assert len(admin.get("/api/access/orgs/agenticplatform/members?limit=100").json()["members"]) == len(members)
    top = Person(shared.app, "platform-admin")
    assert "stop" in top.get("/api/access/orgs/agenticplatform/impact").json()["effects"][0]
    assert admin.get("/api/access/orgs/agenticplatform/impact").status_code == 403


def test_names_and_counts_stay_short():
    assert (
        named("abcdefg") == "a, b, c, d, e and 2 more"
        and count(1, "person", "people") == "1 person"
        and count(2, "role") == "2 roles"
    )
    assert json.dumps(named([])) == '""'
