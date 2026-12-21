"""US2 (ADR-030): a use case is an MLflow experiment; who sees and assigns the others."""

import logging
from types import SimpleNamespace

import pytest
from mlflow.exceptions import MlflowException
from test_access_enforcement import Person, _app

from lighthouse_poc import tracking
from lighthouse_poc.config import load_profile
from lighthouse_poc.platform.migrations import SchemaMigrator
from lighthouse_poc.platform.naming import PlatformNames
from lighthouse_poc.platform.use_cases import (
    Experiment,
    ExperimentNotAssignable,
    ExperimentNotFound,
    UseCaseExperiments,
    slug_for,
)

LOG = logging.getLogger("test_use_cases")
SHARED = "/lh"
FOUND = [
    Experiment("1", SHARED, {}),
    Experiment("2", "/lh-intake_triage", {}),
    Experiment("3", "gateway/x", {"mlflow.experiment.isGateway": "true"}),
    Experiment("4", "/Users/someone@example.com/Dental Pilot", {}),
    Experiment("5", "my_first_experiment", {}),
]


class Table:
    """The use_case table and its named queries."""

    def __init__(self):
        self.rows, self.scorers, self.datasets, self.prompts = [], [], [], []

    def linked_use_cases(self):
        return lambda: [dict(r) for r in self.rows if r.get("experiment_id")]

    def scorers_of_use_case(self, use_case_id):
        return lambda: self.scorers

    def datasets_of_use_case(self, use_case_id):
        return lambda: self.datasets

    def prompts_of_use_case(self, use_case_id):
        return lambda: self.prompts

    def use_case_ids(self):
        return lambda: [{"use_case_id": r["use_case_id"]} for r in self.rows]

    def insert_row(self, table, row):
        return lambda: self.rows.append(dict(row))

    def update_use_case(self, use_case_id, changes, only_if=None):  # SCD2 in the real table: one current row here
        return [lambda: next(r for r in self.rows if r["use_case_id"] == use_case_id).update(changes)]

    def use_case_states(self):
        return lambda: [dict(r, status=r.get("status") or "active") for r in self.rows]


def _index(found=FOUND):
    table, run = Table(), lambda statement: statement()
    index = UseCaseExperiments(
        SimpleNamespace(list=lambda limit: list(found)),
        run,
        run,
        lambda: table,
        SHARED,
        lambda: {"intake_triage": "/lh-intake_triage", "dental_triage": "/lh-dental_triage"},
        LOG,
    )
    return index, table


def _use_case_app(mode="enforce"):
    """The app with the index above in place of MLflow and the platform tables."""
    app, runtime, _ = _app(mode, experiments=_index()[0])
    return app, runtime


# ------------------------------------------------------------------- index
def test_experiments_are_spec_system_or_external():
    index, _ = _index()
    assert {e.experiment_id: e.kind for e in index.all()} == {
        "1": "system",
        "2": "spec",
        "3": "system",
        "4": "external",
        "5": "external",
    }
    assert index.managed() == [] and index.spec_ids() == {"intake_triage": "2"}  # dental: not evaluated yet


def test_assign_makes_a_use_case_and_unassign_keeps_the_label():
    index, table = _index()
    moves = []
    index.set_label("4", "  Dental pilot ")
    assert index.managed() == [] and index.get("4").label == "Dental pilot"  # a label alone changes nothing else
    done = index.assign("4", "group-benefits", lambda *a: moves.append(a))
    assert (done.use_case_id, done.managed, done.org_id) == ("dental_pilot", True, "group-benefits")
    assert [e.experiment_id for e in index.managed()] == ["4"] and len(table.rows) == 1
    index.unassign("4", lambda *a: moves.append(a))
    assert index.get("4").label == "Dental pilot" and index.managed() == []
    assert moves == [("dental_pilot", "group-benefits"), ("dental_pilot", "agenticplatform")]


