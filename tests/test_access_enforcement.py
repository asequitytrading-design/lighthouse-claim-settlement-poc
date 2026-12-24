"""Enforcement (AC5, ADR-028): every route declares a permission; orgs see only their own work."""

import logging

from fastapi.routing import APIRoute
import pytest
from fastapi.testclient import TestClient

from lighthouse_poc.access import RoleCatalog
from lighthouse_poc.access.admin import AccessAdmin
from lighthouse_poc.access.authorizer import Authorizer
from lighthouse_poc.access.memory_store import MemoryAccessStore
from lighthouse_poc.access.model import AccessMode
from lighthouse_poc.access.providers import DevDirectory, DevPersonaProvider
from lighthouse_poc.access.runtime import AccessRuntime
from lighthouse_poc.access.signin import SignInService
from lighthouse_poc.api.app import create_app
from lighthouse_poc.api.permissions import ROUTES
from lighthouse_poc.api.services import AppServices
from lighthouse_poc.api.settings import AppSettings
from lighthouse_poc.config import load_profile
from lighthouse_poc.sessions.store import SqliteSessionStore
from tests.access_people import in_second_org

LOG = logging.getLogger("test_access_enforcement")
DIRECTORY = DevDirectory.load()
LEGACY = "lh.claims.claim_settlement_review"  # existed before access control: Platform Team


class Registry:
    """A prompt registry fake: names, versions and creation."""

    def __init__(self):
        self.names = [LEGACY]
        self.registered = []

    def list_prompts(self):
        return [{"name": n, "short_name": n.split(".")[-1]} for n in self.names]

    def create_prompt(self, use_case, template, note, user=None, author_principal=None):
        name = f"lh.claims.{use_case}"
        self.names.append(name)
        return {"name": name, "version": "1"}

    def register(self, name, template, note, base, user=None, author_principal=None):
        self.registered.append((name, user))
        return {"name": name, "version": "2"}

    def version_detail(self, name, version):
        return {"name": name, "version": version}

    def review_queue(self):
        return {"pending": [{"name": n, "version": "1"} for n in self.names], "approved": [], "decided": []}

    def published_prompts(self):
        return self.list_prompts()

    def development_prompts(self):
        return []

    def champion(self, name):
        return None

    def versions(self, name):
        return [{"version": "2", "aliases": []}, {"version": "1", "aliases": []}]

    def deleted_versions(self, name):
        return []

    def retire_versions(self, name, versions, user=None, pinned_by=None, running=None, agents_using=None, check=False):
        self.deleted = getattr(self, "deleted", []) + [(name, tuple(versions))]
        return {"name": name, "versions": versions, "deleted": True}

    def retire_prompt(self, name, user=None, **checks):
        self.deleted = getattr(self, "deleted", []) + [(name, "all")]
        return {"name": name, "versions": ["1", "2"], "deleted": True}

    def created_by(self, name):
        return None


