"""UM2: people are added before their first sign-in, edited and suspended; one home organization; platform roles
(docs/spec-user-org-management.md, UM-D1 to UM-D3, UM-D6 to UM-D10). Test people use made-up names at example
domains."""

import logging
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from lighthouse_poc.access.admin import holds_platform_role
from lighthouse_poc.access.errors import AccessError
from lighthouse_poc.access.model import Binding, Scope
from lighthouse_poc.access.people import PersonInvalid, email_key, validate_email, validate_person_name
from lighthouse_poc.access.providers import VerifiedIdentity
from lighthouse_poc.access.signin import EmailNotVerified
from tests.test_access_enforcement import Person, _app

AP, GB = "/api/access/orgs/agenticplatform/people", "/api/access/orgs/group-benefits/people"


def _pid(person):
    return person.get("/api/me").json()["principal"]["principal_id"]


def _add(person, path, email, roles=("viewer",), name="Jane Doe"):
    return person.post(path, {"email": email, "display_name": name, "roles": list(roles)})


def _identity(email, verified=True, subject="sub-1"):
    return VerifiedIdentity("urn:test:idp", subject, "oidc", email, "Jane Doe", (), email_verified=verified)


# ------------------------------------------------------------------- rules
@pytest.mark.parametrize(
    "a, b",
    [
        ("Jane.Doe@Example.com", "jane.doe@example.com"),
        (" jane@example.com ", "JANE@EXAMPLE.COM"),
        ("ｊａｎｅ@example.com", "jane@example.com"),
    ],
)
def test_email_key_folds_case_spaces_and_width(a, b):
    assert email_key(a) == email_key(b)


@pytest.mark.parametrize(
    "email",
    [
        "",
        "jane",
        "jane@",
        "@example.com",
        "jane@example",
        "ja ne@example.com",
        "jane\u202e@example.com",
        "jane@exa\u200bmple.com",
        "x" * 250 + "@example.com",
    ],
)
def test_invalid_addresses_are_refused(email):
    with pytest.raises(PersonInvalid):
        validate_email(email)


@pytest.mark.parametrize("name", ["", "  ", "x" * 101, "<script>", "Tab\there", "Bidi\u202eName"])
def test_invalid_names_are_refused(name):
    with pytest.raises(PersonInvalid):
        validate_person_name(name)


def test_people_errors_are_access_errors():
    assert issubclass(PersonInvalid, AccessError)


# ------------------------------------------------------- add before sign-in
def test_org_admin_adds_a_person_before_their_first_sign_in_and_the_identity_links_later():
    app, runtime, _ = _app()
    admin = Person(app, "gb-admin", org="group-benefits")
    added = _add(admin, GB, "Jane.Doe@Example.com", ("developer", "reviewer"))
    assert added.status_code == 200 and added.json()["outcome"] == "invited"
    person = added.json()["person"]
    assert person["status"] == "invited" and sorted(r["role"] for r in person["roles"]) == ["developer", "reviewer"]
    assert runtime.store.get_principal(person["principal_id"]).home_org_id == "group-benefits"
    listed = admin.get(f"{GB}?status=invited").json()
    assert [p["principal_id"] for p in listed["people"]] == [person["principal_id"]] and listed["counts"][
        "invited"
    ] == 1
    token, ctx = runtime.signin.sign_in(_identity("jane.doe@example.com"))  # verified, in another spelling
    assert ctx.principal.principal_id == person["principal_id"] and [o.org_id for o in ctx.orgs] == ["group-benefits"]
    assert runtime.store.get_principal(person["principal_id"]).status == "active"
    _, again = runtime.signin.sign_in(_identity("jane.doe@example.com"))  # found by issuer and subject now
    assert again.principal.principal_id == person["principal_id"]


def test_an_unverified_address_never_takes_over_an_invitation():
    app, runtime, _ = _app()
    _add(Person(app, "ap-admin"), AP, "jane@example.com", ("org_admin",))
    with pytest.raises(EmailNotVerified):
        runtime.signin.sign_in(_identity("jane@example.com", verified=False))
    invited = runtime.store.find_by_email_key("jane@example.com")
    assert [p.status for p in invited] == ["invited"]
    assert any(e["reason"] == "email_not_verified" and e["outcome"] == "deny" for e in runtime.store.events)


