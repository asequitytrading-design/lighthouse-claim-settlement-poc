"""Access administration API (AC6, ADR-028): orgs, members, group mappings, audit."""
from tests.test_access_enforcement import Person, _app


def _csrf(person):
    return {"x-lighthouse-csrf": person.client.cookies.get("lh_csrf")}


def _delete(person, path):
    return person.client.delete(path, headers=_csrf(person))


def test_superadmin_creates_and_suspends_orgs_and_members_only_see_theirs():
    app, _, _ = _app()
    root = Person(app, "platform-admin")
    assert root.post("/api/access/orgs", {"org_id": "dental", "name": "Dental"}).status_code == 200
    listed = root.get("/api/access/orgs?limit=10").json()
    assert listed["total"] == 3 and {o["org_id"] for o in listed["orgs"]} == {"agenticplatform", "group-benefits", "dental"}
    assert root.post("/api/access/orgs/dental/status", {"status": "suspended"}).json()["status"] == "suspended"
    ap = Person(app, "ap-admin")
    assert [o["org_id"] for o in ap.get("/api/access/orgs").json()["orgs"]] == ["agenticplatform"]
    refused = ap.post("/api/access/orgs", {"org_id": "mine", "name": "Mine"})
    assert refused.status_code == 403 and refused.json()["detail"]["code"] == "action_not_permitted"


def test_org_admin_grants_and_revokes_within_rules():
    app, _, _ = _app()
    Person(app, "ap-viewer")                                         # signed in once: their roles grow, no new person
    admin = Person(app, "ap-admin")
    added = admin.post("/api/access/orgs/agenticplatform/people",
                       {"email": "AP.Viewer@corp.example", "display_name": "Viewer", "roles": ["reviewer"]})
    assert added.status_code == 200 and added.json()["outcome"] == "roles_added"
    granted = next(r for r in added.json()["person"]["roles"] if r["role"] == "reviewer")
    members = admin.get("/api/access/orgs/agenticplatform/members?limit=25").json()
    assert members["total"] >= 3 and any(m["role"] == "reviewer" and m["email"] == "ap.viewer@corp.example"
                                         for m in members["members"])
    assert _delete(admin, f"/api/access/bindings/{granted['binding_id']}").status_code == 200
    own = next(m for m in members["members"] if m["email"] == "ap.admin@corp.example")
    self_revoke = _delete(admin, f"/api/access/bindings/{own['binding_id']}")
    assert self_revoke.status_code == 409                            # nobody changes their own roles
    other_org = admin.post("/api/access/orgs/group-benefits/people",
                           {"email": "someone@corp.example", "display_name": "Someone", "roles": ["viewer"]})
    assert other_org.status_code == 404                              # another org: no hint that it exists


def test_developer_reads_members_but_cannot_grant():
    app, _, _ = _app()
    developer = Person(app, "ap-developer")
    assert developer.get("/api/access/orgs/agenticplatform/members").status_code == 200
    assert developer.get("/api/access/orgs/agenticplatform/people").json()["manage"] is None
    refused = developer.post("/api/access/orgs/agenticplatform/people",
                             {"email": "x@corp.example", "display_name": "X", "roles": ["org_admin"]})
    assert refused.status_code == 403


def test_group_mappings_are_managed_per_org():
    app, _, _ = _app()
    admin = Person(app, "gb-admin", org="group-benefits")
    added = admin.post("/api/access/orgs/group-benefits/mappings", {"group": "gb-auditors-team", "role": "viewer"})
    assert added.status_code == 200
    groups = [m["group"] for m in admin.get("/api/access/orgs/group-benefits/mappings").json()["mappings"]]
    assert "gb-auditors-team" in groups
    wrong_scope = admin.post("/api/access/orgs/group-benefits/mappings", {"group": "x", "role": "superadmin"})
    assert wrong_scope.status_code == 400
    assert _delete(admin, f"/api/access/orgs/group-benefits/mappings/{added.json()['mapping_id']}").status_code == 200


def test_audit_is_scoped_to_the_org_and_open_to_platform_auditors():
    app, _, _ = _app()
    Person(app, "ap-viewer")
    ap = Person(app, "ap-admin")
    ap.post("/api/access/orgs/agenticplatform/people", {"email": "ap.viewer@corp.example", "display_name": "V", "roles": ["reviewer"]})
    events = ap.get("/api/access/audit?limit=50").json()
    assert events["total"] >= 1 and all(e["org_id"] == "agenticplatform" for e in events["events"])
    assert Person(app, "ap-developer").get("/api/access/audit").status_code == 403
    auditor = Person(app, "auditor").get("/api/access/audit?limit=100").json()
    assert auditor["total"] >= events["total"]


def test_roles_list_carries_each_roles_permissions_for_the_role_tables():
    """X-13: Access & roles draws its role tables from this list, so they match what is enforced."""
    app, _, _ = _app()
    roles = {r["name"]: r for r in Person(app, "ap-viewer").get("/api/access/roles").json()["roles"]}
    assert set(roles) == {"superadmin", "auditor", "org_admin", "developer", "reviewer", "viewer"}
    assert "prompt.version.approve" in roles["developer"]["permissions"]
    assert "prompt.edit" in roles["developer"]["own_permissions"]
    assert all(p.endswith(".view") for p in roles["viewer"]["permissions"]) and not roles["viewer"]["own_permissions"]
