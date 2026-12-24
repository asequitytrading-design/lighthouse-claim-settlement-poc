"""Prompts of use cases made in the app (X-16): offered, checked, tested and kept in their organization."""

from types import SimpleNamespace

import pytest
from test_access_enforcement import Person, _app
from test_api_registry import Model, Store, _client

from job_harness import playground
from test_use_cases import _index

from lighthouse_poc.platform.dialect import PostgresDialect
from lighthouse_poc.platform.eval_configs import EvalConfigs
from lighthouse_poc.platform.queries import PlatformQueries
from lighthouse_poc.platform.use_cases import CREATED_TAG, Experiment

NAME = "dental_letters"
FULL = f"workspace.dev_alex_lighthouse.{NAME}"
SETTINGS = {"variables": ["letter"], "output_fields": ["summary", "decision"], "decision_field": "decision"}
TEMPLATE = "Return JSON with summary and decision.\n{{letter}}"


class Datasets:
    def __init__(self, sets=(), records=()):
        self.sets, self.found = list(sets), list(records)

    def list(self, use_cases, strict=False):
        return [d for d in self.sets if d["use_case"] in use_cases]

    def records(self, name):
        return self.found

    def golden_name(self, use_case):
        return f"{use_case}_golden"

    def golden_status(self, use_case):
        return {"name": None, "exists": False, "adopted": False}


def _experiments():
    index, _ = _index()
    index._source.create = lambda name, tags: "77"
    made = index._source.list
    index._source.list = lambda limit: made(limit) + [Experiment("77", f"/lh-{NAME}", {CREATED_TAG: NAME})]
    return index


def _app_client(settings=SETTINGS, datasets=None):
    client, *_ = _client(Store())
    services = client.services
    index = _experiments()
    index.create(NAME, "Dental letters", "agenticplatform", lambda _: None, settings)
    services._experiments, services.catalog._datasets_service = index, datasets or Datasets()
    services._eval_configs = EvalConfigs(None, None, None, index, None, None, {}, "judge", services.logger)
    return client, services


def _body(template=TEMPLATE, use_case=NAME):
    return {"use_case": use_case, "template": template, "change_note": "First version"}


def test_an_app_use_case_is_offered_with_its_inputs_outputs_and_gates():
    client, _ = _app_client()
    listing = client.get("/api/prompts/usecases").json()
    offered = {u["name"]: u for u in listing["use_cases"]}
    assert listing["notice"] is None and {"claim_intake_triage", NAME} <= set(offered)
    mine = offered[NAME]
    assert (mine["label"], mine["prompt_name"], mine["registered"], mine["name_taken"]) == (
        "Dental letters",
        FULL,
        False,
        False,
    )
    assert mine["input_variables"] == ["letter"] and mine["output_fields"] == ["summary", "decision"]
    assert (
        mine["gates"] == ["json_object", "required_fields", "non_decision_boundary"]
        and mine["decision_field"] == "decision"
    )


def test_create_then_add_a_version_with_the_inputs_checked_each_time():
    client, services = _app_client()
    services.registry_service.client.search_prompts = lambda **_: [SimpleNamespace(name=FULL)]
    bad = client.post("/api/prompts", json=_body("Hi {{nope}}"))
    assert bad.status_code == 400 and "nope" in bad.json()["detail"] and "letter" in bad.json()["detail"]
    created = client.post("/api/prompts", json=_body()).json()
    assert created["name"] == FULL and created["version"] == "1"
    assert client.post("/api/prompts", json=_body(TEMPLATE + " ")).status_code == 400  # it has one now
    version = {"template": "Hi {{nope}}", "change_note": "Second version"}
    assert client.post(f"/api/prompts/{FULL}/versions", json=version).status_code == 400
    assert (
        client.post(f"/api/prompts/{FULL}/versions", json={**version, "template": TEMPLATE + " Be brief."}).status_code
        == 200
    )
    mine = next(u for u in client.get("/api/prompts/usecases").json()["use_cases"] if u["name"] == NAME)
    assert mine["registered"] and mine["versions"] == 2


def test_without_declared_inputs_any_variable_is_accepted():
    client, _ = _app_client({"variables": [], "output_fields": [], "decision_field": None})
    assert client.post("/api/prompts", json=_body("Summarise {{anything}} as JSON")).status_code == 200


