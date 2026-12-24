"""The Run evaluation options follow the organization and sharing rules of the prompt and dataset lists (X-125)."""

from dataclasses import replace

import pytest
from test_access_enforcement import Person, _app, give
from test_app_use_case_prompts import Datasets

AP, GB = "agenticplatform", "group-benefits"
USE_CASE = "claim_intake_triage"
PROMPT = f"lh.claims.{USE_CASE}"
OPTIONS = "/api/evals/options"
NAMED = f"{OPTIONS}?prompt_name={PROMPT}"
SCHEMA = "lh.claims"


class Golden(Datasets):
    def golden_status(self, use_case):
        return {"name": f"{SCHEMA}.{use_case}_golden", "exists": True, "adopted": True, "version": "v3", "records": 12}


def _dataset(suffix):
    short = f"{USE_CASE}_{suffix}"
    return {"name": f"{SCHEMA}.{short}", "short_name": short, "use_case": USE_CASE, "golden": suffix == "golden"}


def _world(**access):
    app, runtime, _ = _app(**access)
    services = app.state.services
    services.profile = replace(services.profile, prompt_name=PROMPT)  # the prompt answered for when none is named
    services.catalog._datasets_service = Golden([_dataset("golden"), _dataset("ours"), _dataset("theirs")])
    return app, runtime


def _owned(app, runtime):
    owner = Person(app, "ap-developer")
    give(runtime, PROMPT, owner)
    runtime.store.assign_resource("dataset", f"{SCHEMA}.{USE_CASE}_theirs", GB)
    return owner


@pytest.mark.parametrize("path", [OPTIONS, NAMED])
@pytest.mark.parametrize("persona, org", [("gb-admin", GB), ("gb-developer", GB), ("ap-viewer", AP)])
def test_without_the_prompt_there_are_no_options(path, persona, org):
    app, runtime = _world()
    _owned(app, runtime)
    refused = Person(app, persona, org=org).get(path)
    assert refused.status_code == 403
    assert "_ours" not in refused.text and "_golden" not in refused.text


@pytest.mark.parametrize("path", [OPTIONS, NAMED])
def test_the_owner_gets_the_datasets_of_the_active_organization(path):
    app, runtime = _world()
    options = _owned(app, runtime).get(path).json()
    assert options["prompt_name"] == PROMPT
    assert [d["short_name"] for d in options["datasets"]] == [f"{USE_CASE}_ours"]
    assert options["spec"]["golden"]["version"] == "v3"


def test_another_organizations_golden_set_is_not_described():
    app, runtime = _world()
    owner = _owned(app, runtime)
    runtime.store.assign_resource("dataset", f"{SCHEMA}.{USE_CASE}_golden", GB)
    spec = owner.get(NAMED).json()["spec"]
    assert "golden" not in spec and spec["golden_unavailable"] is True


def test_with_access_control_off_everything_is_offered():
    app, runtime = _world(mode="off")
    runtime.store.assign_resource("dataset", f"{SCHEMA}.{USE_CASE}_theirs", GB)
    for path in (OPTIONS, NAMED):
        options = Person(app, "ap-viewer").get(path).json()
        assert len(options["datasets"]) == 2 and options["spec"]["golden"]["version"] == "v3"
