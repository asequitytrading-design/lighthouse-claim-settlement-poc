"""UM4: a superadmin moves a person to another organization (docs/spec-user-org-management.md, UM-D12). Test people
use made-up names at example domains."""
import logging
import threading

import pytest

from lighthouse_poc.access.model import Scope
from lighthouse_poc.access.moves import PersonChanged, PersonMover, PersonMoveRefused
from tests.test_access_enforcement import Person, _app
from tests.test_people_import import _file, _upload

GB, AP = "group-benefits", "agenticplatform"
REASON = "Joins the platform team in January"


def _pid(person):
    return person.get("/api/me").json()["principal"]["principal_id"]


def _move_path(pid):
    return f"/api/access/people/{pid}/move"


def _body(to=AP, roles=("developer",), owner=None, reason=REASON, frm=GB):
    return {"from_org_id": frm, "to_org_id": to, "roles": list(roles), "reason": reason,
            **({"new_owner_id": owner} if owner else {})}


@pytest.fixture
def world():
    """Benefits Team: an org admin and a developer who owns two prompts and has one shared with them."""
    app, runtime, _ = _app()
    root, gb_admin, dev = Person(app, "platform-admin"), Person(app, "gb-admin"), Person(app, "gb-developer")
    store = runtime.store
    ids = {"root": _pid(root), "gb_admin": _pid(gb_admin), "dev": _pid(dev)}
    store.assign_resource("prompt", "main.lh.claim_intake", GB, ids["dev"])
    store.assign_resource("prompt", "main.lh.dental_notes", GB, ids["dev"])
    store.assign_resource("prompt", "main.lh.member_letters", GB, ids["gb_admin"])
    store.assign_resource("dataset", "main.lh.dental_cases", GB, ids["dev"])
    store.assign_resource("usecase", "dental-intake", GB, ids["dev"])
    share = store.add_share("prompt", "main.lh.member_letters", GB, "person", ids["dev"], "edit", False, ids["gb_admin"])
    return app, runtime, root, dev, ids, share


def _owner(store, name):
    return store.resource_map("prompt")[name][1]


def _roles(store, pid, org):
    now = store.clock()
    return sorted(b.role for b in store.bindings_for(pid) if b.scope == Scope.org(org) and b.effective(now))


# ------------------------------------------------------------------ the move
def test_a_superadmin_moves_a_developer_with_two_prompts_and_a_share(world, caplog):
    app, runtime, root, dev, ids, share = world
    store = runtime.store
    impact = root.get(f"{_move_path(ids['dev'])}/impact?to_org_id={AP}").json()
    assert impact["blockers"] == [] and impact["owns"] == 4 and impact["from_org"]["org_id"] == GB
    assert ids["gb_admin"] in {o["principal_id"] for o in impact["owners"]} and ids["dev"] not in {
        o["principal_id"] for o in impact["owners"]}
    text = " ".join(impact["effects"])
    assert "claim_intake" in text and "no longer shared" in text and "open session" in text and "identity-provider" in text
    assert "2 prompts" in text and "1 dataset" in text and "1 use case" in text and "Agents and scorers" in text

    with caplog.at_level(logging.INFO):
        moved = root.post(_move_path(ids["dev"]), _body(roles=("developer", "reviewer"), owner=ids["gb_admin"]))
    assert moved.status_code == 200, moved.text
    person = store.get_principal(ids["dev"])
    assert person.home_org_id == AP
    assert _roles(store, ids["dev"], GB) == [] and _roles(store, ids["dev"], AP) == ["developer", "reviewer"]
    assert _owner(store, "main.lh.claim_intake") == ids["gb_admin"] == _owner(store, "main.lh.dental_notes")
    assert store.resource_map("prompt")["main.lh.claim_intake"][0] == GB           # the prompts stay in the old org
    assert store.resource_map("dataset")["main.lh.dental_cases"] == (GB, ids["gb_admin"])
    assert store.resource_map("usecase")["dental-intake"] == (GB, ids["gb_admin"])
    assert all(s.share_id != share.share_id for s in store.shares_of("prompt", "main.lh.member_letters"))
    assert dev.get("/api/me").json()["signed_in"] is False                          # sessions ended
    again = Person(app, "gb-developer")                                              # the next sign-in: new org
    me = again.get("/api/me").json()
    assert me["signed_in"] is True and me["active_org"]["org_id"] == AP
    assert _roles(store, ids["dev"], GB) == []                                       # groups of the old org: not again
    events = [e for e in _audit(store) if e["action"] == "person.move"]
    assert len(events) == 1 and events[0]["outcome"] == "allow" and events[0]["org_id"] is None   # platform scope
    assert f"from_org={GB};to_org={AP}" in events[0]["reason"] and f"reason_length={len(REASON)}" in events[0]["reason"]
    assert REASON not in str(_audit(store)) and REASON not in caplog.text            # the reason's length, never its text
    assert "@" not in caplog.text


