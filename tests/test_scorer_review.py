"""US4 (ADR-030): scorer format, built-in gates, the check on known examples, review, and who may do what."""

import json
import logging
from types import SimpleNamespace

import mlflow
import pytest
from fastapi.testclient import TestClient
from job_harness import Following
from test_access_enforcement import Person as _Person
from test_access_enforcement import _app
from test_scorer_store import Rows
from test_use_cases import FOUND, _index

from lighthouse_poc.api.errors import CATALOG
from lighthouse_poc.builtin_gates import GateSettings, builtin_gates
from lighthouse_poc.config import load_profile
from lighthouse_poc.exceptions import ModelInvocationError
from lighthouse_poc.platform.migrations import SchemaMigrator
from lighthouse_poc.platform.naming import PlatformNames
from lighthouse_poc.platform.scorer_repository import ScorerRepository
from lighthouse_poc.platform.scorer_review import JudgeMirror, ScorerAlreadyDecided, ScorerCheckNeeded, ScorerReview
from lighthouse_poc.platform.scorer_store import LocalScorerStore
from lighthouse_poc.platform.use_cases import UseCaseHasScorers, UseCaseNameTaken
from lighthouse_poc.rubric import CRITERIA, SPEC_DIR, evaluate_criterion, load_spec
from lighthouse_poc.scorer_check import ScorerChecker, judge_scorer, probe_pattern, rubric_scorer
from lighthouse_poc.scorer_format import SCHEMA_FILE, STARTERS, ScorerFormatError, json_schema, parse

LOG = logging.getLogger("test_scorer_review")
ORG, CASE = "agenticplatform", "intake_triage"
RUBRIC, JUDGE = STARTERS["rubric"], STARTERS["judge"]


def Person(app, persona, *args, **kwargs):  # noqa: N802 - Q8: Studio and scorer posts wait for their job
    return Following(_Person(app, persona, *args, **kwargs), app)


# -------------------------------------------------------------------- format
def test_starters_follow_the_format_and_judge_their_own_examples():
    assert parse(JUDGE).judge.type == "guidelines"
    results = ScorerChecker(load_profile("local", env={}), LOG).run(parse(RUBRIC), use_case_id=CASE, org_id=ORG)
    assert [r.correct for r in results] == [True, True]


@pytest.mark.parametrize(
    "text, expected",
    [
        ("[", "not valid YAML"),
        ("- a", "YAML mapping"),
        ("a: 1", "format: is missing"),
        (RUBRIC.replace("regex_absent", "python"), "criterion"),
        (RUBRIC.replace("field: reply_draft", "code: import os"), "criterion → code: is not part of the format"),
        (RUBRIC.replace("name: reply_no_amount", "name: ../../x"), "name"),
        (RUBRIC.replace("weight: 2", "weight: 0"), "weight"),
        (RUBRIC.replace("kind: rubric", "kind: judge"), "kind judge needs 'judge'"),
        (JUDGE.replace("name: reply_is_polite_and_plain", "name: safety"), "built-in judge"),
        (JUDGE.replace("expected: fail", "expected: pass"), "one that must fail"),
        (JUDGE.split("examples:")[0], "example that must pass"),
    ],
)
def test_mistakes_are_explained(text, expected):
    with pytest.raises(ScorerFormatError) as error:
        parse(text)
    assert any(expected in e for e in error.value.errors), error.value.errors


def test_instructions_need_the_outputs_and_known_variables():
    def judge(instructions):
        return (
            JUDGE.split("judge:")[0]
            + f"judge: {{type: instructions, instructions: '{instructions}'}}\nexamples:"
            + JUDGE.split("examples:")[1]
        )

    assert parse(judge("Is {{ outputs }} polite, given {{ inputs }}?")).judge.type == "instructions"
    for bad in ("Is it polite?", "Is {{ outputs }} like {{ trace }}?"):
        with pytest.raises(ScorerFormatError):
            parse(judge(bad))


def test_a_runaway_pattern_is_refused_and_our_own_patterns_are_not():
    slow = RUBRIC.split("  pattern:")[0] + "  pattern: '(a+)+$'\n"
    with pytest.raises(ScorerFormatError, match="too long"):
        probe_pattern(parse(slow))
    probe_pattern(parse(RUBRIC))
    for path in SPEC_DIR.glob("*.yaml"):
        for c in load_spec(path.stem).rubric:
            if "pattern" in c.options:
                probe_pattern(SimpleNamespace(criterion=SimpleNamespace(pattern=c.options["pattern"]), examples=[]))


