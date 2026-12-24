"""Prompts are seen by their owner and the people they are shared with; sharing, cloning and owners (X-44, ADR-043)."""

import io
import logging
from types import SimpleNamespace

import pytest
from test_access_enforcement import LEGACY, Person, _app, _prompts, give
from test_app_use_case_prompts import Datasets
from test_use_cases import _index

from lighthouse_poc.access.model import Principal, Scope
from lighthouse_poc.access.sharing import PromptAccess, PromptSharing, ResourceNames
from lighthouse_poc.platform.use_cases import CREATED_TAG, Experiment

LOG = logging.getLogger("test_prompt_sharing")
MINE, SHARES = "lh.claims.intake_triage", "/api/prompts/lh.claims.intake_triage/shares"
TEXT = "Return JSON with summary.\n{{letter}}"
AP, GB = "agenticplatform", "group-benefits"


def _id(person):
    return person.get("/api/me").json()["principal"]["principal_id"]


@pytest.fixture
def world():
    """One prompt of the Platform Team developer, with text, tags, a review and one retired version."""
    app, runtime, registry = _app()
    registry.names.append(MINE)
    tags = {"lighthouse_registered_by": "ap.developer@corp.example"}
    registry.versions = lambda name: [
        {
            "version": "2",
            "aliases": [],
            "status": "pending review",
            "template": TEXT,
            "tags": dict(tags),
            "is_chat": False,
            "review": {"reviewer": "someone", "run_id": "r1"},
            "retired": None,
        },
        {
            "version": "1",
            "aliases": [],
            "status": "retired",
            "template": "old {{letter}}",
            "tags": dict(tags),
            "is_chat": False,
            "review": None,
            "retired": {"by": "ap.developer@corp.example", "at": "2026-12-01"},
        },
    ]
    registry.version_detail = lambda name, version: {**registry.versions(name)[0], "eval_runs": [{"run_id": "r1"}]}
    registry.prompt_exists = lambda name: name in registry.names
    app.state.services._evaluations = SimpleNamespace(
        runs_for_version=lambda name, version: [{"run_id": "r1", "prompt_version": "2"}]
    )
    owner = Person(app, "ap-developer")
    give(runtime, MINE, owner)
    return SimpleNamespace(app=app, runtime=runtime, registry=registry, owner=owner, store=runtime.store)


def _second_developer(world):
    """The viewer persona, made a developer too."""
    person = Person(world.app, "ap-viewer")
    world.store.add_binding(_id(person), "developer", Scope.org(AP), "x")
    return person


def _share(world, who=None, access="view", by=None, **more):
    body = {"access": access, **({"principal_id": _id(who)} if who else {}), **more}
    return (by or world.owner).post(SHARES, body)


def _put(person, path, body):
    return person.client.put(path, json=body, headers={"x-lighthouse-csrf": person.client.cookies.get("lh_csrf")})


def _access(person):
    return {p["name"]: p["access"] for p in person.get("/api/prompts").json()["prompts"]}


# ------------------------------------------------------------------ who sees what
def test_people_see_their_own_and_shared_prompts_and_reviewers_and_admins_all(world):
    assert _access(world.owner) == {MINE: "owner"}  # not the prompt nobody owns
    assert _prompts(Person(world.app, "ap-viewer")) == []
    for persona in ("ap-admin", "ap-reviewer", "platform-admin", "auditor"):
        assert _access(Person(world.app, persona)) == {LEGACY: "all", MINE: "all"}, persona
    assert Person(world.app, "ap-admin").get("/api/prompts").json()["sees_all"] is True
    assert world.owner.get("/api/prompts").json()["sees_all"] is False


def test_an_unshared_prompt_and_an_unknown_one_answer_the_same(world):
    viewer = Person(world.app, "ap-viewer")
    for name in (MINE, "lh.claims.never_heard_of"):
        refused = viewer.get(f"/api/prompts/{name}/versions")
        assert refused.status_code == 403 and refused.json()["detail"]["code"] == "prompt_not_shared"