def test_an_unverified_sign_in_claims_no_address_so_adding_it_later_makes_a_new_person():
    app, runtime, _ = _app()
    with pytest.raises(AccessError):  # no role yet: refused, but a principal exists
        runtime.signin.sign_in(_identity("victim@example.com", verified=False, subject="attacker"))
    added = _add(Person(app, "ap-admin"), AP, "victim@example.com").json()
    assert added["outcome"] == "invited"
    assert runtime.store.find_by_identity("urn:test:idp", "attacker").principal_id != added["person"]["principal_id"]


def test_the_unverified_notice_is_catalogued():
    app, runtime, _ = _app()
    _add(Person(app, "ap-admin"), AP, "ap.reviewer@corp.example", ("viewer",))  # the persona has not signed in yet
    from lighthouse_poc.api.errors import CATALOG

    assert CATALOG.classify(EmailNotVerified()).code == "email_not_verified"


# --------------------------------------------------------- one organization
def test_an_address_of_another_org_is_refused_in_any_spelling_and_only_superadmins_learn_which():
    app, runtime, _ = _app()
    Person(app, "gb-developer")  # home: Benefits Team
    refused = _add(Person(app, "ap-admin"), AP, "  GB.Developer@CORP.example ")
    detail = refused.json()["detail"]
    assert (
        refused.status_code == 409
        and detail["code"] == "person_in_other_org"
        and "Benefits Team" not in detail["message"]
    )
    root = Person(app, "platform-admin")
    assert root.post("/api/access/orgs", {"org_id": "dental", "name": "Dental"}).status_code == 200
    named = _add(root, "/api/access/orgs/dental/people", "gb.developer@corp.example")
    assert named.status_code == 409 and "Benefits Team" in named.json()["detail"]["message"]
    assert any(e["reason"] == "person_in_other_org" for e in runtime.store.events)


def test_no_body_can_carry_an_organization():
    app, _, _ = _app()
    admin = Person(app, "ap-admin")
    body = {"email": "jane@example.com", "display_name": "Jane Doe", "roles": ["viewer"], "org_id": "group-benefits"}
    assert admin.post(AP, body).status_code == 422
    pid = _add(admin, AP, "jane@example.com").json()["person"]["principal_id"]
    moved = admin.post(f"{AP}/{pid}", {"display_name": "Jane", "roles": ["viewer"], "home_org_id": "group-benefits"})
    assert moved.status_code == 422


def test_another_orgs_person_or_org_is_not_found():
    app, _, _ = _app()
    ap_pid = _add(Person(app, "ap-admin"), AP, "jane@example.com").json()["person"]["principal_id"]
    gb = Person(app, "gb-admin", org="group-benefits")
    through_mine = gb.post(f"{GB}/{ap_pid}", {"display_name": "Mine", "roles": ["viewer"]})
    assert through_mine.status_code == 404 and through_mine.json()["detail"]["code"] == "person_not_found"
    through_theirs = gb.post(f"{AP}/{ap_pid}/status", {"status": "suspended"})
    assert through_theirs.status_code == 404 and through_theirs.json()["detail"]["code"] == "org_not_found"
    assert gb.get(AP).status_code == 404


# ------------------------------------------------------- who manages whom
@pytest.mark.parametrize(
    "persona, org, status",
    [
        ("ap-admin", None, 200),  # org admin of the org
        ("platform-admin", None, 200),  # superadmin: everywhere (ADR-045)
        ("ap-developer", None, 403),
        ("ap-viewer", None, 403),
        ("auditor", None, 403),
    ],
)
def test_who_may_add_people(persona, org, status):
    app, _, _ = _app()
    Person(app, "ap-admin")  # the org admin exists (signed in)
    response = _add(Person(app, persona, org=org), AP, "jane@example.com")
    assert response.status_code == status, response.text
    if status == 409:
        assert response.json()["detail"]["code"] == "org_has_admin"