def test_the_studio_page_edits_a_scorer_as_fields():
    """A file comes back as fields; fields sent back as JSON come back as a readable file."""
    import json

    import yaml

    from lighthouse_poc.api.scorers import as_parts
    from lighthouse_poc.scorer_format import STARTERS, parse

    kept = as_parts(STARTERS["judge"])
    assert kept["content"] == STARTERS["judge"] and kept["fields"]["kind"] == "judge"  # comments stay
    changed = as_parts(json.dumps({**kept["fields"], "weight": 3}))
    assert (
        changed["content"].startswith("format: lighthouse.scorer/v1\nname: ") and parse(changed["content"]).weight == 3
    )
    assert yaml.safe_load(changed["content"]) == changed["fields"]


def test_the_published_schema_is_the_code():
    """Rewrite it with: python -m lighthouse_poc.scorer_format"""
    shape = lambda s: {name: sorted(d.get("properties", {})) for name, d in {**s["$defs"], "root": s}.items()}
    assert shape(json.loads(SCHEMA_FILE.read_text())) == shape(json_schema())
    offered = {
        d["properties"]["type"]["const"]
        for d in json_schema()["$defs"].values()
        if "const" in d.get("properties", {}).get("type", {})
    }
    assert offered - {"guidelines", "instructions"} == set(CRITERIA) - {
        "json_object",
        "non_decision",
        "scorer_draft",
        "dataset_draft",
    }  # those are gates


# --------------------------------------------------------------------- gates
def _failed(settings, output):
    return [g.name for g in builtin_gates(settings) if evaluate_criterion(g, {}, output, {}).value < 1]


def test_a_use_case_sets_up_gates_but_cannot_drop_the_mandatory_ones():
    assert [g.name for g in builtin_gates(GateSettings())] == ["json_object", "non_decision_boundary"]
    assert _failed(GateSettings(), {"reply": "ok"}) == []
    assert _failed(GateSettings(), {"benefit_determination": "Approved"}) == ["non_decision_boundary"]
    declared = GateSettings(("reply", "decision"), "decision")
    assert _failed(declared, {"reply": "ok", "decision": "Not determined"}) == []
    assert _failed(declared, {"reply": "ok"}) == ["required_fields", "non_decision_boundary"]
    assert _failed(declared, "not json") == ["json_object", "required_fields", "non_decision_boundary"]


# --------------------------------------------------------------------- check
def _judge_profile():
    return load_profile("local", env={"KONG_API_KEY": "FAKE-not-a-secret"})


def _with_judge(verdict, monkeypatch):
    monkeypatch.setenv("KONG_API_KEY", "FAKE-not-a-secret")
    return ScorerChecker(_judge_profile(), LOG, judge_factory=lambda scorer, options: verdict)


def test_a_judge_that_passes_everything_is_found_out(monkeypatch):
    lenient = _with_judge(
        lambda inputs, outputs: SimpleNamespace(value="yes", error=None, rationale="fine"), monkeypatch
    )
    results = lenient.run(parse(JUDGE), use_case_id=CASE, org_id=ORG)
    assert [(r.expected, r.actual) for r in results] == [("pass", "pass"), ("fail", "pass")]


def test_no_answer_is_an_outage_not_a_failed_check(monkeypatch):
    def down(inputs, outputs):
        raise RuntimeError("connection refused")

    for silent in (down, lambda inputs, outputs: SimpleNamespace(value=None, error="x", rationale=None)):
        with pytest.raises(ModelInvocationError) as error:
            _with_judge(silent, monkeypatch).run(parse(JUDGE), use_case_id=CASE, org_id=ORG)
        assert CATALOG.classify(error.value).status >= 500


def test_compiled_scorers_carry_our_names():
    assert rubric_scorer(parse(RUBRIC)).name == "rubric_reply_no_amount"
    assert judge_scorer(parse(JUDGE), {"model": "openai:/x"}).name == "judge_reply_is_polite_and_plain"