def test_can_view_reads_tests_and_clones_but_changes_nothing(world):
    other = _second_developer(world)
    assert _share(world, other).status_code == 200
    assert _access(other) == {MINE: "view"}
    seen = other.get(f"/api/prompts/{MINE}/versions").json()
    assert seen["eval_runs"] and not any(seen[k] for k in ("can_edit", "can_retire", "can_retire_prompt", "can_share"))
    for method, path, body in (
        ("post", "versions", {"template": "x", "change_note": "y"}),
        ("post", "retire", {}),
        ("post", "versions/2/decision", {"run_id": "r1", "decision": "approved", "reviewer": "x", "rationale": "ok"}),
        ("post", "versions/2/publish", {}),
        ("post", "shares", {"access": "view", "everyone": True}),
    ):
        refused = getattr(other, method)(f"/api/prompts/{MINE}/{path}", body)
        assert refused.status_code == 403 and refused.json()["detail"]["code"] == "prompt_view_only", path
    assert other.get("/api/playground/cases?prompt_name=" + MINE).status_code != 403  # trying it is reading it
    assert other.get("/api/review/queue").json()["pending"][0]["can_decide"] is False


def test_can_edit_adds_versions_but_does_not_retire_or_share(world):
    other = _second_developer(world)
    assert _share(world, other, "edit").status_code == 200
    seen = other.get(f"/api/prompts/{MINE}/versions").json()
    assert (seen["can_edit"], seen["can_retire"], seen["can_retire_prompt"], seen["can_share"], seen["access"]) == (
        True,
        False,
        False,
        False,
        "edit",
    )
    assert (
        other.post(f"/api/prompts/{MINE}/versions", {"template": "Hi {{case}}", "change_note": "better"}).status_code
        == 200
    )
    assert other.post(f"/api/prompts/{MINE}/retire", {}).status_code == 403
    assert _share(world, Person(world.app, "ap-reviewer"), by=other).status_code == 403
    assert other.get("/api/review/queue").json()["pending"][0]["can_decide"] is True  # a developer may review (AC13)


def test_everyone_in_the_organization_and_stopping(world):
    viewer = Person(world.app, "ap-viewer")
    listed = world.owner.post(SHARES, {"access": "edit", "everyone": True}).json()
    assert listed["shares"][0]["name"] == "Everyone in Platform Team"
    assert _access(viewer) == {MINE: "edit"}
    assert viewer.get(f"/api/prompts/{MINE}/versions").json()["can_edit"] is False  # the role still decides
    assert _prompts(Person(world.app, "gb-developer")) == []  # everyone of this organization only
    left = world.owner.delete(f"{SHARES}/{listed['shares'][0]['share_id']}").json()
    assert left["shares"] == [] and _prompts(viewer) == []
    assert [e["action"] for e in world.store.events if e["action"] == "prompt.share"] == ["prompt.share"] * 2


# ---------------------------------------------------------------------- outside
def test_outside_the_organization_only_view_and_only_the_text(world):
    guest = Person(world.app, "gb-developer")
    email = "gb.developer@corp.example"
    refused = world.owner.post(SHARES, {"access": "edit", "email": email})
    assert refused.status_code == 409 and "only be shared as Can view" in refused.json()["detail"]
    shared = world.owner.post(SHARES, {"access": "view", "email": email.upper()}).json()["shares"]
    assert [(s["outside"], s["access"], s["active"]) for s in shared] == [(True, "view", True)]
    row = guest.get("/api/prompts").json()["prompts"]
    assert [(p["name"], p["access"], p["from_org"], p["can_edit"]) for p in row] == [
        (MINE, "outside", "Platform Team", False)
    ]
    seen = guest.get(f"/api/prompts/{MINE}/versions").json()
    assert seen["versions"][0]["template"] == TEXT and seen["eval_runs"] == [] and seen["used_by_agents"] == []
    detail = guest.get(f"/api/prompts/{MINE}/versions/2")
    for answer in (guest.get(f"/api/prompts/{MINE}/versions"), detail, guest.get("/api/prompts")):
        assert "corp.example" not in answer.text and "r1" not in answer.text, answer.url  # no people, reviews or runs
    assert guest.get("/api/review/queue").json()["pending"] == []
    assert MINE not in guest.get("/api/playground/prompts").text
    for path in (f"/api/playground/cases?prompt_name={MINE}", f"/api/evals/options?prompt_name={MINE}"):
        assert guest.get(path).status_code == 403
    assert guest.post(f"/api/prompts/{MINE}/versions", {"template": "x", "change_note": "y"}).status_code == 403
    assert guest.get(SHARES).status_code == 403