def test_retire_records_a_made_use_case_and_a_spec_one_in_the_table():
    index, table = _index()
    index.assign("4", "group-benefits", lambda *a: None)
    index.retire("dental_pilot", "p-admin")
    index.retire("intake_triage", "p-admin")  # config/evals: gets its first row, retired
    states = index.states()
    assert states["dental_pilot"]["status"] == "retired" and states["dental_pilot"]["retired_by"] == "p-admin"
    assert states["intake_triage"]["status"] == "retired" and index.is_retired("intake_triage")
    spec_row = next(r for r in table.rows if r["use_case_id"] == "intake_triage")
    assert spec_row["managed"] is False and spec_row["is_active"] is False and spec_row["experiment_id"] == "2"
    assert not index.is_retired("dental_triage") and "intake_triage" in index.all_names()


def test_nothing_is_written_when_the_organization_cannot_be_recorded():
    index, table = _index()

    def broken(*_):
        raise RuntimeError("store down")

    with pytest.raises(RuntimeError):
        index.assign("4", "group-benefits", broken)
    assert table.rows == []


@pytest.mark.parametrize("experiment_id", ["1", "2", "3"])
def test_system_and_spec_experiments_cannot_be_changed(experiment_id):
    index, _ = _index()
    with pytest.raises(ExperimentNotAssignable):
        index.assign(experiment_id, "group-benefits", lambda *_: None)
    with pytest.raises(ExperimentNotFound):
        index.get("99")


def test_slugs_are_safe_and_unique():
    assert slug_for("/Users/a.b@example.com/My Pilot (v2)", "7", []) == "my_pilot_v2"
    assert slug_for("/x/intake triage", "7", ["intake_triage"]) == "intake_triage_7"
    assert slug_for("/x/---", "7", []) == "experiment"


# ------------------------------------------------------------- who may do it
def test_only_superadmins_and_agenticplatform_admins_see_experiments():
    app, _ = _use_case_app()
    for persona in ("platform-admin", "ap-admin"):
        person = Person(app, persona)
        assert person.get("/api/experiments").json()["total"] == 5
        assert person.get("/api/usecases").json()["can_assign"] is True
    for persona in ("ap-developer", "ap-reviewer", "ap-viewer", "auditor", "gb-admin"):
        person = Person(app, persona)
        assert person.get("/api/experiments").status_code == 403, persona
        assert person.get("/api/usecases").json()["can_assign"] is False
        assert person.post("/api/experiments/4/assign", {"org_id": "agenticplatform"}).status_code == 403


def test_an_assigned_experiment_is_a_use_case_of_that_org_only():
    app, runtime = _use_case_app()
    root = Person(app, "platform-admin")
    assert root.post("/api/experiments/4/assign", {"org_id": "group-benefits"}).status_code == 200
    names = lambda p: [e["use_case_id"] for e in p.get("/api/usecases").json()["managed"]]
    assert names(Person(app, "gb-admin")) == ["dental_pilot"]
    ap = Person(app, "ap-admin")
    assert names(ap) == [] and names(Person(app, "ap-viewer")) == []
    # given away: an Platform Team admin no longer sees it and cannot take it back; the platform team can
    assert "4" not in [e["experiment_id"] for e in ap.get("/api/experiments?limit=100").json()["experiments"]]
    assert ap.post("/api/experiments/4/unassign", {}).status_code == 404
    assert root.post("/api/experiments/4/unassign", {}).status_code == 200
    assert names(Person(app, "gb-admin")) == []
    assert [e["reason"] for e in runtime.store.events if e["target_type"] == "experiment"] == [
        "assign=group-benefits",
        "unassign",
    ]