# -------------------------------------------------------------------- review
def _review(tmp_path, verdict=lambda i, o: True, mirror=None):
    rows, run = Rows(), lambda statement: statement()
    checker = ScorerChecker(
        _judge_profile(),
        LOG,
        judge_factory=lambda scorer, options: (
            lambda inputs, outputs: SimpleNamespace(value=verdict(inputs, outputs), error=None, rationale="because")
        ),
    )
    return ScorerReview(
        ScorerRepository(LocalScorerStore(tmp_path), run, run, lambda: rows, LOG),
        checker,
        mirror or JudgeMirror(lambda: "openai:/x", LOG),
    )


def _decide(review, version, decision="approved", name="reply_no_amount", reviewer="p2", **kw):
    return review.decide(
        ORG,
        CASE,
        name,
        version,
        decision,
        note="looks right",
        reviewer=reviewer,
        self_approved=False,
        experiment_id=None,
        **kw,
    )["version"]


def test_approval_needs_a_passing_check_of_that_version(tmp_path):
    review = _review(tmp_path)
    review.save(ORG, CASE, RUBRIC)
    with pytest.raises(ScorerCheckNeeded):
        _decide(review, 1)
    review.check(ORG, CASE, "reply_no_amount", 1)
    assert _decide(review, 1).status == "approved"
    review.save(ORG, CASE, RUBRIC.replace("outputs: {reply_draft: Please", "outputs: {reply_draft: $5 Please"))
    assert review.version(ORG, CASE, "reply_no_amount", 2).check_status is None  # v1's check does not carry over
    review.check(ORG, CASE, "reply_no_amount", 2)
    checked = review.version(ORG, CASE, "reply_no_amount", 2)
    assert (checked.check_status, checked.check_summary) == ("failed", "1 of 2 examples correct; wrong: 1")
    with pytest.raises(ScorerCheckNeeded):
        _decide(review, 2)
    assert _decide(review, 2, "rejected").status == "rejected"


def test_a_decision_counts_once(tmp_path):
    review = _review(tmp_path)
    review.save(ORG, CASE, RUBRIC)
    review.check(ORG, CASE, "reply_no_amount", 1)
    _decide(review, 1)
    for again in ("approved", "rejected"):
        with pytest.raises(ScorerAlreadyDecided):
            _decide(review, 1, again)
    with pytest.raises(ScorerAlreadyDecided):  # the evidence behind an approval stays as it was
        review.check(ORG, CASE, "reply_no_amount", 1)
    assert _decide(review, 1, "retired").status == "retired"


def test_of_two_reviewers_at_once_the_first_one_counts(tmp_path):
    review = _review(tmp_path)
    review.save(ORG, CASE, RUBRIC)
    update = review.repository.update

    def overtaken(*args):
        review.repository.update = update
        update(*args[:5], {"status": "rejected", "decided_by": "p1"})
        update(*args)

    review.check(ORG, CASE, "reply_no_amount", 1)
    review.repository.update = overtaken
    with pytest.raises(ScorerAlreadyDecided):
        _decide(review, 1)
    assert review.version(ORG, CASE, "reply_no_amount", 1).decided_by == "p1"


def test_an_approved_judge_is_registered_in_mlflow_without_the_key(tmp_path):
    previous = mlflow.get_tracking_uri()
    mlflow.set_tracking_uri(f"sqlite:///{tmp_path}/m.db")
    try:
        experiment = mlflow.create_experiment("us4")
        mirror = JudgeMirror(lambda: "openai:/x", LOG)
        done = mirror.register(parse(JUDGE), experiment)
        assert (done["status"], done["version"]) == ("done", 1)
        assert mirror.register(parse(JUDGE), experiment)["version"] == 2
        assert mirror.register(parse(JUDGE), "999999")["status"] == "skipped"  # reported, never raised
    finally:
        mlflow.set_tracking_uri(previous)
    assert mirror.register(parse(RUBRIC), experiment)["status"] == "skipped"


# ----------------------------------------------------------------- who may do it
class Source:
    def __init__(self):
        self.found = list(FOUND)

    def list(self, limit):
        return list(self.found)

    def create(self, name, tags):
        from lighthouse_poc.platform.use_cases import Experiment

        self.found.append(Experiment(str(100 + len(self.found)), name, tags))
        return self.found[-1].experiment_id