def test_playground_uses_the_saved_records_and_the_use_cases_gates():
    record = {"inputs": {"letter": "Crown on tooth 12"}, "expectations": {}, "tags": {"case_id": "DL-1"}}
    client, _ = _app_client(datasets=Datasets([{"name": f"{NAME}_golden", "use_case": NAME, "golden": True}], [record]))
    client.post("/api/prompts", json=_body())
    cases = client.get(f"/api/playground/cases?prompt_name={FULL}").json()["cases"]
    assert [(c["case_id"], c["inputs"]) for c in cases] == [("DL-1", record["inputs"])]
    run = playground(
        client, "/api/playground/run", {"model": "small", "prompt_name": FULL, "version": "1", "case_id": "DL-1"}
    )
    assert "Crown on tooth 12" in Model.last[0]["content"]
    assert [g["name"] for g in run["results"][0]["validation"]["gates"]] == [
        "json_object",
        "required_fields",
        "non_decision_boundary",
    ]


def test_playground_offers_no_claim_files_when_nothing_is_saved():
    client, _ = _app_client()
    client.post("/api/prompts", json=_body())
    assert client.get(f"/api/playground/cases?prompt_name={FULL}").json()["cases"] == []


def test_run_evaluation_points_to_the_configurations():
    client, _ = _app_client()
    spec = client.get(f"/api/evals/options?prompt_name={FULL}").json()["spec"]
    assert spec["available"] is False and spec["configurations"] == NAME
    assert "configurations" not in client.get("/api/evals/options?prompt_name=workspace.x.other").json()["spec"]


def test_use_cases_of_the_specs_are_offered_when_the_tables_cannot_be_read():
    client, services = _app_client()

    def broken():
        raise RuntimeError("connection refused")

    services._experiments = SimpleNamespace(in_app=broken)
    listing = client.get("/api/prompts/usecases").json()
    assert [u["name"] for u in listing["use_cases"]] and NAME not in [u["name"] for u in listing["use_cases"]]
    assert listing["notice"]["reference"]
    template = "Classify {{claimant_message}} as JSON with request_type"
    assert client.post("/api/prompts", json=_body(template, "claim_intake_triage")).status_code == 200


# ----------------------------------------------------------- organizations
def _two_orgs():
    index = _experiments()
    app, runtime, registry = _app(experiments=index)
    index.create(
        NAME, "", "group-benefits", lambda n: runtime.store.assign_resource("usecase", n, "group-benefits"), SETTINGS
    )
    services = app.state.services
    specs = services.catalog.use_cases()
    services.catalog.use_cases = lambda: [
        {**u, "prompt_name": f"lh.claims.{u['name']}", "hard_gates": [], "prompt": {"registered": False, "versions": 0}}
        for u in specs
    ]
    return app, runtime, registry


def _offered(person):
    return {u["name"]: u for u in person.get("/api/prompts/usecases").json()["use_cases"]}


def test_only_the_use_cases_organization_creates_its_prompt():
    app, runtime, _ = _two_orgs()
    ap, gb = Person(app, "ap-developer"), Person(app, "gb-admin", org="group-benefits")
    assert NAME in _offered(gb) and NAME not in _offered(ap)
    assert ap.post("/api/prompts", _body()).status_code == 400
    assert (
        gb.post("/api/prompts", {**_body("x {{case}}"), "use_case": "intake_triage"}).status_code == 400
    )  # Platform Team's
    assert gb.post("/api/prompts", _body()).status_code == 200
    assert runtime.store.resource_map("prompt")[f"lh.claims.{NAME}"][0] == "group-benefits"


def test_a_name_another_organizations_prompt_has_is_shown_as_taken():
    app, _, registry = _two_orgs()
    registry.names.append(NAME)  # unassigned: Platform Team's
    mine = _offered(Person(app, "gb-admin", org="group-benefits"))[NAME]
    assert mine["registered"] and mine["name_taken"]


@pytest.mark.parametrize(
    "path", ["/api/playground/cases?prompt_name=", "/api/evals/options?prompt_name=", "/api/evals/check?prompt_name="]
)
def test_another_organizations_prompt_cannot_be_read_by_name(path):
    app, _, _ = _two_orgs()
    Person(app, "gb-admin", org="group-benefits").post("/api/prompts", _body())
    assert Person(app, "ap-developer").get(f"{path}lh.claims.{NAME}").status_code == 403


def test_another_organizations_prompt_cannot_be_run():
    app, _, _ = _two_orgs()
    Person(app, "gb-admin", org="group-benefits").post("/api/prompts", _body())
    run = {"model": "small", "prompt_name": f"lh.claims.{NAME}", "version": "1", "variables": {"letter": "x"}}
    assert Person(app, "ap-developer").post("/api/playground/run", run).status_code == 403


def test_the_prompt_query_finds_short_and_qualified_names():
    sql = PlatformQueries("c.obs", "c.mkt", PostgresDialect()).prompts_of_use_case(NAME)
    assert f"'{NAME}'" in sql and f"'%.{NAME}'" in sql and "resource_type = 'prompt'" in sql