def test_superadmin_manages_people_everywhere():
    app, runtime, _ = _app()
    root = Person(app, "platform-admin")
    root.post("/api/access/orgs", {"org_id": "dental", "name": "Dental"})
    first = _add(root, "/api/access/orgs/dental/people", "lead@example.com", ("org_admin",))
    assert (
        first.status_code == 200 and root.get("/api/access/orgs/dental/people").json()["has_org_admin"] is False
    )  # invited
    runtime.signin.sign_in(_identity("lead@example.com"))  # signs in: an active org admin now
    listing = root.get("/api/access/orgs/dental/people").json()
    assert listing["has_org_admin"] is True and listing["manage"] == "org_admin"  # ADR-045: also with an admin
    second = _add(root, "/api/access/orgs/dental/people", "dev@example.com")
    assert second.status_code == 200
    gb_dev = Person(app, "gb-developer")
    suspended = root.post(f"{GB}/{_pid(gb_dev)}/status", {"status": "suspended"})
    assert suspended.status_code == 200 and suspended.json()["status"] == "suspended"


def test_org_admin_never_gives_or_sees_platform_roles():
    app, _, _ = _app()
    admin = Person(app, "ap-admin")
    crafted = _add(admin, AP, "jane@example.com", ("superadmin",))
    assert crafted.status_code == 409 and crafted.json()["detail"]["code"] == "role_change_refused"
    assert _add(admin, AP, "jane@example.com", ("auditor",)).status_code == 409
    assert (
        admin.post(
            "/api/access/platform/people", {"email": "x@example.com", "display_name": "X", "role": "superadmin"}
        ).status_code
        == 403
    )
    assert admin.get("/api/access/platform/people").status_code == 403
    Person(app, "platform-admin")
    rows = admin.get(f"{AP}?limit=100").json()["people"]
    assert all(r["role"] not in ("superadmin", "auditor") for p in rows for r in p["roles"])


def test_an_org_admin_never_edits_suspends_or_removes_a_superadmin_of_their_org():
    """UM-D6: platform people are managed by superadmins; their home org's admin cannot lock them out."""
    app, _, _ = _app()
    root = Person(app, "platform-admin")
    pid = root.post(
        "/api/access/platform/people",
        {"email": "second.root@example.com", "display_name": "Second", "role": "superadmin"},
    ).json()["person"]["principal_id"]
    admin = Person(app, "ap-admin")
    assert admin.post(f"{AP}/{pid}/status", {"status": "suspended"}).status_code == 403
    assert admin.post(f"{AP}/{pid}", {"display_name": "Renamed", "roles": ["viewer"]}).status_code == 403
    assert admin.delete(f"{AP}/{pid}").status_code == 403
    impact = admin.get(f"{AP}/{pid}/impact?action=suspend").json()
    assert any("platform role" in b for b in impact.get("blockers", impact.get("reasons", [])))
    assert root.post(f"{AP}/{pid}/status", {"status": "suspended"}).status_code == 200  # a superadmin may


def test_people_rows_say_who_only_superadmins_manage_never_which_platform_role():
    """X-58: the row says yes/no so the page offers an org admin no action the API refuses (UM-D6), and still never
    shows the platform role itself."""
    app, runtime, _ = _app()
    root = Person(app, "platform-admin")
    for email, role in (("second.root@example.com", "superadmin"), ("checker@example.com", "auditor")):
        assert (
            root.post("/api/access/platform/people", {"email": email, "display_name": "P", "role": role}).status_code
            == 200
        )
    admin = Person(app, "ap-admin")
    assert _add(admin, AP, "jane@example.com").status_code == 200
    rows = {p["email"]: p for p in admin.get(f"{AP}?limit=100").json()["people"]}
    assert rows["second.root@example.com"]["managed_by_superadmins"] is True
    assert rows["checker@example.com"]["managed_by_superadmins"] is True
    assert rows["jane@example.com"]["managed_by_superadmins"] is False
    assert rows[next(e for e in rows if rows[e]["principal_id"] == _pid(admin))]["managed_by_superadmins"] is False
    assert all(r["role"] not in ("superadmin", "auditor") for p in rows.values() for r in p["roles"])
    # the same fact the API acts on: what the row says is refused, and what it does not say is allowed
    platform_pid = rows["second.root@example.com"]["principal_id"]
    assert admin.post(f"{AP}/{platform_pid}/status", {"status": "suspended"}).status_code == 403
    assert any(  # KPI "Platform-person changes refused" counts these
        e["reason"] == "platform_person" and e["target_id"] == platform_pid for e in runtime.store.events
    )
    assert (
        admin.post(f"{AP}/{rows['jane@example.com']['principal_id']}/status", {"status": "suspended"}).status_code
        == 200
    )