@pytest.fixture
def app(tmp_path):
    index, table = _index()
    index._source = Source()
    application, runtime, _ = _app("enforce", experiments=index, scorer_review=_review(tmp_path))
    application.state.table, application.state.runtime, application.state.index = table, runtime, index
    application.state.shown = []  # use cases whose list of checks in MLflow was renewed (X-20)
    application.state.services._experiment_view = SimpleNamespace(checks_changed=application.state.shown.append)
    return application


BASE = f"/api/usecases/{CASE}/scorers"


def _path(version=1, action="decision", name="reply_no_amount"):
    return f"{BASE}/{name}/versions/{version}/{action}"


def test_developer_builds_checks_and_approves_and_it_is_recorded_as_self_approved(app):
    dev = Person(app, "ap-developer")
    assert dev.post(BASE, {"content": RUBRIC, "change_note": "first"}).json()["version"] == 1
    assert (
        dev.post(_path(), {"decision": "approved", "note": "fine by me"}).json()["detail"]["code"]
        == "scorer_check_needed"
    )
    assert dev.post(_path(action="check"), {}).json()["version"]["check_status"] == "passed"
    done = dev.post(_path(), {"decision": "approved", "note": "fine by me"}).json()
    assert done["version"]["self_approved"] is True and done["mlflow"]["status"] == "skipped"
    assert app.state.shown == [CASE]
    listed = dev.get(BASE).json()
    assert listed["custom"][0]["approved_version"] == 1 and listed["settings"] is None
    assert dev.get(f"{BASE}/reply_no_amount/versions/1").json()["content"] == RUBRIC


def test_where_self_approval_is_blocked_another_person_approves(app):
    app.state.runtime.store.set_org_self_approval(ORG, "blocked")
    dev, reviewer = Person(app, "ap-developer"), Person(app, "ap-reviewer")
    dev.post(BASE, {"content": RUBRIC})
    dev.post(_path(action="check"), {})
    assert dev.get(f"{BASE}/reply_no_amount").json()["versions"][0]["can_approve"] is False
    assert (
        dev.post(_path(), {"decision": "approved", "note": "fine by me"}).json()["detail"]["code"]
        == "separation_of_duties"
    )
    assert (
        reviewer.post(_path(), {"decision": "approved", "note": "fine by me"}).json()["version"]["self_approved"]
        is False
    )


def test_viewers_and_auditors_do_not_approve(app):
    Person(app, "ap-developer").post(BASE, {"content": RUBRIC})
    viewer = Person(app, "ap-viewer")
    assert viewer.get(BASE).status_code == 200
    assert viewer.post(BASE, {"content": JUDGE}).status_code == 403
    assert viewer.post("/api/scorers/validate", {"content": JUDGE}).status_code == 403
    for persona in ("ap-viewer", "auditor"):
        assert Person(app, persona).post(_path(), {"decision": "approved", "note": "fine by me"}).status_code == 403, (
            persona
        )
    assert Person(app, "ap-reviewer").post(BASE, {"content": JUDGE}).status_code == 403


def test_only_the_owner_or_an_org_admin_saves_the_next_version(app):
    admin, dev = Person(app, "ap-admin"), Person(app, "ap-developer")
    admin.post(BASE, {"content": RUBRIC})
    assert dev.get(BASE).json()["custom"][0]["can_edit"] is False
    assert dev.post(BASE, {"content": RUBRIC}).status_code == 403
    assert admin.post(BASE, {"content": RUBRIC}).json()["version"] == 2


def test_another_organization_sees_nothing_of_it(app):
    Person(app, "ap-developer").post(BASE, {"content": RUBRIC})
    other = Person(app, "gb-admin")
    for path in (BASE, f"{BASE}/reply_no_amount", f"{BASE}/reply_no_amount/versions/1"):
        assert other.get(path).status_code in (403, 404)
    assert other.post(BASE, {"content": RUBRIC}).status_code in (403, 404)