@pytest.mark.parametrize(
    "body, status, words",
    [
        ({"access": "view", "email": "stranger@corp.example"}, 409, "has signed in yet"),
        ({"access": "view"}, 422, "Choose one person"),
        ({"access": "owner", "everyone": True}, 422, "access"),
        ({"access": "view", "everyone": True, "email": "someone@corp.example"}, 422, "Choose one person"),
        ({"access": "view", "principal_id": "nobody"}, 409, "not a member"),
        ({"access": "view", "email": "ap.developer@corp.example"}, 409, "owns the prompt"),
    ],
)
def test_a_share_that_cannot_work_is_refused_with_the_reason(world, body, status, words):
    answer = world.owner.post(SHARES, body)
    assert answer.status_code == status and words in answer.text
    assert world.store.shares == {}


def test_can_edit_needs_a_role_that_edits(world):
    reviewer = Person(world.app, "ap-reviewer")
    refused = _share(world, reviewer, "edit")
    assert refused.status_code == 409 and "role that does not change prompts" in refused.json()["detail"]
    assert _share(world, reviewer).status_code == 200


def test_sharing_again_changes_the_access_and_a_member_found_by_e_mail_is_inside(world):
    other = _second_developer(world)
    _share(world, other)
    again = world.owner.post(SHARES, {"access": "edit", "email": "ap.viewer@corp.example"}).json()["shares"]
    assert [(s["access"], s["outside"]) for s in again] == [("edit", False)]


def test_a_retired_prompt_is_not_shared_any_more(world):
    versions = world.registry.versions(MINE)[1:]
    world.registry.versions = lambda name: versions
    assert world.owner.post(SHARES, {"access": "view", "everyone": True}).status_code == 409


def test_a_share_inside_ends_with_the_membership_and_one_outside_with_the_organization(world):
    auth, names = world.runtime.authorizer, (MINE,)
    level = lambda pid: PromptAccess(world.store, auth, Principal(pid)).level(*names)
    joined = world.store.add_binding("p1", "developer", Scope.org(AP), "x")
    world.store.add_share("prompt", MINE, AP, "person", "p1", "edit", False, "x")
    world.store.add_share("prompt", MINE, AP, "person", "p2", "view", True, "x")
    assert (level("p1"), level("p2"), level("p3")) == ("edit", "outside", "none")
    world.store.revoke_binding(joined.binding_id, "x")
    assert level("p1") == "none"
    world.store.add_binding("p2", "developer", Scope.org(AP), "x")
    assert level("p2") == "view"  # joined: now a member with "can view"


# ------------------------------------------------------------------------ owner
def test_administrators_set_the_owner_and_the_former_one_can_still_edit(world):
    other, admin = _second_developer(world), Person(world.app, "ap-admin")
    _share(world, other)
    body = {"principal_id": _id(other)}
    assert _put(world.owner, f"/api/prompts/{MINE}/owner", body).status_code == 403
    refused = _put(admin, f"/api/prompts/{MINE}/owner", {"principal_id": _id(Person(world.app, "ap-reviewer"))})
    assert refused.status_code == 409
    done = _put(admin, f"/api/prompts/{MINE}/owner", body).json()
    assert done["owner"]["principal_id"] == _id(other) and [s["access"] for s in done["shares"]] == ["edit"]
    assert _access(other) == {MINE: "owner"} and _access(world.owner) == {MINE: "edit"}


def test_unowned_prompts_get_an_owner_and_owned_or_other_organizations_stay(world):
    world.store.assign_resource("prompt", "lh.claims.benefits", GB)
    someone = _second_developer(world)
    owner = world.store.get_principal(_id(someone))
    names = [LEGACY, MINE, "lh.claims.benefits", "local.claim_settlement_review"]
    sharing = PromptSharing(world.store, world.runtime.authorizer)
    assert sorted(sharing.assign_unowned(names, owner)) == sorted([LEGACY, "local.claim_settlement_review"])
    assert sharing.assign_unowned(names, owner) == []  # a second run changes nothing
    assert world.store.resource_map("prompt")[MINE] == (AP, _id(world.owner))


def test_two_prompts_with_the_same_short_name_are_shared_one_by_one(world):
    names = ResourceNames({"lh.claims.x": ("o1", "a"), "x": ("o2", "b")})
    assert (names.get("x"), names.get("lh.claims.x"), names.get("other.x")) == (("o2", "b"), ("o1", "a"), ("o2", "b"))
    world.registry.names.append("local.intake_triage")
    viewer = Person(world.app, "ap-viewer")
    world.owner.post("/api/prompts/local.intake_triage/shares", {"access": "view", "everyone": True})
    assert _access(viewer) == {"local.intake_triage": "view"}