def test_a_platform_role_counts_only_while_in_force():
    now = datetime(2026, 12, 21, tzinfo=UTC)
    held = Binding("p1", "superadmin", Scope.platform())
    assert holds_platform_role([held], now)
    assert not holds_platform_role([Binding("p1", "org_admin", Scope.org("agenticplatform"))], now)
    assert not holds_platform_role([Binding("p1", "superadmin", Scope.platform(), revoked_at=now)], now)
    assert not holds_platform_role(
        [Binding("p1", "auditor", Scope.platform(), expires_at=now - timedelta(seconds=1))], now
    )
    assert not holds_platform_role([], now)


def test_people_page_offers_no_action_the_api_refuses_on_a_platform_person():
    """X-58 (UI): on a row only superadmins manage, edit, suspend, reactivate and remove are shown disabled with the
    reason to anyone without access.grant.any."""
    page = (Path(__file__).parents[1] / "apps/lighthouse_demo/web/src/components/accessPages/People.tsx").read_text(
        encoding="utf-8"
    )
    assert re.search(
        r'const superadminsOnly\s*=\s*p\.managed_by_superadmins && !can\("access\.grant\.any"\)\s*\?\s*SUPERADMINS_ONLY',
        page,
    )
    shared = (Path(__file__).parents[1] / "apps/lighthouse_demo/web/src/components/accessPages/shared.tsx").read_text(
        encoding="utf-8"
    )
    assert 'SUPERADMINS_ONLY = "Only a superadmin manages this person."' in shared
    for label in ("Edit ${name}", "Reactivate ${name}", "Suspend ${name}", "Remove ${name}"):
        button = page[page.index(f"label={{`{label}`}}") :]
        button = button[: button.index("/>")]
        assert "superadminsOnly" in button, f"{label}: blocked must include superadminsOnly"


def test_nobody_edits_or_suspends_themselves():
    app, _, _ = _app()
    admin = Person(app, "ap-admin")
    me = _pid(admin)
    edit = admin.post(f"{AP}/{me}", {"display_name": "Me", "roles": ["org_admin", "developer"]})
    assert edit.status_code == 409 and edit.json()["detail"]["code"] == "role_change_refused"
    assert admin.post(f"{AP}/{me}/status", {"status": "suspended"}).status_code == 409


# ------------------------------------------------------------------- edit
def test_edit_replaces_manual_roles_keeps_group_roles_and_changes_the_email_only_while_invited():
    app, runtime, _ = _app()
    admin = Person(app, "ap-admin")
    developer = Person(app, "ap-developer")  # developer through a group
    pid = _pid(developer)
    edited = admin.post(f"{AP}/{pid}", {"display_name": "Jane Developer", "roles": ["reviewer"]}).json()
    roles = {(r["role"], r["source"]) for r in edited["person"]["roles"]}
    assert (
        roles == {("developer", "idp_group"), ("reviewer", "manual")}
        and edited["person"]["display_name"] == "Jane Developer"
    )
    locked = admin.post(f"{AP}/{pid}", {"display_name": "Jane", "roles": ["reviewer"], "email": "new@example.com"})
    assert locked.status_code == 409 and locked.json()["detail"]["code"] == "person_not_invited"
    invited = _add(admin, AP, "jane.typo@example.com").json()["person"]["principal_id"]
    fixed = admin.post(
        f"{AP}/{invited}", {"display_name": "Jane", "roles": ["viewer", "developer"], "email": "jane@example.com"}
    )
    assert fixed.status_code == 200 and fixed.json()["person"]["email"] == "jane@example.com"
    assert runtime.store.find_by_email_key("jane@example.com")[0].principal_id == invited
    cut = admin.post(f"{AP}/{invited}", {"display_name": "Jane", "roles": ["viewer"]}).json()
    assert [r["role"] for r in cut["person"]["roles"]] == ["viewer"]
    assert admin.post(f"{AP}/{invited}", {"display_name": "Jane", "roles": []}).status_code == 422


