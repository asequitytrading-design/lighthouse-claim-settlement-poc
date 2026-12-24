"""Separation of duties end to end (AC8, ADR-028 rule 2; AC13, ADR-029 self-approval per organization):
API decision/publish, the organization setting, the review queue marks and CLI promote."""

import io
import logging
from dataclasses import replace
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from lighthouse_poc import cli
from lighthouse_poc.access import RoleCatalog
from lighthouse_poc.access.admin import AccessAdmin
from lighthouse_poc.access.authorizer import Authorizer
from lighthouse_poc.access.cli import cli_access
from lighthouse_poc.access.errors import NotSignedIn
from lighthouse_poc.access.memory_store import MemoryAccessStore
from lighthouse_poc.access.model import AccessMode
from lighthouse_poc.access.providers import DevDirectory, DevPersonaProvider
from lighthouse_poc.access.runtime import AccessRuntime
from lighthouse_poc.access.signin import SignInService
from lighthouse_poc.access.sod import AUTHOR_TAG, authors_of, permission_for
from lighthouse_poc.api.app import create_app
from lighthouse_poc.api.services import AppServices
from lighthouse_poc.api.settings import AppSettings
from lighthouse_poc.config import load_profile
from lighthouse_poc.platform.eval_records import release_rows
from lighthouse_poc.sessions.store import SqliteSessionStore

LOG = logging.getLogger("test_access_sod")
DIRECTORY = DevDirectory.load()
NAME = "lh.claims.intake_triage"


class Registry:
    def __init__(self):
        self.tags, self.decisions, self.published = {}, [], []

    def list_prompts(self):
        return [{"name": NAME}]

    def register(self, name, template, note, base, user=None, author_principal=None):
        version = str(len(self.tags) + 1)
        self.tags[version] = {AUTHOR_TAG: author_principal} if author_principal else {}
        return {"name": name, "version": version}

    def version_tags(self, name, version):
        return self.tags.get(str(version), {})

    def decide(self, name, version, run_id, decision, reviewer, rationale, publish, user=None, principals=None):
        self.decisions.append((version, decision, principals))
        return {"recorded": True, "published": publish and decision == "approved"}

    def publish(self, name, version, user=None):
        self.published.append(version)
        return {"published": version}


def _runtime(mode="enforce"):
    store = MemoryAccessStore(LOG)
    auth = Authorizer(RoleCatalog.load(), store, mode=mode, audit=store, logger=LOG)
    return AccessRuntime(
        AccessMode(mode),
        auth.catalog,
        auth,
        DevPersonaProvider(DIRECTORY),
        store,
        SignInService(store, auth),
        AccessAdmin(store, auth),
        DIRECTORY,
        DIRECTORY.issuer,
    )


def _app(mode="enforce"):
    runtime, registry = _runtime(mode), Registry()
    services = AppServices(
        load_profile("local", env={}),
        AppSettings(session_store="sqlite", sqlite_path=":memory:"),
        SqliteSessionStore(":memory:"),
        LOG,
        query=lambda sql: [],
        registry_service=registry,
    )
    services.access_runtime = runtime
    services.catalog.use_cases = lambda: []
    services.prompt_published = lambda: None
    return create_app(services), runtime, registry


def _person(app, persona):
    client = TestClient(app)
    assert client.post("/auth/dev/login", json={"persona": persona}).status_code == 200
    client.headers["x-lighthouse-csrf"] = client.cookies.get("lh_csrf")
    return client


def _block(admin):
    """The org admin blocks self-approval in Platform Team (AC13)."""
    done = admin.post("/api/access/orgs/agenticplatform/settings", json={"self_approval": "blocked"})
    assert done.status_code == 200 and done.json()["self_approval"] == "blocked"


DECISION = {
    "run_id": "run-1",
    "decision": "approved",
    "reviewer": "Reviewer, claims SME",
    "rationale": "Reviewed the evidence and the failing cases.",
    "publish": True,
}
VERSION = {"template": "Hello", "change_note": "first version"}


def test_author_cannot_approve_or_publish_their_own_version_where_the_org_blocks_it():
    app, runtime, registry = _app()
    admin = _person(app, "ap-admin")  # org admins approve, but not their own work
    _block(admin)
    assert admin.post(f"/api/prompts/{NAME}/versions", json=VERSION).json()["version"] == "1"
    own = admin.post(f"/api/prompts/{NAME}/versions/1/decision", json=DECISION)
    assert own.status_code == 403 and own.json()["detail"]["code"] == "separation_of_duties"
    assert admin.post(f"/api/prompts/{NAME}/versions/1/publish").status_code == 403
    assert registry.decisions == [] and registry.published == []