def test_a_prompt_made_again_under_a_retired_name_is_not_shared_by_its_former_owner(world):
    world.owner.post(SHARES, {"access": "view", "everyone": True})
    assert (
        Person(world.app, "ap-admin")
        .post("/api/prompts", {"use_case": "intake_triage", "template": "Hi {{case}}", "change_note": "n"})
        .status_code
        == 200
    )
    assert world.store.shares == {}


# ------------------------------------------------------------------------ clone
CLONE = {"version": "2", "name": "my_letters", "label": "My letters"}


@pytest.fixture
def cloning(world):
    index, _ = _index()
    made = index._source.list
    index._source.create = lambda name, tags: "88"
    index._source.list = lambda limit: made(limit) + [Experiment("88", "/lh-my_letters", {CREATED_TAG: "my_letters"})]
    services = world.app.state.services
    services._experiments = index
    services.catalog.use_cases = lambda: [
        {
            "name": "intake_triage",
            "adapter": "chat_prompt",
            "prompt_name": MINE,
            "output_fields": ["summary"],
            "dataset": {"input_variables": ["letter", "product"], "cases": 1},
            "prompt": {"registered": True, "versions": 2},
        }
    ]
    services.playgrounds.known_records = lambda use_case, owns=None: [
        {"inputs": {"letter": "Hello"}, "tags": {"case_id": "L1"}, "secret_column": 1}
    ]
    sets = Datasets()
    sets.create = lambda use_case, suffix, records, variables, user, note=None: (
        sets.sets.append((use_case, suffix, records, variables)) or {"name": f"{use_case}_{suffix}"}
    )
    services.catalog._datasets_service = sets
    created = []
    keep = world.registry.create_prompt
    world.registry.create_prompt = lambda name, template, note, user=None, author_principal=None, chat=False: (
        created.append((name, template, note)) or keep(name, template, note)
    )
    world.sets, world.created, world.index = sets.sets, created, index
    return world


def test_a_view_only_prompt_is_cloned_into_ones_own(cloning):
    other = _second_developer(cloning)
    _share(cloning, other)
    assert other.get(f"/api/prompts/{MINE}/clone").json() == {"records": 1}
    made = other.post(f"/api/prompts/{MINE}/clone", {**CLONE, "copy_records": True})
    assert made.status_code == 200, made.text
    assert (made.json()["use_case"], made.json()["records"]) == ("my_letters", 1)
    assert cloning.created == [("my_letters", TEXT, "Cloned from intake_triage version 2")]
    assert cloning.sets == [
        ("my_letters", "golden", [{"inputs": {"letter": "Hello"}, "tags": {"case_id": "L1"}}], ["letter", "product"])
    ]
    owners = cloning.store.resource_map
    assert owners("prompt")[made.json()["name"]] == owners("usecase")["my_letters"] == (AP, _id(other))
    assert _access(other) == {MINE: "view", made.json()["name"]: "owner"}  # the original is as it was


def test_from_outside_the_copy_is_in_ones_own_organization_and_records_stay(cloning):
    guest = Person(cloning.app, "gb-developer")
    cloning.owner.post(SHARES, {"access": "view", "email": "gb.developer@corp.example"})
    assert guest.get(f"/api/prompts/{MINE}/clone").json() == {"records": 0}
    made = guest.post(f"/api/prompts/{MINE}/clone", {**CLONE, "copy_records": True}).json()
    assert made["records"] == 0 and cloning.sets == []  # asked for, still not copied
    assert cloning.store.resource_map("prompt")[made["name"]] == (GB, _id(guest))


