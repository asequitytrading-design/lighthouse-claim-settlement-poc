"""Saved cases in the Playground and for scorer trials follow the organization of their dataset (X-126)."""

import pytest
from test_access_enforcement import Person, _app, give
from test_app_use_case_prompts import FULL, NAME, SETTINGS, _experiments

from lighthouse_poc.platform.eval_configs import EvalConfigs
from lighthouse_poc.prompts import ResolvedPrompt

AP, GB = "agenticplatform", "group-benefits"
GOLDEN, OURS = f"lh.sets.{NAME}_golden", f"lh.sets.{NAME}_ours"
CASES = f"/api/playground/cases?prompt_name={FULL}"


def _record(case_id, text):
    return {"inputs": {"letter": text}, "expectations": {}, "tags": {"case_id": case_id}}


class TwoSets:
    def __init__(self, *names):
        self.names = names

    def list(self, use_cases, strict=False):
        return [{"name": n, "use_case": NAME, "golden": n == GOLDEN} for n in self.names if NAME in use_cases]

    def records(self, name):
        return [_record("GOLD-1", "golden text")] if name == GOLDEN else [_record("OURS-1", "our text")]

    def golden_name(self, use_case):
        return GOLDEN

    def golden_status(self, use_case):
        return {"name": GOLDEN, "exists": True, "adopted": True, "version": "v1", "records": 1}


def _world(*names, golden_org=GB, mode="enforce"):
    """A use case made in the app, whose golden set is recorded for ``golden_org``."""
    app, runtime, registry = _app(mode=mode)
    services = app.state.services
    index = _experiments()
    index.create(NAME, "Dental letters", AP, lambda _: None, SETTINGS)
    services._experiments, services.catalog._datasets_service = index, TwoSets(*(names or (GOLDEN,)))
    services._eval_configs = EvalConfigs(None, None, None, index, None, None, {}, "judge", services.logger)
    prompt = ResolvedPrompt(FULL, "1", "{{letter}}", "registry", "@champion")
    registry.published_template = lambda name: ("1", prompt)
    runtime.store.assign_resource("dataset", GOLDEN, golden_org)
    person = Person(app, "ap-developer", raise_server_exceptions=False)
    give(runtime, FULL, person)
    return app, services, person


def _ids(person):
    response = person.get(CASES)
    assert response.status_code == 200, response.text
    return [c["case_id"] for c in response.json()["cases"]]


def test_another_organizations_golden_set_gives_no_playground_cases():
    _, _, person = _world()
    assert _ids(person) == []


def test_the_organizations_own_dataset_is_used_instead():
    _, _, person = _world(GOLDEN, OURS)
    assert _ids(person) == ["OURS-1"]


@pytest.mark.parametrize("golden_org, mode", [(AP, "enforce"), (GB, "off"), (GB, "audit")])
def test_own_golden_set_and_unenforced_access_are_as_before(golden_org, mode):
    _, _, person = _world(golden_org=golden_org, mode=mode)
    assert _ids(person) == ["GOLD-1"]


def _run(person):
    return person.post("/api/playground/run", {"model": "small", "prompt_name": FULL, "case_id": "GOLD-1"})


def test_a_run_cannot_name_a_case_of_another_organizations_set():
    _, _, own = _world(golden_org=AP)
    assert _run(own).status_code == 202  # the same request works on the organization's own set
    _, _, person = _world()
    refused = _run(person)
    assert refused.status_code == 400 and "unknown case GOLD-1" in refused.text


def test_nothing_that_reads_saved_records_sees_them():
    _, services, _ = _world()
    owns = lambda name: name != GOLDEN
    assert services.playgrounds.known_records(NAME, owns) == []
    assert services.studio.example_records(NAME, owns) == []
    assert services.playgrounds.known_records(NAME)[0]["tags"]["case_id"] == "GOLD-1"