def test_bad_files_come_back_with_the_points_to_correct(app):
    dev = Person(app, "ap-developer")
    broken = RUBRIC.replace("weight: 2", "weight: 0")
    assert dev.post("/api/scorers/validate", {"content": broken}).json()["errors"]
    answer = dev.post(BASE, {"content": broken})
    assert answer.status_code == 422 and answer.json()["detail"]["errors"]
    assert dev.get(BASE).json()["custom"] == []
    assert dev.post("/api/scorers/validate", {"content": JUDGE}).json()["valid"] is True
    assert dev.get("/api/usecases/no_such_case/scorers").status_code == 404
    assert dev.get(f"{BASE}/nothing").status_code == 404


# ----------------------------------------------------------- new use cases
NEW = {
    "name": "dental_letters",
    "label": "Dental letters",
    "variables": ["letter", " letter "],
    "output_fields": ["reply"],
    "decision_field": "benefit_determination",
    "field_meanings": {"reply": " Two sentences ", "other": "dropped"},
}


def test_a_new_use_case_belongs_to_its_creator_and_org(app):
    gb = Person(app, "gb-admin")
    made = gb.post("/api/usecases", NEW).json()
    assert (made["name"], made["org_id"], made["managed"]) == ("/lh-dental_letters", "group-benefits", True)
    assert [m["use_case_id"] for m in gb.get("/api/usecases").json()["managed"]] == ["dental_letters"]
    assert Person(app, "ap-developer").get("/api/usecases").json()["managed"] == []
    listed = gb.get("/api/usecases/dental_letters/scorers").json()
    assert listed["settings"] == {
        "variables": ["letter"],
        "output_fields": ["reply", "benefit_determination"],
        "decision_field": "benefit_determination",
        "field_meanings": {"reply": "Two sentences"},
    }
    assert [g["name"] for g in listed["builtin"]] == [
        "json_object",
        "required_fields",
        "non_decision_boundary",
        "safety",
    ]
    assert gb.post("/api/usecases", NEW).json()["detail"]["code"] == "use_case_name_taken"
    changed = gb.post("/api/usecases/dental_letters/settings", {"variables": [], "output_fields": ["a"]}).json()[
        "settings"
    ]
    assert changed == {"variables": [], "output_fields": ["a"], "decision_field": None, "field_meanings": {}}
    assert app.state.shown == ["dental_letters", "dental_letters"]  # made, then changed
    assert (
        Person(app, "ap-admin").post(f"/api/usecases/{CASE}/settings", {"output_fields": ["a"]}).status_code == 404
    )  # a spec's


def test_a_use_case_is_edited_and_retired_by_the_right_people_and_then_stays_read_only(app):
    """ADR-037: Edit and Retire follow the roles; a retired use case keeps its history and changes no more."""
    gb = Person(app, "gb-admin")
    gb.post("/api/usecases", NEW)
    flags = lambda person: person.get("/api/usecases").json()["lifecycle"]
    mine = flags(gb)["dental_letters"]
    assert (mine["status"], mine["can_edit"], mine["can_retire"]) == ("active", True, True)
    spec = flags(Person(app, "ap-admin"))[CASE]  # config/evals: edited in its file
    assert spec["can_edit"] is False and "config/evals" in spec["edit_note"] and spec["can_retire"] is True
    reader = flags(Person(app, "ap-viewer"))
    assert all(not (f["can_edit"] or f["can_retire"]) for f in reader.values())
    assert Person(app, "ap-viewer").post(f"/api/usecases/{CASE}/retire", {}).status_code == 403

    assert gb.post("/api/usecases/dental_letters/retire", {}).json() == {"name": "dental_letters", "retired": True}
    after = flags(gb)["dental_letters"]
    assert after["retired_by"] == "gb.admin@corp.example"  # the e-mail of who retired it (ADR-040)
    assert (after["status"], after["can_edit"], after["can_retire"]) == ("retired", False, False)
    again = gb.post("/api/usecases/dental_letters/retire", {})
    assert again.status_code == 409 and "already retired" in again.json()["detail"]
    frozen = gb.post("/api/usecases/dental_letters/settings", {"variables": [], "output_fields": ["b"]})
    assert frozen.status_code == 409 and "is retired" in frozen.json()["detail"]
    assert gb.get("/api/usecases/dental_letters/scorers").status_code == 200  # reading stays possible
    assert gb.post("/api/usecases/nobody_here/retire", {}).status_code in (403, 404)