def test_the_last_org_admin_keeps_the_role_and_cannot_be_suspended():
    app, _, _ = _app()
    gb_admin = Person(app, "gb-admin", org="group-benefits")
    root = Person(app, "platform-admin")
    refused = root.post(f"{GB}/{_pid(gb_admin)}/status", {"status": "suspended"})
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "role_change_refused"
    impact = root.get(f"{GB}/{_pid(gb_admin)}/impact?action=suspend").json()
    assert impact["blockers"] and "last administrator" in impact["blockers"][0]


def test_the_last_superadmin_cannot_be_suspended():
    app, runtime, _ = _app()
    root = Person(app, "platform-admin")
    runtime.store.set_home_org(_pid(root), "agenticplatform")
    refused = Person(app, "ap-admin").post(f"{AP}/{_pid(root)}/status", {"status": "suspended"})
    assert refused.status_code == 403  # an org admin never acts on a superadmin
    blocker = runtime.admin._status_blocker(None, runtime.store.get_principal(_pid(root)))
    assert blocker is not None and blocker.rule == "last_admin"  # and nobody suspends the last superadmin


def test_two_org_admins_and_two_superadmins_and_an_auditor():
    app, runtime, _ = _app()
    admin = Person(app, "ap-admin")
    second = _add(admin, AP, "second.admin@example.com", ("org_admin",))
    assert second.status_code == 200
    root = Person(app, "platform-admin")
    for email, role in (("second.root@example.com", "superadmin"), ("checker@example.com", "auditor")):
        added = root.post("/api/access/platform/people", {"email": email, "display_name": "Made Up", "role": role})
        assert added.status_code == 200 and added.json()["person"]["roles"][0]["role"] == role
        assert runtime.store.find_by_email_key(email)[0].home_org_id == "agenticplatform"
    listed = root.get("/api/access/platform/people?limit=25").json()
    assert listed["total"] == 3 and {r["role"] for p in listed["people"] for r in p["roles"]} == {
        "superadmin",
        "auditor",
    }
    _, ctx = runtime.signin.sign_in(_identity("second.root@example.com", subject="root-2"))
    assert ctx.platform_roles == ("superadmin",)
    assert (
        root.post(
            "/api/access/platform/people", {"email": "x@example.com", "display_name": "X", "role": "org_admin"}
        ).status_code
        == 409
    )


# --------------------------------------------------------- suspend, remove
def test_suspending_ends_sessions_at_once_and_reactivating_restores_everything():
    app, _, _ = _app()
    viewer = Person(app, "ap-viewer")
    admin = Person(app, "ap-admin")
    pid = _pid(viewer)
    impact = admin.get(f"{AP}/{pid}/impact?action=suspend").json()
    assert not impact["blockers"] and any("open session" in e for e in impact["effects"])
    assert admin.post(f"{AP}/{pid}/status", {"status": "suspended"}).json()["status"] == "suspended"
    assert viewer.get("/api/me").json()["signed_in"] is False
    assert admin.get(f"{AP}?status=suspended").json()["counts"]["suspended"] == 1
    assert admin.post(f"{AP}/{pid}/status", {"status": "active"}).json()["status"] == "active"
    assert Person(app, "ap-viewer").get("/api/me").json()["signed_in"] is True


def test_only_an_invited_person_is_removed():
    app, runtime, _ = _app()
    admin = Person(app, "ap-admin")
    pid = _add(admin, AP, "jane@example.com").json()["person"]["principal_id"]
    assert admin.get(f"{AP}/{pid}/impact?action=remove").json()["blockers"] == []
    assert admin.delete(f"{AP}/{pid}").status_code == 200
    assert runtime.store.get_principal(pid) is None and runtime.store.find_by_email_key("jane@example.com") == []
    signed_in = _pid(Person(app, "ap-viewer"))
    refused = admin.delete(f"{AP}/{signed_in}")
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "person_not_invited"
    assert admin.get(f"{AP}/{signed_in}/impact?action=remove").json()["blockers"]