def _audit(store):
    rows = store.audit(limit=1000)
    rows = rows[0] if isinstance(rows, tuple) else rows
    return [r if isinstance(r, dict) else r.__dict__ for r in rows]


def test_the_persons_past_work_still_names_them(world):
    _, runtime, root, _, ids, _ = world
    store = runtime.store
    store.record_event("prompt.approve", ids["dev"], GB, "prompt_version", "claim_intake/3", "allow")
    assert root.post(_move_path(ids["dev"]), _body(owner=ids["gb_admin"])).status_code == 200
    approvals = [e for e in _audit(store) if e["action"] == "prompt.approve"]
    assert approvals[0]["actor_principal_id"] == ids["dev"] and approvals[0]["org_id"] == GB


def test_a_person_without_prompts_needs_no_new_owner():
    app, runtime, _ = _app()
    root, viewer = Person(app, "platform-admin"), Person(app, "ap-viewer")
    assert root.post(_move_path(_pid(viewer)), _body(to=GB, roles=("viewer",), frm=AP)).status_code == 200
    assert runtime.store.get_principal(_pid(root)) is not None


# ---------------------------------------------------------------- refusals
def _refused(response, rule_words):
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "person_move_refused" and rule_words in detail["message"].lower(), detail
    return detail


def test_every_refusal_of_um_d12(world):
    app, runtime, root, _, ids, _ = world
    store = runtime.store
    path = _move_path(ids["dev"])
    _refused(root.post(path, _body(to=GB, owner=ids["gb_admin"])), "already belongs")
    dental = store.create_org("dental", "Dental", ids["root"]).org_id
    store.set_org_status(dental, "suspended")
    _refused(root.post(path, _body(to=dental, owner=ids["gb_admin"])), "suspended")
    _refused(root.post(path, _body(reason="tidy", owner=ids["gb_admin"])), "reason")
    _refused(root.post(path, _body()), "choose who owns them")
    _refused(root.post(path, _body(owner=_pid(Person(app, "ap-admin")))), "member of benefits team")
    _refused(root.post(path, _body(owner=ids["dev"])), "member of benefits team")
    _refused(root.post(_move_path(ids["gb_admin"]), _body()), "last org admin")
    _refused(root.post(_move_path(ids["root"]), _body(frm=AP, to=GB)), "nobody moves themselves")
    invited = root.post(f"/api/access/orgs/{GB}/people", {"email": "jane.doe@example.com", "display_name": "Jane Doe",
                                                         "roles": ["viewer"]}).json()["person"]["principal_id"]
    _refused(root.post(_move_path(invited), _body()), "not signed in yet")
    assert root.post(f"/api/access/orgs/{GB}/people/{ids['dev']}/status", {"status": "suspended"}).status_code == 200
    _refused(root.post(path, _body(owner=ids["gb_admin"])), "suspended")
    # nothing moved, every refusal audited
    assert store.get_principal(ids["dev"]).home_org_id == GB and _roles(store, ids["dev"], GB) == ["developer"]
    assert sum(1 for e in _audit(store) if e["action"] == "person.move" and e["outcome"] == "deny") == 10


def test_the_impact_shows_the_same_blockers(world):
    _, _, root, _, ids, _ = world
    impact = root.get(f"{_move_path(ids['gb_admin'])}/impact?to_org_id={AP}").json()
    assert any("last org admin" in b for b in impact["blockers"]) and impact["next"]
    same = root.get(f"{_move_path(ids['dev'])}/impact?to_org_id={GB}").json()
    assert any("already belongs" in b for b in same["blockers"])
    without_target = root.get(f"{_move_path(ids['dev'])}/impact").json()
    assert without_target["blockers"] == [] and without_target["owns"] == 4


@pytest.mark.parametrize("persona", ["ap-admin", "gb-admin", "auditor", "gb-developer", "ap-viewer"])
def test_only_superadmins_move_people(world, persona):
    app, runtime, _, _, ids, _ = world
    other = Person(app, persona)
    assert other.post(_move_path(ids["dev"]), _body(owner=ids["gb_admin"])).status_code == 403
    assert other.get(f"{_move_path(ids['dev'])}/impact?to_org_id={AP}").status_code == 403
    assert runtime.store.get_principal(ids["dev"]).home_org_id == GB


def test_no_body_carries_more_than_the_move(world):
    _, _, root, _, ids, _ = world
    crafted = {**_body(owner=ids["gb_admin"]), "platform_roles": ["superadmin"]}
    assert root.post(_move_path(ids["dev"]), crafted).status_code == 422
    assert root.post(_move_path(ids["dev"]), _body(roles=("superadmin",), owner=ids["gb_admin"])).status_code == 409