def test_another_reviewer_approves_and_the_record_names_both_principals():
    app, runtime, registry = _app()
    admin, reviewer = _person(app, "ap-admin"), _person(app, "ap-reviewer")
    admin.post(f"/api/prompts/{NAME}/versions", json=VERSION)
    assert reviewer.post(f"/api/prompts/{NAME}/versions/1/decision", json=DECISION).status_code == 200
    version, decision, principals = registry.decisions[-1]
    author = admin.get("/api/me").json()["principal"]["principal_id"]
    me = reviewer.get("/api/me").json()["principal"]["principal_id"]
    assert principals == {
        "org_id": "agenticplatform",
        "author_principal_id": author,
        "reviewer_principal_id": me,
        "self_approved": False,
    }


def test_self_approval_is_allowed_by_default_and_recorded():
    """AC-D11: a developer approves and publishes their own version; the decision says so."""
    app, runtime, registry = _app()
    developer = _person(app, "ap-developer")
    me = developer.get("/api/me").json()
    assert me["active_org"]["self_approval"] == "allowed"
    runtime.store.assign_resource("prompt", NAME, "agenticplatform", me["principal"]["principal_id"])
    assert developer.post(f"/api/prompts/{NAME}/versions", json=VERSION).status_code == 200
    assert developer.post(f"/api/prompts/{NAME}/versions/1/decision", json=DECISION).status_code == 200
    assert developer.post(f"/api/prompts/{NAME}/versions/1/publish").status_code == 200
    _, decision, principals = registry.decisions[-1]
    pid = me["principal"]["principal_id"]
    assert principals == {
        "org_id": "agenticplatform",
        "author_principal_id": pid,
        "reviewer_principal_id": pid,
        "self_approved": True,
    }
    assert registry.published == ["1"]


def test_only_org_admins_change_the_setting_and_it_is_audited():
    app, runtime, registry = _app()
    developer, reviewer, viewer = (_person(app, p) for p in ("ap-developer", "ap-reviewer", "ap-viewer"))
    for person in (developer, reviewer, viewer):
        refused = person.post("/api/access/orgs/agenticplatform/settings", json={"self_approval": "blocked"})
        assert refused.status_code == 403
    admin = _person(app, "ap-admin")
    assert admin.post("/api/access/orgs/agenticplatform/settings", json={"self_approval": "maybe"}).status_code == 422
    _block(admin)
    assert any(
        e["action"] == "org.settings.manage" and e["reason"] == "self_approval=blocked" for e in runtime.store.events
    )
    platform = _person(app, "platform-admin")  # superadmins manage every org's settings
    done = platform.post("/api/access/orgs/agenticplatform/settings", json={"self_approval": "allowed"})
    assert done.status_code == 200 and runtime.store.get_org("agenticplatform").allows_self_approval


def test_review_queue_marks_what_each_person_may_decide():
    app, runtime, registry = _app()
    developer = _person(app, "ap-developer")
    pid = developer.get("/api/me").json()["principal"]["principal_id"]
    entry = {
        "name": NAME,
        "short_name": "intake_triage",
        "version": "1",
        "status": "pending",
        "author_principal_id": pid,
    }
    registry.review_queue = lambda: {"pending": [dict(entry)], "approved": [], "decided": [], "unavailable": []}
    assert developer.get("/api/review/queue").json()["pending"] == []  # neither theirs nor shared (ADR-043)
    runtime.store.assign_resource("prompt", NAME, "agenticplatform", pid)
    mine = developer.get("/api/review/queue").json()["pending"][0]
    assert mine["yours"] and mine["can_decide"]  # allowed: their own work too
    admin = _person(app, "ap-admin")
    _block(admin)
    mine = developer.get("/api/review/queue").json()["pending"][0]
    assert mine["yours"] and not mine["can_decide"]  # blocked: someone else decides
    theirs = admin.get("/api/review/queue").json()["pending"][0]
    assert not theirs["yours"] and theirs["can_decide"]
    viewer = _person(app, "ap-viewer")
    assert viewer.get("/api/review/queue").json()["pending"] == []
    runtime.store.add_share("prompt", NAME, "agenticplatform", "org", "agenticplatform", "view", False, pid)
    assert not viewer.get("/api/review/queue").json()["pending"][0]["can_decide"]


def test_org_admin_approves_a_developers_version():
    app, runtime, registry = _app()
    _block(_person(app, "ap-admin"))
    developer = _person(app, "ap-developer")
    me = developer.get("/api/me").json()["principal"]["principal_id"]
    runtime.store.assign_resource("prompt", NAME, "agenticplatform", me)  # the developer owns the prompt
    assert developer.post(f"/api/prompts/{NAME}/versions", json=VERSION).status_code == 200
    assert developer.post(f"/api/prompts/{NAME}/versions/1/decision", json=DECISION).status_code == 403
    admin = _person(app, "ap-admin")
    assert admin.post(f"/api/prompts/{NAME}/versions/1/decision", json=DECISION).status_code == 200
    assert admin.post(f"/api/prompts/{NAME}/versions/1/publish").status_code == 200


