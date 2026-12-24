"""The Scorers page (X-27): every scorer of the organization with its latest pass rate."""

from types import SimpleNamespace

from lighthouse_poc.api.scorer_library import scorer_rows
from test_access_enforcement import Person
from test_scorer_review import _app, _index

SPEC = {
    "name": "member_questions",
    "hard_gates": [{"name": "json_object"}],
    "rubric": [{"name": "no_amount"}],
    "judges": {"safety": True},
}
IN_APP = {"name": "dental_pilot", "label": "Dental pilot", "output_fields": ["reply"], "decision_field": None}
CUSTOM = {
    "use_case_id": "dental_pilot",
    "kind": "rubric",
    "name": "no_amount",
    "latest_status": "draft",
    "latest_version": 2,
    "approved_version": 1,
    "owner_principal_id": "p1",
}


def _result(use_case, kind, criterion, rate):
    return {
        "use_case": use_case,
        "kind": kind,
        "criterion": criterion,
        "run_id": "r1",
        "finished_at": None,
        "cases": 4,
        "pass_rate": rate,
    }


def test_each_scorer_has_its_own_use_cases_result():
    rows = scorer_rows([SPEC], [IN_APP], [CUSTOM], [_result("member_questions", "rubric", "no_amount", 0.5)], "p1")
    mine = rows[0]
    assert (mine["source"], mine["status"], mine["approved_version"], mine["own"], mine["pass_rate"]) == (
        "custom",
        "draft",
        1,
        True,
        None,
    )
    configured = next(r for r in rows if r["source"] == "configured" and r["name"] == "no_amount")
    assert (configured["pass_rate"], configured["run_id"], configured["own"]) == (0.5, "r1", False)
    assert {r["name"] for r in rows if r["source"] == "built_in"} == {
        "json_object",
        "required_fields",
        "non_decision_boundary",
        "safety",
    }


def test_a_scorer_of_a_use_case_one_cannot_see_is_left_out():
    assert scorer_rows([SPEC], [], [CUSTOM], []) == scorer_rows([SPEC], [], [], [])


def _library_app(rates=lambda names: []):
    index, _ = _index()
    index.assign("4", "agenticplatform", lambda *_: None)  # use case dental_pilot
    review = SimpleNamespace(repository=SimpleNamespace(list=lambda org: [CUSTOM] if org == "agenticplatform" else []))
    app, runtime, _ = _app("enforce", experiments=index, scorer_review=review)
    app.state.services.catalog.use_cases = lambda: [SPEC]
    app.state.services.catalog.scorer_pass_rates = rates
    return app, runtime


def test_the_page_shows_the_active_organization_only():
    app, runtime = _library_app()
    page = Person(app, "ap-viewer").get("/api/scorer-library").json()
    assert {s["use_case"] for s in page["scorers"]} == {"dental_pilot", "member_questions"} and page["notice"] is None
    assert [u["name"] for u in page["use_cases"]] == ["dental_pilot", "member_questions"]
    assert Person(app, "gb-admin").get("/api/scorer-library").json()["scorers"] == []


def test_when_results_cannot_be_read_the_scorers_stay_and_the_page_says_so():
    def broken(names):
        raise RuntimeError("no database")

    app, _ = _library_app(broken)
    page = Person(app, "ap-developer").get("/api/scorer-library").json()
    assert page["scorers"] and page["notice"]["message"] and "no database" not in str(page["notice"])