@pytest.mark.parametrize("inside", [True, False])
def test_field_descriptions_are_copied_inside_the_organization_only(cloning, inside):
    services, shapes = cloning.app.state.services, cloning.app.state.services.catalog.use_case_shapes
    services.catalog.use_case_shapes = lambda: [
        {**s, "field_meanings": {"summary": "Our internal wording"}} for s in shapes()
    ]
    kept, create = [], cloning.index.create
    cloning.index.create = lambda *args, settings=None, **kw: (
        kept.append(settings) or create(*args, settings=settings, **kw)
    )
    if inside:
        person = _second_developer(cloning)
        _share(cloning, person)
    else:
        person = Person(cloning.app, "gb-developer")
        cloning.owner.post(SHARES, {"access": "view", "email": "gb.developer@corp.example"})
    made = person.post(f"/api/prompts/{MINE}/clone", CLONE)
    assert made.status_code == 200, made.text
    assert kept[0]["field_meanings"] == ({"summary": "Our internal wording"} if inside else {})
    assert kept[0]["variables"] == ["letter", "product"] and kept[0]["output_fields"] == ["summary"]


def test_who_may_not_build_or_see_the_prompt_makes_no_copy(cloning):
    viewer, reviewer = Person(cloning.app, "ap-viewer"), Person(cloning.app, "ap-reviewer")
    assert viewer.post(f"/api/prompts/{MINE}/clone", CLONE).json()["detail"]["code"] == "prompt_not_shared"
    _share(cloning, viewer)
    for person in (viewer, reviewer):
        assert person.post(f"/api/prompts/{MINE}/clone", CLONE).status_code == 403
    assert cloning.created == [] and "my_letters" not in cloning.store.resource_map("usecase")


@pytest.mark.parametrize(
    "change, status, words",
    [
        ({"version": "1"}, 409, "retired"),
        ({"version": "7"}, 404, "not found"),
        ({"name": "intake_triage"}, 409, "already used"),
        ({"name": "Bad Name"}, 422, "name"),
    ],
)
def test_a_clone_that_cannot_work_creates_nothing(cloning, change, status, words):
    answer = cloning.owner.post(f"/api/prompts/{MINE}/clone", {**CLONE, **change})
    assert answer.status_code == status and words in answer.text
    assert cloning.created == [] and "my_letters" not in cloning.store.resource_map("usecase")


def test_a_failure_says_what_was_created(cloning):
    def broken(*args, **kwargs):
        raise RuntimeError("registry down")

    cloning.registry.create_prompt = broken
    answer = cloning.owner.post(f"/api/prompts/{MINE}/clone", CLONE)
    assert answer.status_code == 409 and "The use case my_letters was created" in answer.json()["detail"]
    assert "registry down" not in answer.text


# ----------------------------------------------------------------- other pages
def test_a_hidden_prompt_shows_no_text_or_results_elsewhere(world):
    services = world.app.state.services
    services.catalog.use_cases = lambda: [
        {
            "name": "claim_settlement_review",
            "prompt_name": LEGACY,
            "prompt": {"registered": True, "versions": 2},
            "latest_run": {"run_id": "secret-run"},
            "latest_version": "2",
        }
    ]
    mine = world.owner.get("/api/usecases").json()["use_cases"][0]
    assert mine["prompt_hidden"] and mine["latest_run"] is None
    assert "secret-run" in Person(world.app, "ap-admin").get("/api/usecases").text
    services.dashboards.eval_runs = lambda limit: [
        {"run_id": "a", "prompt_name": LEGACY},
        {"run_id": "b", "prompt_name": MINE},
    ]
    assert [r["run_id"] for r in world.owner.get("/api/evals/runs").json()["runs"]] == ["b"]
    services.dashboards.eval_run = lambda run_id: {"run": {"run_id": run_id, "prompt_name": LEGACY}}
    assert world.owner.get("/api/evals/runs/a").status_code == 404


def test_the_command_gives_unowned_prompts_to_a_person(world, monkeypatch):
    from lighthouse_poc import cli

    out = io.StringIO()
    ctx = SimpleNamespace(profile=world.app.state.services.profile, logger=LOG, registry=None, out=out)
    monkeypatch.setattr("lighthouse_poc.access.cli.cli_runtime", lambda profile, logger: world.runtime)
    monkeypatch.setattr(
        "lighthouse_poc.prompt_service.PromptRegistryService",
        lambda *a, **k: SimpleNamespace(prompt_names=lambda: [LEGACY, MINE]),
    )
    assert cli.cmd_platform_prompts(ctx, SimpleNamespace(email="ap.developer@corp.example")) == 0
    assert LEGACY in out.getvalue() and "1 of 2 prompts" in out.getvalue() and "@" not in out.getvalue()
    with pytest.raises(Exception, match="has signed in yet"):
        cli.cmd_platform_prompts(ctx, SimpleNamespace(email="nobody@corp.example"))