# ----------------------------------------------------------------- listing
def test_people_list_searches_and_filters_before_paging():
    app, _, _ = _app()
    admin = Person(app, "ap-admin")
    for i in range(12):
        _add(admin, AP, f"person{i:02d}@example.com", name=f"Made Up {i:02d}")
    page = admin.get(f"{AP}?limit=10&offset=10&q=made up").json()
    assert page["total"] == 12 and len(page["people"]) == 2 and page["counts"]["invited"] == 12
    assert admin.get(f"{AP}?q=person03").json()["total"] == 1
    assert admin.get(f"{AP}?status=suspended").json()["total"] == 0


def test_logs_and_audit_never_hold_an_email(caplog):
    app, runtime, _ = _app()
    with caplog.at_level(logging.INFO):
        _add(Person(app, "ap-admin"), AP, "jane.secret@example.com")
    assert "jane.secret" not in caplog.text and "jane.secret" not in str(runtime.store.events)


# ------------------------------------------------------------ installation
def test_the_default_superadmin_is_installed_once_and_links_at_first_sign_in():
    app, runtime, _ = _app()
    entries = ["email:Root.Person@Example.com", "urn:idp|subject-9"]
    assert runtime.admin.install_superadmins(entries) == ["created", "at first sign-in"]
    assert runtime.admin.install_superadmins(entries) == ["already there", "at first sign-in"]
    person = runtime.store.find_by_email_key("root.person@example.com")[0]
    assert person.status == "invited" and person.home_org_id == "agenticplatform"
    _, ctx = runtime.signin.sign_in(_identity("root.person@example.com", subject="root"))
    assert ctx.principal.principal_id == person.principal_id and ctx.platform_roles == ("superadmin",)


def test_the_cli_installs_the_default_superadmin_and_prints_no_address(monkeypatch):
    import io
    from types import SimpleNamespace

    from lighthouse_poc import cli
    from lighthouse_poc.access import cli as access_cli
    from lighthouse_poc.exceptions import ConfigurationError

    _, runtime, _ = _app()
    monkeypatch.setattr(access_cli, "cli_runtime", lambda profile, logger: runtime)
    out = io.StringIO()
    profile = SimpleNamespace(
        name="local-postgres", access=SimpleNamespace(bootstrap_superadmins=("email:root@example.com",))
    )
    ctx = SimpleNamespace(profile=profile, logger=logging.getLogger("t"), out=out)
    assert cli.cmd_access_bootstrap(ctx, None) == 0 and cli.cmd_access_bootstrap(ctx, None) == 0
    assert out.getvalue() == "default superadmin 1: created\ndefault superadmin 1: already there\n"
    with pytest.raises(ConfigurationError):
        cli.cmd_access_bootstrap(
            SimpleNamespace(
                profile=SimpleNamespace(name="x", access=SimpleNamespace(bootstrap_superadmins=())),
                logger=ctx.logger,
                out=out,
            ),
            None,
        )


def test_a_superadmin_gives_themselves_developer_and_reviewer_and_drops_them_again():
    """ADR-045: the superadmin edits their own org roles on People (add, later remove); never suspends themselves."""
    app, _, _ = _app()
    root = Person(app, "platform-admin")
    me = _pid(root)
    email = root.get("/api/me").json()["principal"]["email"]
    added = root.post(AP, {"email": email, "display_name": "Platform Admin", "roles": ["developer", "reviewer"]})
    assert added.status_code == 200, added.text
    assert {r["role"] for r in added.json()["person"]["roles"]} >= {"developer", "reviewer"}
    other = root.post("/api/access/orgs", {"org_id": "dental", "name": "Dental"})
    assert other.status_code == 200
    assert (
        root.post(
            "/api/access/orgs/dental/people", {"email": email, "display_name": "Platform Admin", "roles": ["reviewer"]}
        ).status_code
        == 200
    )
    dropped = root.post(f"{AP}/{me}", {"display_name": "Platform Admin", "roles": ["viewer"]})
    assert dropped.status_code == 200, dropped.text
    assert not {r["role"] for r in dropped.json()["person"]["roles"]} & {"developer", "reviewer"}
    assert root.post(f"{AP}/{me}/status", {"status": "suspended"}).status_code == 409