def test_an_unknown_person_is_not_found(world):
    _, _, root, _, _, _ = world
    assert root.post(_move_path("nobody-here"), _body()).status_code == 404


# ------------------------------------------------------------- one at a time
def test_a_second_move_of_the_same_person_sees_the_conflict(world):
    _, _, root, _, ids, _ = world
    assert root.post(_move_path(ids["dev"]), _body(owner=ids["gb_admin"])).status_code == 200
    again = root.post(_move_path(ids["dev"]), _body(owner=ids["gb_admin"]))
    assert again.status_code == 409 and again.json()["detail"]["code"] == "person_changed"


def test_the_same_person_cannot_be_moved_twice_at_once(world):
    _, runtime, _, _, ids, _ = world
    store, admin = runtime.store, runtime.admin
    root = store.get_principal(ids["root"])
    dental = store.create_org("dental", "Dental", ids["root"]).org_id
    slow_grant, entered = admin.grant, threading.Event()

    def grant(*args, **kwargs):                       # holds the first move inside its steps
        entered.set()
        threading.Event().wait(0.2)
        return slow_grant(*args, **kwargs)

    admin.grant = grant
    results = []

    def move(to):
        try:
            admin.move_person(root, ids["dev"], to, ["developer"], ids["gb_admin"], REASON, GB)
            results.append("moved")
        except PersonChanged:
            results.append("conflict")

    threads = [threading.Thread(target=move, args=(AP,)), threading.Thread(target=move, args=(dental,))]
    threads[0].start()
    entered.wait(2)
    threads[1].start()
    for t in threads:
        t.join(5)
    assert sorted(results) == ["conflict", "moved"]
    assert sum(bool(_roles(store, ids["dev"], o)) for o in (AP, dental, GB)) == 1


def test_a_move_planned_before_another_finished_changes_nothing(world):
    """Two server processes (the per-process lock does not span them): the second applies a plan read before the
    first move finished. Its claim on the home organization fails, so it changes nothing and says so."""
    _, runtime, _, _, ids, _ = world
    store, admin = runtime.store, runtime.admin
    root = store.get_principal(ids["root"])
    dental = store.create_org("dental", "Dental", ids["root"]).org_id
    mover = PersonMover(admin)
    stale = [mover.plan(root, ids["dev"], target, ["developer"], ids["gb_admin"], REASON) for target in (dental, AP)]
    admin.move_person(root, ids["dev"], AP, ["developer"], ids["gb_admin"], REASON, GB)
    for plan in stale:                                             # another organization, and the same one
        with pytest.raises(PersonChanged):
            mover._apply(root, plan, ids["gb_admin"], REASON)
        assert store.get_principal(ids["dev"]).home_org_id == AP
        assert _roles(store, ids["dev"], AP) == ["developer"] and _roles(store, ids["dev"], dental) == []
        assert _roles(store, ids["dev"], GB) == []
    assert any(e["action"] == "person.move" and e["reason"] == "person_changed" for e in _audit(store))


def test_a_role_changed_while_moving_is_a_conflict_and_undone(world):
    """A role in the old organization ended by someone else after the plan: the revoke is refused, the move is undone
    and the superadmin reads 'this person was just changed' (409), not a role-change notice."""
    _, runtime, root_client, _, ids, _ = world
    store, admin = runtime.store, runtime.admin
    root = store.get_principal(ids["root"])
    plan = PersonMover(admin).plan(root, ids["dev"], AP, ["developer"], ids["gb_admin"], REASON)
    for binding in plan.ending:
        store.revoke_binding(binding.binding_id, "someone-else")
    with pytest.raises(PersonChanged):
        PersonMover(admin)._apply(root, plan, ids["gb_admin"], REASON)
    assert store.get_principal(ids["dev"]).home_org_id == GB and _roles(store, ids["dev"], AP) == []
    assert _owner(store, "main.lh.claim_intake") == ids["dev"]
    assert root_client.post(_move_path(ids["dev"]), _body(owner=ids["gb_admin"])).status_code in (200, 409)