def test_list_searches_and_pages_on_the_server():
    app, _ = _use_case_app()
    root = Person(app, "platform-admin")
    root.post("/api/experiments/5/label", {"label": "Sandbox"})
    found = root.get("/api/experiments?q=SANDBOX").json()
    assert (found["total"], found["experiments"][0]["experiment_id"]) == (1, "5")
    page = root.get("/api/experiments?limit=2&offset=4").json()
    assert page["total"] == 5 and len(page["experiments"]) == 1
    assert {o["org_id"] for o in page["orgs"]} >= {"agenticplatform", "group-benefits"}


def test_refusals_are_polite_notices():
    app, runtime = _use_case_app()
    root = Person(app, "platform-admin")
    assert (
        root.post("/api/experiments/1/assign", {"org_id": "group-benefits"}).json()["detail"]["code"]
        == "experiment_not_assignable"
    )
    assert root.post("/api/experiments/99/label", {"label": "x"}).json()["detail"]["code"] == "experiment_not_found"
    assert root.post("/api/experiments/4/assign", {"org_id": "no-such-org"}).status_code == 404
    runtime.store.set_org_status("group-benefits", "suspended")
    assert root.post("/api/experiments/4/assign", {"org_id": "group-benefits"}).status_code == 400


def test_use_cases_still_list_when_mlflow_is_down():
    def down(limit):
        raise ConnectionError("refused")

    index, _ = _index()
    index._source = SimpleNamespace(list=down)
    app, _, _ = _app("enforce", experiments=index)
    body = Person(app, "ap-viewer").get("/api/usecases").json()
    assert len(body["use_cases"]) == 3 and body["managed"] == [] and body["notice"]["title"]


# ------------------------------------------------------------------ routing
def test_evaluations_go_to_the_use_cases_experiment(monkeypatch):
    used = []
    monkeypatch.setattr(tracking, "activate_experiment", lambda p, logger, name=None: used.append(name or p.experiment))
    local = load_profile("local", env={})
    tracking.activate_use_case_experiment(local, LOG, "claim_intake_triage")
    tracking.activate_use_case_experiment(local, LOG, "claim_intake_triage", "/mine")
    shared = load_profile("local", env={"LIGHTHOUSE_EXPERIMENT_PER_USE_CASE": "false"})
    tracking.activate_use_case_experiment(shared, LOG, "claim_intake_triage")
    assert used == ["/lighthouse-claim-settlement-poc-claim_intake_triage", "/mine", "/lighthouse-claim-settlement-poc"]


def test_databricks_keeps_one_shared_experiment_until_tested_there():
    env = {
        "DATABRICKS_HOST": "https://example.invalid",
        "UNITY_GATEWAY_SMALL_MODEL": "a",
        "UNITY_GATEWAY_MEDIUM_MODEL": "b",
        "UNITY_GATEWAY_JUDGE_MODEL": "c",
    }
    for name in ("databricks", "databricks-serving"):
        assert load_profile(name, env=env).experiment_per_use_case is False


def test_an_experiment_that_cannot_be_created_falls_back_to_the_shared_one(monkeypatch):
    used = []

    def activate(profile, logger, name=None):
        if name:
            raise MlflowException("no permission in this folder")
        used.append(profile.experiment)

    monkeypatch.setattr(tracking, "activate_experiment", activate)
    tracking.activate_use_case_experiment(load_profile("local", env={}), LOG, "claim_intake_triage")
    assert used == ["/lighthouse-claim-settlement-poc"]


# ---------------------------------------------------------------- migration
def test_revision_0012_adds_the_experiment_columns():
    full = SchemaMigrator(PlatformNames("workspace", "dev_"), LOG).offline_sql(target="0012_use_case_experiment")
    for column in ("experiment_id", "managed", "label", "variables", "output_fields", "gate_settings"):
        assert f"use_case ADD COLUMNS ({column} " in full


def test_linked_experiments_never_enter_a_seed_pack():
    from lighthouse_poc.platform.seed_pack import CORE_TABLES

    assert next(t for t in CORE_TABLES if t.name == "use_case").local_when == "experiment_id"