def test_the_author_may_reject_their_own_version():
    app, _, registry = _app()
    admin = _person(app, "ap-admin")
    admin.post(f"/api/prompts/{NAME}/versions", json=VERSION)
    rejected = admin.post(f"/api/prompts/{NAME}/versions/1/decision", json={**DECISION, "decision": "rejected"})
    assert rejected.status_code == 200 and registry.decisions[-1][1] == "rejected"


def test_audit_mode_records_self_approval_but_lets_it_through():
    app, runtime, registry = _app("audit")
    admin = _person(app, "ap-admin")
    _block(admin)
    admin.post(f"/api/prompts/{NAME}/versions", json=VERSION)
    assert admin.post(f"/api/prompts/{NAME}/versions/1/decision", json=DECISION).status_code == 200
    assert any(e["reason"] == "separation_of_duties" and e["outcome"] == "would_deny" for e in runtime.store.events)


def test_permissions_and_authors():
    assert (
        permission_for("rejected") == "prompt.version.reject" and permission_for("approved") == "prompt.version.approve"
    )
    assert authors_of({AUTHOR_TAG: "p1"}) == frozenset({"p1"}) and authors_of({}) == frozenset()


def test_release_decision_row_carries_org_and_principals():
    record = SimpleNamespace(
        record_id="d1",
        prompt_name=NAME,
        prompt_version="2",
        decision="approved",
        reviewer="R",
        rationale="r",
        run_id="run",
        combined_score=0.9,
        verdict="ready",
        model_service="m",
        dataset_version="1",
        evaluated_git_commit="abc",
        decided_at="2026-12-14T10:00:00",
        org_id="group-benefits",
        author_principal_id="a",
        reviewer_principal_id="b",
    )
    row = release_rows(record, "uc", None)["release_decision"][0]
    assert (row.org_id, row.author_principal_id, row.reviewer_principal_id) == ("group-benefits", "a", "b")


# ---------------------------------------------------------------------- CLI
def _cli_runtime():
    runtime = _runtime()
    runtime.ensure_directory()
    for persona in ("ap-admin", "ap-reviewer"):
        runtime.signin.sign_in(runtime.provider.identify(persona))
    return runtime


def test_cli_needs_a_known_user_when_access_is_on():
    profile = load_profile("local", env={})
    assert cli_access(profile, LOG) is None  # access off
    on = replace(profile, access=replace(profile.access, mode="enforce"))
    with pytest.raises(NotSignedIn):
        cli_access(on, LOG, env={}, runtime=_cli_runtime())
    with pytest.raises(NotSignedIn):
        cli_access(on, LOG, env={"LIGHTHOUSE_USER": "stranger@corp.example"}, runtime=_cli_runtime())
    found = cli_access(on, LOG, env={"LIGHTHOUSE_USER": "AP.Reviewer@corp.example"}, runtime=_cli_runtime())
    assert found.principal.email == "ap.reviewer@corp.example"


def test_cli_promote_follows_the_org_setting(monkeypatch):
    from tests.test_approval import BASE, CliRegistry, FakeClient, run

    runtime = _cli_runtime()
    author = runtime.store.find_by_email("ap.admin@corp.example")[0].principal_id

    class Authored(CliRegistry):
        def load(self, name, version):
            return replace_ns(super().load(name, version), tags={AUTHOR_TAG: author})

    def replace_ns(ns, **kw):
        return SimpleNamespace(**{**vars(ns), **kw})

    profile = load_profile("local", env={})
    profile = replace(profile, access=replace(profile.access, mode="enforce"))

    def promote(user):
        client = FakeClient()
        client.get_run = lambda run_id: run()
        out = io.StringIO()
        ctx = cli.Context(
            profile, LOG, Authored(champion=1), "lh.claims.claim_settlement_review", out, tracking_client=client
        )
        ctx.access_runtime = runtime
        monkeypatch.setenv("LIGHTHOUSE_USER", user)
        return (
            cli.main(["promote", "--prompt", "2", *BASE], out=out, context_factory=lambda a, o: ctx),
            out.getvalue(),
            client,
        )

    code, out, client = promote("ap.admin@corp.example")
    assert code == 0 and client.aliases == {"champion": 2}  # allowed by default (AC13)
    runtime.store.set_org_self_approval("agenticplatform", "blocked")
    code, out, client = promote("ap.admin@corp.example")
    assert code != 0 and client.aliases == {}
    code, out, client = promote("ap.reviewer@corp.example")
    assert code == 0 and client.aliases == {"champion": 2}
