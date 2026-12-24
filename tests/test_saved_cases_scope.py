"""Saved cases in the Playground and for scorer trials follow the organization of their dataset (X-126)."""

import pytest
from job_harness import Worker
from test_access_enforcement import Person, _app, give
from test_api_registry import Model
from test_app_use_case_prompts import FULL, NAME, SETTINGS, _experiments
from test_scorer_review import RUBRIC, _review

from lighthouse_poc import playground_jobs
from lighthouse_poc.platform.eval_configs import EvalConfigs
from lighthouse_poc.prompts import ResolvedPrompt

AP, GB = "agenticplatform", "group-benefits"
GOLDEN, OURS = f"lh.sets.{NAME}_golden", f"lh.sets.{NAME}_ours"
CASES = f"/api/playground/cases?prompt_name={FULL}"


def _record(case_id, text):
    return {"inputs": {"letter": text}, "expectations": {}, "tags": {"case_id": case_id}}


class TwoSets:
    def __init__(self, *names):
        self.names, self.read, self.created = names, [], []

    def list(self, use_cases, strict=False):
        return [{"name": n, "use_case": NAME, "golden": n == GOLDEN} for n in self.names if NAME in use_cases]

    def create(self, use_case, suffix, records, variables, user, note=None):
        self.created.append(records)
        return {"name": f"{use_case}_{suffix}"}

    def records(self, name):
        self.read.append(name)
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
    assert services.playgrounds.known_records(NAME, owns=owns) == []
    assert services.studio.example_records(NAME, owns=owns) == []
    assert services.playgrounds.known_records(NAME, owns=None)[0]["tags"]["case_id"] == "GOLD-1"


# ------------------------------------------------------------- every route that reads saved records passes the filter
URL = f"/api/usecases/{NAME}"
CLONE = {"version": "1", "name": "my_letters", "label": "My letters", "copy_records": True}


def _ok(response, status=200):
    assert response.status_code == status, response.text


ROUTES = {
    "playground cases": lambda p: _ok(p.get(CASES)),
    "dataset template": lambda p: _ok(p.get(f"{URL}/dataset-template?format=jsonl")),
    "clone options": lambda p: _ok(p.get(f"/api/prompts/{FULL}/clone")),
    "clone": lambda p: _ok(p.post(f"/api/prompts/{FULL}/clone", CLONE)),
    "scorer trial": lambda p: _ok(p.post(f"{URL}/scorers/trial", {"content": RUBRIC}), 202),
    "studio page": lambda p: _ok(p.get(f"{URL}/studio")),
    "scorer draft": lambda p: _ok(p.post(f"{URL}/studio/scorers", {"request": "no amounts", "kind": "judge"}), 202),
}


def _full_world(tmp_path, golden_org):
    """``_world`` with what the studio, scorer and clone routes need as well."""
    app, services, person = _world(golden_org=golden_org)
    services._scorer_review = _review(tmp_path)
    registry = services.registry_service
    registry.champion = lambda name: "1"
    registry.versions = lambda name: [
        {"version": "1", "status": "approved", "template": "{{letter}}", "is_chat": False}
    ]
    registry.prompt_exists = lambda name: name == FULL
    registry.create_prompt = lambda *a, **k: {"name": a[0], "version": "1"}
    services.experiments._source.create = lambda name, tags: "88"
    return app, services, person


@pytest.mark.parametrize("golden_org, read", [(AP, True), (GB, False)])
@pytest.mark.parametrize("route", ROUTES)
def test_routes_read_only_the_organizations_own_records(tmp_path, route, golden_org, read):
    _, services, person = _full_world(tmp_path, golden_org)
    datasets = services.catalog.datasets_service
    ROUTES[route](person)
    assert (GOLDEN in datasets.read) is read
    assert any("golden text" in str(copied) for copied in datasets.created) is (read and route == "clone")


def test_a_reopened_run_gets_no_case_from_another_organizations_set(monkeypatch):
    _, services, person = _world(golden_org=AP)
    monkeypatch.setattr(playground_jobs, "chat_model", lambda profile, key, logger: services._model(key))
    services._model_factory = lambda key: Model(key)
    with Worker(services) as worker:
        started = _run(person)
        assert started.status_code == 202, started.text
        worker.wait(started.json()["job_id"])
    seen, check = [], services.playgrounds._gate_check
    monkeypatch.setattr(
        services.playgrounds, "_gate_check", lambda spec, case, output: seen.append(case) or check(spec, case, output)
    )
    history = f"/api/playground/history/{started.json()['job_id']}"
    _ok(person.get(history))
    assert [c["case_id"] for c in seen] == ["GOLD-1"]
    seen.clear()
    services.access_runtime.store.move_resource("dataset", GOLDEN, GB)
    services.catalog.datasets_service.read.clear()
    _ok(person.get(history))
    assert seen == [None] and services.catalog.datasets_service.read == []