def _app(mode="enforce", web_dist=None, experiments=None, scorer_review=None):
    store = MemoryAccessStore(LOG)
    auth = Authorizer(RoleCatalog.load(), store, mode=mode, audit=store, logger=LOG)
    runtime = AccessRuntime(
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
    registry = Registry()
    services = AppServices(
        load_profile("local", env={}),
        AppSettings(session_store="sqlite", sqlite_path=":memory:", **({"web_dist": web_dist} if web_dist else {})),
        SqliteSessionStore(":memory:"),
        LOG,
        query=lambda sql: [],
        registry_service=registry,
    )
    services.access_runtime = runtime
    services._experiments, services._scorer_review = experiments, scorer_review
    services.catalog.use_cases = lambda: [
        {
            "name": uc,
            "adapter": "chat_prompt",
            "dataset": {"input_variables": ["case"], "cases": 1, "version": "1", "source": "seed.jsonl"},
        }
        for uc in ("intake_triage", "dental_triage", "claim_settlement_review")
    ]
    app = create_app(services)
    app.state.services = services
    return app, runtime, registry


class Person:
    def __init__(self, app, persona, org=None, raise_server_exceptions=True):
        self.client = TestClient(app, raise_server_exceptions=raise_server_exceptions)
        response = self.client.post("/auth/dev/login", json={"persona": persona})
        assert response.status_code == 200, response.text
        if org:
            assert self.post("/api/me/org", {"org_id": org}).status_code == 200

    def post(self, path, body):
        return self.client.post(path, json=body, headers={"x-lighthouse-csrf": self.client.cookies.get("lh_csrf")})

    def get(self, path):
        return self.client.get(path)

    def delete(self, path):
        return self.client.delete(path, headers={"x-lighthouse-csrf": self.client.cookies.get("lh_csrf")})


def give(runtime, name, person, org="agenticplatform"):
    """The person owns the prompt: developers and viewers see only their own prompts and shared ones (ADR-043)."""
    me = person.get("/api/me").json()["principal"]["principal_id"]
    runtime.store.assign_resource("prompt", name, org, me)
    return me


def _prompts(person):
    return sorted(p["short_name"] for p in person.get("/api/prompts").json()["prompts"])


# ------------------------------------------------------------------ coverage
def test_every_route_declares_a_permission():
    app, _, _ = _app()
    declared = {(m, r.path) for r in app.routes if isinstance(r, APIRoute) for m in r.methods}
    missing = sorted(declared - set(ROUTES))
    stale = sorted(
        set(ROUTES) - declared - {("GET", "/{path:path}"), ("GET", "/assets")}
    )  # the UI routes exist once built
    assert not missing, f"add these routes to api/permissions.py ROUTES: {missing}"
    assert not stale, f"ROUTES lists routes the app no longer has: {stale}"


def test_every_declared_permission_exists_in_the_catalogue():
    catalog = RoleCatalog.load()
    for rule in ROUTES.values():
        if rule.permission:
            catalog.require_permission(rule.permission)


def test_an_undeclared_route_is_refused_when_enforced():
    app, _, _ = _app()

    def forgotten():
        return {"ok": True}

    app.router.routes.insert(0, APIRoute("/api/forgotten", forgotten, methods=["GET"]))
    response = Person(app, "ap-admin").get("/api/forgotten")
    assert response.status_code == 403 and response.json()["detail"]["code"] == "action_not_permitted"


# ------------------------------------------------------------------ sign-in
def test_without_sign_in_only_public_routes_answer():
    app, _, _ = _app()
    client = TestClient(app)
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/me").json()["signed_in"] is False
    assert client.get("/auth/providers").status_code == 200
    response = client.get("/api/prompts")
    assert response.status_code == 401 and response.json()["detail"]["code"] == "not_signed_in"


# --------------------------------------------------------------------- roles
def test_viewer_reads_but_cannot_create():
    app, _, _ = _app()
    viewer = Person(app, "ap-viewer")
    assert viewer.get("/api/prompts").status_code == 200
    refused = viewer.post(
        "/api/prompts", {"use_case": "intake_triage", "template": "Hi {{case}}", "change_note": "first"}
    )
    assert refused.status_code == 403 and refused.json()["detail"]["code"] == "action_not_permitted"


def test_developer_edits_own_prompts_and_admin_edits_any_in_the_org():
    app, runtime, registry = _app()
    developer = Person(app, "ap-developer")
    created = developer.post(
        "/api/prompts", {"use_case": "intake_triage", "template": "Hi {{case}}", "change_note": "first"}
    )
    assert created.status_code == 200
    me = developer.get("/api/me").json()["principal"]["principal_id"]
    assert runtime.store.resource_map("prompt")["lh.claims.intake_triage"] == ("agenticplatform", me)
    version = {"template": "Hello {{case}}", "change_note": "second"}
    assert developer.post("/api/prompts/lh.claims.intake_triage/versions", version).status_code == 200
    assert registry.registered[-1][1] == "ap.developer@corp.example"  # the principal is the author
    legacy = developer.post(f"/api/prompts/{LEGACY}/versions", version)  # nobody owns it: not theirs
    assert legacy.status_code == 403
    assert Person(app, "ap-admin").post(f"/api/prompts/{LEGACY}/versions", version).status_code == 200


def test_reviewer_cannot_author_and_viewer_cannot_approve():
    """Reviewers review without building; developers approve too since AC13; viewers change nothing."""
    app, _, _ = _app()
    reviewer, viewer = Person(app, "ap-reviewer"), Person(app, "ap-viewer")
    version = {"template": "Hello {{case}}", "change_note": "x"}
    assert reviewer.post(f"/api/prompts/{LEGACY}/versions", version).status_code == 403
    assert viewer.post(f"/api/prompts/{LEGACY}/versions", version).status_code == 403
    decision = {"run_id": "r1", "decision": "approved", "reviewer": "x", "rationale": "ok"}
    assert viewer.post(f"/api/prompts/{LEGACY}/versions/1/decision", decision).status_code == 403


def test_superadmin_builds_and_approves_too():
    """ADR-045: the superadmin holds every permission, so building is allowed as well as managing."""
    app, _, _ = _app()
    admin = Person(app, "platform-admin")
    assert admin.get("/api/prompts").status_code == 200
    assert (
        admin.post(
            "/api/prompts", {"use_case": "intake_triage", "template": "x {{case}}", "change_note": "n"}
        ).status_code
        == 200
    )
    me = admin.get("/api/me").json()
    assert {"prompt.version.approve", "prompt.version.publish", "eval.run"} <= set(me["permissions"]["all"])


# ---------------------------------------------------------------- isolation
def test_orgs_see_only_their_own_prompts_and_cannot_open_others():
    app, runtime, _ = _app()
    runtime.store.assign_resource("usecase", "dental_triage", "group-benefits")
    gb = Person(app, "gb-admin", org="group-benefits")
    assert (
        gb.post("/api/prompts", {"use_case": "dental_triage", "template": "x {{case}}", "change_note": "n"}).status_code
        == 200
    )
    ap = Person(app, "ap-reviewer")  # sees every prompt of the organization
    assert _prompts(ap) == ["claim_settlement_review"]  # not the dental prompt
    assert _prompts(gb) == ["dental_triage"]  # not Platform Team's
    other = ap.get("/api/prompts/lh.claims.dental_triage/versions/1")
    assert other.status_code == 403
    queue = ap.get("/api/review/queue").json()
    assert [p["name"] for p in queue["pending"]] == [LEGACY]
    listed = ap.get("/api/playground/prompts")  # reading what is published: yes
    assert listed.status_code == 200 and "lh.claims.dental_triage" not in [p["name"] for p in listed.json()["prompts"]]
    assert (
        ap.post(
            "/api/playground/run", {"model": "x", "prompt_name": "lh.claims.claim_settlement_review", "input": "x"}
        ).status_code
        != 403
    )  # a reviewer may try it
    assert (
        Person(app, "ap-viewer")
        .post("/api/playground/run", {"model": "x", "prompt_name": LEGACY, "input": "x"})
        .status_code
        == 403
    )  # a viewer runs nothing
    assert [p["name"] for p in gb.get("/api/playground/prompts").json()["prompts"]] == ["lh.claims.dental_triage"]


def test_member_of_two_orgs_sees_the_active_one():
    app, runtime, _ = _app()
    runtime.store.assign_resource("usecase", "dental_triage", "group-benefits")
    Person(app, "gb-admin", org="group-benefits").post(
        "/api/prompts", {"use_case": "dental_triage", "template": "x {{case}}", "change_note": "n"}
    )
    both = Person(app, "gb-developer")
    me = both.get("/api/me").json()["principal"]["principal_id"]
    in_second_org(runtime.store, me)  # gb developer + ap viewer (before UM2)
    both.post("/api/me/org", {"org_id": "agenticplatform"})
    assert _prompts(both) == []  # nothing is shared with them yet
    runtime.store.add_share("prompt", LEGACY, "agenticplatform", "person", me, "view", False, "x")
    runtime.store.add_share(
        "prompt", "lh.claims.dental_triage", "group-benefits", "org", "group-benefits", "view", False, "x"
    )
    both.post("/api/me/org", {"org_id": "agenticplatform"})
    assert _prompts(both) == ["claim_settlement_review"]
    both.post("/api/me/org", {"org_id": "group-benefits"})
    assert _prompts(both) == ["dental_triage"]


def test_use_cases_follow_their_org():
    app, runtime, _ = _app()
    runtime.store.assign_resource("usecase", "dental_triage", "group-benefits")
    ap = Person(app, "ap-viewer")
    assert [u["name"] for u in ap.get("/api/usecases").json()["use_cases"]] == [
        "intake_triage",
        "claim_settlement_review",
    ]


# --------------------------------------------------------------------- audit
def test_audit_mode_records_but_never_blocks_or_filters():
    app, runtime, _ = _app("audit")
    viewer = Person(app, "ap-viewer")
    created = viewer.post("/api/prompts", {"use_case": "intake_triage", "template": "x {{case}}", "change_note": "n"})
    assert created.status_code == 200
    assert any(e["action"] == "prompt.create" and e["outcome"] == "would_deny" for e in runtime.store.events)
    Person(app, "gb-admin", org="group-benefits").post(
        "/api/prompts", {"use_case": "dental_triage", "template": "x {{case}}", "change_note": "n"}
    )
    assert len(_prompts(viewer)) == 3  # nothing hidden in audit
    assert TestClient(app).get("/api/prompts").status_code == 200  # unsigned still works


def test_access_off_changes_nothing():
    app, runtime, _ = _app("off")
    assert TestClient(app).get("/api/prompts").status_code == 200
    assert runtime.store.events == []


def test_the_built_ui_loads_before_sign_in_when_enforced(tmp_path):
    """The sign-in page itself is the UI: its shell and bundles are public; its API calls are not."""
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<div id=root></div>")
    (tmp_path / "assets" / "index.js").write_text("console.log(1)")
    app, _, _ = _app("enforce", web_dist=tmp_path)
    client = TestClient(app)
    assert client.get("/signin").status_code == 200
    assert client.get("/assets/index.js").status_code == 200
    assert client.get("/api/prompts").status_code == 401


def test_edit_and_retire_follow_role_and_ownership_on_the_api_and_the_buttons():
    """Org admins edit and retire versions of any prompt in their org, developers only of their own; reviewers,
    viewers and platform roles neither. The versions list says which buttons to show, from the same rules."""
    from types import SimpleNamespace

    app, runtime, registry = _app()
    app.state.services._evaluations = SimpleNamespace(runs_for_version=lambda name, version: [])  # no platform tables
    developer = Person(app, "ap-developer")
    assert (
        developer.post(
            "/api/prompts", {"use_case": "intake_triage", "template": "Hi {{case}}", "change_note": "first"}
        ).status_code
        == 200
    )
    own = "lh.claims.intake_triage"
    flags = lambda person, name: {
        k: person.get(f"/api/prompts/{name}/versions").json()[k]
        for k in ("can_edit", "can_retire", "can_retire_prompt")
    }
    assert flags(developer, own) == {"can_edit": True, "can_retire": True, "can_retire_prompt": True}
    assert developer.get(f"/api/prompts/{LEGACY}/versions").status_code == 403  # not theirs, not shared
    rows = lambda person: {
        p["name"]: (p["can_edit"], p["can_retire"], p["can_retire_prompt"])
        for p in person.get("/api/prompts").json()["prompts"]
    }
    assert rows(developer) == {own: (True,) * 3}  # the list's row buttons
    assert rows(Person(app, "ap-admin")) == {LEGACY: (True,) * 3, own: (True,) * 3}
    assert set(rows(Person(app, "ap-reviewer")).values()) == {(False,) * 3}
    created = {p["name"]: p["created_by"] for p in Person(app, "ap-admin").get("/api/prompts").json()["prompts"]}
    assert created == {LEGACY: None, own: "Platform Team Developer"}  # its creator in the app
    admin = Person(app, "ap-admin")
    assert flags(admin, LEGACY) == {"can_edit": True, "can_retire": True, "can_retire_prompt": True}
    assert flags(Person(app, "platform-admin"), LEGACY) == {
        "can_edit": True,
        "can_retire": True,
        "can_retire_prompt": True,
    }  # ADR-045
    for persona in ("ap-reviewer", "auditor"):
        person = Person(app, persona)
        assert flags(person, LEGACY) == {"can_edit": False, "can_retire": False, "can_retire_prompt": False}, persona
        assert person.post(f"/api/prompts/{LEGACY}/versions/retire", {"versions": ["1"]}).status_code == 403, persona
        assert person.post(f"/api/prompts/{LEGACY}/retire", {}).status_code == 403, persona
    assert developer.post(f"/api/prompts/{LEGACY}/versions/retire", {"versions": ["1"]}).status_code == 403
    assert developer.post(f"/api/prompts/{LEGACY}/retire", {}).status_code == 403
    assert developer.post(f"/api/prompts/{own}/versions/retire", {"versions": ["1"]}).status_code == 200
    assert developer.post(f"/api/prompts/{own}/retire", {}).status_code == 200
    assert runtime.store.resource_status("prompt", own)["status"] == "retired"  # its main row says so
    assert (
        runtime.store.resource_status("prompt", own)["retired_by"] == "ap.developer@corp.example"
    )  # the e-mail, not an ID
    assert admin.post(f"/api/prompts/{LEGACY}/versions/retire", {"versions": ["1"]}).status_code == 200
    assert registry.deleted == [(own, ("1",)), (own, "all"), (LEGACY, ("1",))]


def test_a_prompt_created_again_under_a_deleted_name_belongs_to_its_new_creator():
    app, runtime, registry = _app()
    runtime.store.assign_resource("prompt", "lh.claims.intake_triage", "agenticplatform", "someone-before")
    developer = Person(app, "ap-developer")
    assert (
        developer.post(
            "/api/prompts", {"use_case": "intake_triage", "template": "Hi {{case}}", "change_note": "first"}
        ).status_code
        == 200
    )
    me = developer.get("/api/me").json()["principal"]["principal_id"]
    assert runtime.store.resource_map("prompt")["lh.claims.intake_triage"] == ("agenticplatform", me)


# ------------------------------------------------ the evaluation check names a dataset (X-77)
def _eval_app(mode="enforce"):
    """intake_triage's prompt and dataset are Platform Team's; one dataset of the use case is another organization's."""
    app, runtime, _ = _app(mode)
    services = app.state.services
    read = []
    cases = {
        "intake_triage_golden": "intake_triage",
        "intake_triage_theirs": "intake_triage",
        "dental_golden": "dental_triage",
    }
    services.catalog.dataset_use_case = lambda name: {"name": cases[name]} if name in cases else None
    services.catalog.default_dataset = lambda use_case: "intake_triage_golden"
    services.catalog.eval_check = lambda prompt, version, dataset: (
        read.append(dataset)
        or {
            "ok": False,
            "errors": ["read"],
            "warnings": [],
            "dataset": dataset,
        }
    )
    services.catalog.eval_options = lambda prompt: {"spec": {"available": True}}
    person = Person(app, "ap-developer")
    give(runtime, "lh.claims.intake_triage", person)
    runtime.store.assign_resource("dataset", "intake_triage_theirs", "group-benefits", "someone")
    return app, person, read


def _check(person, dataset=None):
    query = "prompt_name=lh.claims.intake_triage" + (f"&dataset={dataset}" if dataset else "")
    return person.get(f"/api/evals/check?{query}")


@pytest.mark.parametrize("dataset", ["intake_triage_theirs", "dental_golden", "no_such_dataset"])
def test_the_evaluation_check_reads_only_this_use_cases_and_organizations_datasets(dataset):
    _, person, read = _eval_app()
    response = _check(person, dataset)
    assert response.status_code == 400 and "golden datasets" in response.text
    started = person.post(
        "/api/evals/jobs", {"prompt_name": "lh.claims.intake_triage", "version": "1", "dataset": dataset}
    )
    assert started.status_code == 400 and "golden datasets" in started.text
    assert read == []


def test_an_unavailable_default_golden_set_says_what_to_do():
    app, person, read = _eval_app()
    app.state.services.catalog.default_dataset = lambda use_case: "intake_triage_theirs"
    for response in (
        _check(person),
        person.post("/api/evals/jobs", {"prompt_name": "lh.claims.intake_triage", "version": "1"}),
    ):
        assert response.status_code == 400 and "not available to your organization" in response.text
        assert "create one" in response.text
    assert read == []


def test_the_evaluation_check_reads_an_owned_dataset_and_the_default():
    _, person, read = _eval_app()
    assert _check(person, "intake_triage_golden").status_code == 200
    assert _check(person).status_code == 200
    assert read == ["intake_triage_golden", "intake_triage_golden"]


def test_without_enforced_access_another_organizations_dataset_is_checked_but_not_another_use_cases():
    app, _, read = _eval_app("off")
    client = Person(app, "ap-developer")
    assert _check(client, "intake_triage_theirs").status_code == 200
    assert _check(client, "dental_golden").status_code == 400
    assert read == ["intake_triage_theirs"]