def test_viewers_and_bad_names_create_nothing(app):
    assert Person(app, "ap-viewer").post("/api/usecases", NEW).status_code == 403
    admin = Person(app, "ap-admin")
    assert admin.post("/api/usecases", {**NEW, "name": "Dental Letters"}).status_code == 422
    assert admin.post("/api/usecases", {**NEW, "name": CASE}).status_code == 409


def test_a_creation_that_failed_half_way_can_be_repeated():
    index, table = _index()
    index._source = Source()

    def broken(_):
        raise RuntimeError("store down")

    settings = {"variables": [], "output_fields": [], "decision_field": None}
    with pytest.raises(RuntimeError):
        index.create("dental_letters", "", ORG, broken, settings)
    assert table.rows == []
    assert index.create("dental_letters", "", ORG, lambda _: None, settings).managed and len(table.rows) == 1
    with pytest.raises(UseCaseNameTaken):
        index.create("dental_letters", "", ORG, lambda _: None, settings)


@pytest.mark.parametrize("kept", ["scorers", "datasets", "prompts"])
def test_a_use_case_with_its_own_work_stays_in_its_organization(kept):
    index, table = _index()
    index.assign("4", "group-benefits", lambda *_: None)
    setattr(table, kept, [{"id": "dental_pilot/one"}])
    for move in (lambda: index.assign("4", ORG, lambda *_: None), lambda: index.unassign("4", lambda *_: None)):
        with pytest.raises(UseCaseHasScorers):
            move()
    assert index.managed()[0].org_id == "group-benefits"


def test_revision_0014_adds_the_check_columns():
    full = SchemaMigrator(PlatformNames("workspace", "dev_"), LOG).offline_sql(target="0014_scorer_review")
    for column in ("check_status", "check_summary", "check_model", "checked_at", "decision_note"):
        assert f"scorer_version ADD COLUMNS ({column} " in full


def test_a_scorer_is_tried_on_the_records_of_its_use_case(app):
    app.state.services.playgrounds.known_records = lambda name, owns=None: [
        {"inputs": {}, "expectations": {"expected_fields": {"reply_draft": text}}, "tags": {"case_id": case}}
        for case, text in (("A", "We pay $500."), ("B", "Please send the form."))
    ]
    dev = Person(app, "ap-developer")
    found = dev.post(f"{BASE}/trial", {"content": RUBRIC}).json()
    assert (found["level"], found["tried"], found["passed"], found["failures"][0]["case_id"]) == ("warn", 2, 1, "A")
    assert dev.get(BASE).json()["custom"] == []  # nothing is saved
    assert Person(app, "ap-viewer").post(f"{BASE}/trial", {"content": RUBRIC}).status_code == 403
    assert Person(app, "gb-admin").post(f"{BASE}/trial", {"content": RUBRIC}).status_code in (403, 404)


# ------------------------------------------- a retired use case tells only those who may change it (X-85)
def test_the_retired_answer_comes_after_the_access_check(app):
    gb = Person(app, "gb-admin")
    gb.post("/api/usecases", NEW)
    assert gb.post("/api/usecases/dental_letters/retire", {}).status_code == 200
    path, body = "/api/usecases/dental_letters/settings", {"variables": [], "output_fields": ["b"]}
    assert TestClient(app).post(path, json=body).status_code == 401  # not signed in: nothing about the use case
    for persona in ("ap-developer", "ap-admin"):  # may not change use cases; another organization's admin
        refused = Person(app, persona).post(path, body)
        assert refused.status_code in (403, 404) and "retired" not in refused.text
    assert gb.client.post(path, json=body).status_code == 403  # no page token
    assert "is retired" in gb.post(path, body).json()["detail"]


def test_the_retired_check_does_not_hold_up_the_other_requests(app):
    import asyncio

    on_the_loop = []

    def is_retired(name):
        try:
            asyncio.get_running_loop()
            on_the_loop.append(True)
        except RuntimeError:  # a worker thread: free to block
            on_the_loop.append(False)
        return False

    gb = Person(app, "gb-admin")
    gb.post("/api/usecases", NEW)
    app.state.index.is_retired = is_retired
    gb.post("/api/usecases/dental_letters/settings", {"output_fields": ["b"]})
    assert on_the_loop and not any(on_the_loop)