# ------------------------------------------------------------- nothing for org admins
@pytest.mark.parametrize("persona,own", [("gb-admin", GB), ("ap-admin", AP)])
def test_org_admins_have_no_way_to_move_anyone(world, persona, own):
    """Only superadmins move people: an org admin of either organization finds no route, field or side door that
    moves a person or changes their home organization, and is never told where a moved person went."""
    app, runtime, root, _, ids, _ = world
    store = runtime.store
    admin = Person(app, persona)
    other = GB if own == AP else AP
    stranger = _pid(Person(app, "ap-developer" if own == GB else "gb-developer"))
    homes = {pid: store.get_principal(pid).home_org_id for pid in (ids["dev"], stranger)}
    me = admin.get("/api/me").json()
    assert "access.grant.any" not in str(me["permissions"])                        # the UI shows no move icon
    # the move routes themselves
    assert admin.post(_move_path(stranger), _body(to=own, frm=other)).status_code == 403
    assert admin.get(f"{_move_path(stranger)}/impact?to_org_id={own}").status_code == 403
    # an organization in an edit or add body
    edit = {"display_name": "Made Up", "roles": ["developer"]}
    for field in ("org_id", "home_org_id", "to_org_id"):
        assert admin.post(f"/api/access/orgs/{own}/people/{stranger}", {**edit, field: own}).status_code == 422
    # a person of the other organization through this organization's routes: not found, nothing changed
    assert admin.post(f"/api/access/orgs/{own}/people/{stranger}", edit).status_code == 404
    assert admin.post(f"/api/access/orgs/{own}/people/{stranger}/status", {"status": "suspended"}).status_code == 404
    assert admin.get(f"/api/access/orgs/{own}/people/{stranger}/impact?action=remove").status_code == 404
    # the other organization's routes: not found
    assert admin.get(f"/api/access/orgs/{other}/people").status_code == 404
    assert admin.post(f"/api/access/orgs/{other}/people/{stranger}", edit).status_code == 404
    assert admin.post(f"/api/access/orgs/{other}/mappings", {"group": "lh-gb-developers", "role": "developer"}).status_code in (403, 404)
    # adding the other organization's person by e-mail, one or by file: refused, without naming the other organization
    email = store.get_principal(stranger).email
    added = admin.post(f"/api/access/orgs/{own}/people", {"email": email, "display_name": "Made Up", "roles": ["developer"]})
    assert added.status_code == 409 and added.json()["detail"]["code"] == "person_in_other_org"
    assert store.get_org(other).name not in added.text
    applied = _upload(admin, f"/api/access/orgs/{own}/people", _file(f"{email},Made Up,developer"), check=False)
    assert applied.status_code in (200, 409) and store.get_org(other).name not in applied.text
    # a group of this organization mapped to a role: never applied to a person whose home is the other organization
    assert admin.post(f"/api/access/orgs/{own}/mappings", {"group": "lh-gb-developers" if own == AP else "lh-ap-developers",
                                                           "role": "developer"}).status_code in (200, 201)
    Person(app, "ap-developer" if own == GB else "gb-developer")                       # signs in with that group
    assert _roles(store, stranger, own) == []
    assert {pid: store.get_principal(pid).home_org_id for pid in homes} == homes
    # after a superadmin's move, neither organization's audit says where the person went
    assert root.post(_move_path(ids["dev"]), _body(owner=ids["gb_admin"])).status_code == 200
    audit = admin.get("/api/access/audit?limit=100").text
    assert "person.move" not in audit and f"to_org={AP}" not in audit and f"from_org={GB}" not in audit


# ------------------------------------------------------------------- undo
def test_a_failing_step_undoes_everything(world):
    app, runtime, root, dev, ids, share = world
    store = runtime.store
    real, calls = store.reown_resource, []

    def failing(*args):
        calls.append(args)
        if len(calls) == 2:
            raise RuntimeError("the store is gone")
        return real(*args)

    store.reown_resource = failing
    failed = Person(app, "platform-admin", raise_server_exceptions=False).post(
        _move_path(ids["dev"]), _body(owner=ids["gb_admin"]))
    assert failed.status_code == 500
    store.reown_resource = real
    person = store.get_principal(ids["dev"])
    assert person.home_org_id == GB
    assert _roles(store, ids["dev"], GB) == ["developer"] and _roles(store, ids["dev"], AP) == []
    assert _owner(store, "main.lh.claim_intake") == ids["dev"] == _owner(store, "main.lh.dental_notes")
    assert any(s.grantee_id == ids["dev"] for s in store.shares_of("prompt", "main.lh.member_letters"))
    assert dev.get("/api/me").json()["signed_in"] is True                         # sessions untouched
    assert any(e["action"] == "person.move" and e["reason"] == "undone" for e in _audit(store))


# ------------------------------------------------------------------- notices
def test_move_notices_are_catalogued():
    from lighthouse_poc.api.errors import CATALOG
    refused = CATALOG.classify(PersonMoveRefused("same_org", "this person already belongs to Benefits Team"))
    assert refused.code == "person_move_refused" and refused.message.startswith("This person already belongs")
    assert CATALOG.classify(PersonChanged("moved meanwhile")).code == "person_changed"
