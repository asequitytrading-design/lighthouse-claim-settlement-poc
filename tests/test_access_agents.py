"""Agents, conversations and service principals per organization (AC10, ADR-028)."""

import json
import logging
from dataclasses import replace
from types import SimpleNamespace

import pytest
from job_harness import chat_worker

from lighthouse_poc.access import Scope
from lighthouse_poc.access.cli import cli_access
from lighthouse_poc.access.errors import NotSignedIn, PermissionDenied
from lighthouse_poc.access.model import PrincipalKind
from lighthouse_poc.agents.core.agent import AgentEvent
from lighthouse_poc.config import load_profile
from lighthouse_poc.platform.agent_registry import DEFAULT_AGENT
from tests.test_access_enforcement import Person, _app

GB_AGENT = replace(
    DEFAULT_AGENT, agent_id="dental_copilot", display_name="Dental copilot", is_default=False, org_id="group-benefits"
)


class Copilot:
    def run(self, message, history=None, model_key=None):
        yield AgentEvent("answer", {"text": "ok", "citations": []})
        yield AgentEvent("done", {})


def _services(app):
    for route in app.routes:
        for cell in getattr(getattr(route, "endpoint", None), "__closure__", None) or ():
            if type(cell.cell_contents).__name__ == "AppServices":
                return cell.cell_contents
    raise AssertionError("services not found")


def _agents_app(mode="enforce"):
    app, runtime, _ = _app(mode)
    services = _services(app)
    services._agent_registry = SimpleNamespace(
        entries=lambda: ([DEFAULT_AGENT, GB_AGENT], {"source": "registry"}),
        get=lambda a: next((e for e in (DEFAULT_AGENT, GB_AGENT) if e.agent_id == a), None),
    )
    services.chats._copilot_factory = lambda: Copilot()
    services.copilot_factory = lambda: Copilot()
    chat_worker(services)  # chat turns are jobs (Q11)
    return app, runtime, services


def _chat(person, agent="claims_copilot", session=None):
    response = person.client.post(
        "/api/chat",
        json={"message": "hello", "agent_id": agent, "session_id": session},
        headers={"x-lighthouse-csrf": person.client.cookies.get("lh_csrf")},
    )
    events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
    return events


def test_agents_list_only_the_active_orgs():
    app, _, _ = _agents_app()
    ap = Person(app, "ap-viewer")
    assert [a["id"] for a in ap.get("/api/agents").json()["agents"]] == ["claims_copilot"]
    gb = Person(app, "gb-admin", org="group-benefits")
    assert [a["id"] for a in gb.get("/api/agents").json()["agents"]] == ["dental_copilot"]


def test_another_orgs_agent_cannot_be_called():
    app, _, _ = _agents_app()
    developer = Person(app, "ap-developer")
    events = _chat(developer, "dental_copilot")
    assert any(e.get("type") == "error" and e.get("category") == "agent_unavailable" for e in events)


def test_conversations_are_private_and_carry_principal_and_org():
    app, _, services = _agents_app()
    alice, bob = Person(app, "ap-developer"), Person(app, "ap-admin")
    events = _chat(alice)
    session_id = next(e["session_id"] for e in events if e.get("type") == "session")
    stored = services.store.get(session_id)
    assert stored.principal_id == alice.get("/api/me").json()["principal"]["principal_id"]
    assert stored.org_id == "agenticplatform"
    assert [s["session_id"] for s in alice.get("/api/sessions").json()["sessions"]] == [session_id]
    assert bob.get("/api/sessions").json()["sessions"] == []
    assert bob.get(f"/api/sessions/{session_id}").status_code == 404
    deleted = bob.client.delete(
        f"/api/sessions/{session_id}", headers={"x-lighthouse-csrf": bob.client.cookies.get("lh_csrf")}
    )
    assert deleted.status_code == 404 and services.store.get(session_id) is not None
    continued = _chat(bob, session=session_id)
    assert any(e.get("type") == "error" for e in continued)


def test_audit_mode_records_owners_but_hides_nothing():
    app, _, services = _agents_app("audit")
    alice, bob = Person(app, "ap-developer"), Person(app, "ap-admin")
    session_id = next(e["session_id"] for e in _chat(alice) if e.get("type") == "session")
    assert services.store.get(session_id).principal_id is not None
    assert [s["session_id"] for s in bob.get("/api/sessions").json()["sessions"]] == [session_id]


# --------------------------------------------------------------- service principals
def _signed(runtime, persona):
    runtime.ensure_directory()
    _, ctx = runtime.signin.sign_in(runtime.provider.identify(persona))
    return ctx.principal


def test_org_admin_creates_a_service_principal_for_ci():
    _, runtime, _ = _app()
    admin = _signed(runtime, "gb-admin")
    sp, binding = runtime.admin.create_service_principal(admin, "group-benefits", "ci-evaluations", "developer")
    assert sp.kind is PrincipalKind.SERVICE and binding.scope == Scope.org("group-benefits")
    assert runtime.authorizer.permissions(sp, "group-benefits").as_dict()["all"].count("eval.run") == 1
    assert any(e["action"] == "service_principal.create" for e in runtime.store.events)


def test_developers_and_other_orgs_cannot_create_service_principals():
    _, runtime, _ = _app()
    with pytest.raises(PermissionDenied):
        runtime.admin.create_service_principal(_signed(runtime, "ap-developer"), "agenticplatform", "ci")
    with pytest.raises(PermissionDenied):
        runtime.admin.create_service_principal(_signed(runtime, "ap-admin"), "group-benefits", "ci")


def test_a_service_principal_never_gets_more_than_its_creator():
    from lighthouse_poc.access.errors import BindingChangeRefused

    _, runtime, _ = _app()
    with pytest.raises(BindingChangeRefused):
        runtime.admin.create_service_principal(_signed(runtime, "gb-admin"), "group-benefits", "ci", "superadmin")


def test_cli_runs_as_a_service_principal_by_id():
    _, runtime, _ = _app()
    sp, _ = runtime.admin.create_service_principal(_signed(runtime, "gb-admin"), "group-benefits", "ci")
    profile = load_profile("local", env={})
    profile = replace(profile, access=replace(profile.access, mode="enforce"))
    found = cli_access(
        profile, logging.getLogger("t"), env={"LIGHTHOUSE_PRINCIPAL_ID": sp.principal_id}, runtime=runtime
    )
    assert found.principal.principal_id == sp.principal_id
    user = runtime.store.find_by_email("gb.admin@corp.example")[0]
    with pytest.raises(NotSignedIn):  # a person's ID is not a service login
        cli_access(profile, logging.getLogger("t"), env={"LIGHTHOUSE_PRINCIPAL_ID": user.principal_id}, runtime=runtime)
    runtime.store.set_principal_active(sp.principal_id, False)
    with pytest.raises(NotSignedIn):
        cli_access(profile, logging.getLogger("t"), env={"LIGHTHOUSE_PRINCIPAL_ID": sp.principal_id}, runtime=runtime)
