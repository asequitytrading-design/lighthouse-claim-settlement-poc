"""What a use case's experiment shows in MLflow (X-20): prompt link, golden set, judges, list of checks."""

import logging
from types import SimpleNamespace

import pytest

from lighthouse_poc.config import load_profile
from lighthouse_poc.experiment_assets import (
    DONE,
    NOTE_LIMIT,
    NOTE_MARK,
    NOTE_TAG,
    PROMPT_SCHEMA_TAG,
    SKIPPED,
    ExperimentAssets,
    judge_copies,
)
from lighthouse_poc.platform.experiment_view import _JUDGES, _TYPES, ExperimentView, description
from lighthouse_poc.rubric import CRITERIA, JUDGE_KINDS, load_spec

LOG = logging.getLogger("test")
KEY = "_mlflow_experiment_ids"
SCORER = """format: lighthouse.scorer/v1
name: plain_words
kind: rubric
description: The summary | avoids jargon
criterion: {type: regex_absent, pattern: "heretofore"}
"""


class Client:
    def __init__(self, prompts=None, note=None):
        self.prompts, self.notes = prompts or {}, {"7": {NOTE_TAG: note} if note else {}}

    def get_prompt(self, name):
        return SimpleNamespace(tags=self.prompts[name]) if name in self.prompts else None

    def set_prompt_tag(self, name, key, value):
        self.prompts[name][key] = value

    def get_experiment(self, experiment_id):
        return SimpleNamespace(tags=self.notes[experiment_id])

    def set_experiment_tag(self, experiment_id, key, value):
        self.notes[experiment_id][key] = value


class Experiments:
    def __init__(self, ids, shared=(), row=None):
        self.ids, self.shared, self.row = ids, shared, row

    def spec_names(self):
        return ["claim_intake_triage", "claim_settlement_review"]

    def experiment_id_of(self, use_case):
        return self.ids.get(use_case)

    def is_shared(self, experiment_id):
        return experiment_id in self.shared

    def use_case_row(self, use_case):
        return self.row


def view(client, experiments, approved=()):
    return ExperimentView(
        load_profile("local", env={}),
        LOG,
        experiments,
        lambda sql: list(approved),
        lambda: SimpleNamespace(approved_scorers_of_use_case=lambda use_case: use_case),
        lambda *key: SCORER,
        assets=ExperimentAssets(LOG, client),
    )


def test_a_registered_prompt_shows_in_the_experiment_of_its_use_case():
    client = Client({"claim_settlement_review": {KEY: ",0,70,"}})
    shown = view(client, Experiments({"claim_settlement_review": "7"}))
    assert shown.prompt_registered("claim_settlement_review").status == DONE
    assert client.prompts["claim_settlement_review"][KEY] == ",0,70,7,"  # 70 is not 7; other links stay
    assert shown.prompt_registered("claim_settlement_review").detail.endswith("is linked")
    assert client.prompts["claim_settlement_review"][KEY] == ",0,70,7,"


def test_the_prompt_link_never_stops_a_registration():
    class Broken(Experiments):
        def experiment_id_of(self, use_case):
            raise RuntimeError("database is away")

    assert view(Client(), Broken({})).prompt_registered("x").status == SKIPPED
    assert "no experiment yet" in view(Client(), Experiments({})).prompt_registered("x").detail
    assert "not registered" in view(Client(), Experiments({"x": "7"})).prompt_registered("x").detail


def test_the_description_lists_every_check():
    client = Client()
    approved = [{"org_id": "o", "name": "plain_words", "kind": "rubric", "version": 2}]
    assert (
        view(client, Experiments({"claim_settlement_review": "7"}), approved)
        .checks_changed("claim_settlement_review")
        .status
        == DONE
    )
    text, spec = client.notes["7"][NOTE_TAG], load_spec("claim_settlement_review")
    for name in [c.name for c in (*spec.hard_gates, *spec.rubric)] + [f"judge_{j}" for j in spec.judge_kinds()]:
        assert f"| {name} |" in text
    assert "| plain_words v2 | approved scorer, rubric | The summary \\| avoids jargon |" in text
    assert NOTE_MARK in text and "heretofore" not in text


def test_a_use_case_made_in_the_app_lists_the_built_in_checks():
    client = Client()
    view(
        client, Experiments({"pilot": "7"}, row={"output_fields": ["summary"], "decision_field": None})
    ).checks_changed("pilot")
    text = client.notes["7"][NOTE_TAG]
    assert all(f"| {n} |" in text for n in ("json_object", "required_fields", "non_decision_boundary", "judge_safety"))


def test_a_description_written_by_a_person_is_left_alone():
    client = Client(note="Our own notes")
    done = view(client, Experiments({"claim_settlement_review": "7"})).checks_changed("claim_settlement_review")
    assert done.status == SKIPPED and client.notes["7"][NOTE_TAG] == "Our own notes"


def test_a_shared_experiment_lists_every_use_case():
    client = Client({"claim_settlement_review": {}})
    done = view(client, Experiments({"claim_settlement_review": "7"}, shared=("7",))).refresh(
        "claim_settlement_review", lambda s: []
    )
    status = {r.name: r.status for r in done}
    assert (status["experiment_prompt"], status["experiment_note"], status["judge_registration"]) == (
        DONE,
        DONE,
        SKIPPED,
    )
    text = client.notes["7"][NOTE_TAG]
    assert (
        "**claim_intake_triage**: gates" in text and "**claim_settlement_review**: gates" in text and NOTE_MARK in text
    )


def test_the_description_fits_what_mlflow_accepts():
    many = [
        {"name": f"scorer_{i}", "kind": "rubric", "version": 1, "description": "long words " * 40} for i in range(40)
    ]
    text = description("uc", (), (), (), many)
    assert (
        len(text.encode()) <= NOTE_LIMIT
        and "40 in total" in text
        and "more | | listed in Nebula" in text
        and NOTE_MARK in text
    )


def test_on_databricks_the_experiment_names_the_prompt_schema():
    name = "cat.team.claim_settlement_review"
    client = Client({name: {}})
    assets = ExperimentAssets(LOG, client)
    assert assets.link_prompt_to_experiment(name, "7").status == DONE
    assert client.notes["7"][PROMPT_SCHEMA_TAG] == "cat.team" and client.prompts[name][KEY] == ",7,"
    client.notes["7"][PROMPT_SCHEMA_TAG] = "cat.other"  # chosen by a person: stays
    assert assets.link_prompt_to_experiment(name, "7").status == DONE
    assert client.notes["7"][PROMPT_SCHEMA_TAG] == "cat.other"


def test_a_judge_is_replaced_where_a_workspace_keeps_one_version(monkeypatch):
    import mlflow.genai.scorers as scorers

    calls = []

    class Judge:
        name = "judge_safety"

        def __init__(self, model, fail=False):
            self.model, self.fail = model, fail

        def model_dump(self):
            return {"name": self.name, "model": self.model}

        def register(self, name, experiment_id):
            calls.append("register")
            if self.fail and "delete" not in calls:
                raise RuntimeError("already registered")

    monkeypatch.setattr(scorers, "list_scorers", lambda experiment_id: [Judge("old")])
    monkeypatch.setattr(scorers, "delete_scorer", lambda **kw: calls.append("delete"))
    assert ExperimentAssets(LOG, Client()).register_judges("7", [Judge("new", fail=True)], "m").status == DONE
    assert calls == ["register", "delete", "register"]
    calls.clear()
    assert ExperimentAssets(LOG, Client()).register_judges("7", [Judge("old")], "m").status == DONE and calls == []


def test_an_experiment_is_found_under_either_workspace_path():
    from lighthouse_poc.platform.use_cases import Experiment, UseCaseExperiments

    source = SimpleNamespace(list=lambda limit: [Experiment("5", "/Shared/lh", {})])
    found = UseCaseExperiments(
        source, lambda sql: [], None, None, "/Workspace/Shared/lh", lambda: {"uc": "/Workspace/Shared/lh"}, LOG
    )
    assert found.experiment_id_of("uc") == "5" and found.is_shared("5")


def test_every_check_type_and_judge_has_words():
    assert set(_TYPES) == set(CRITERIA) and set(_JUDGES) == set(JUDGE_KINDS)


# ---------------------------------------------------------------- against a real MLflow store
@pytest.fixture
def tracking(tmp_path, monkeypatch):
    import mlflow

    before, registry = mlflow.get_tracking_uri(), mlflow.get_registry_uri()
    uri = f"sqlite:///{tmp_path}/mlflow.db"
    mlflow.set_tracking_uri(uri)
    mlflow.set_registry_uri(uri)
    yield mlflow.MlflowClient()
    mlflow.set_tracking_uri(before)
    mlflow.set_registry_uri(registry)


def test_judges_get_a_new_version_only_when_they_changed(tracking):
    from mlflow.genai.scorers import Guidelines, Safety
    from mlflow.genai.scorers.registry import list_scorer_versions

    experiment, assets = tracking.create_experiment("uc"), ExperimentAssets(LOG, tracking)
    judges = lambda rule: [
        Safety(name="judge_safety", model="openai:/m"),
        Guidelines(name="judge_guidelines", guidelines=[rule], model="openai:/m"),
    ]
    versions = lambda name: len(list_scorer_versions(name=name, experiment_id=experiment))
    assert assets.register_judges(experiment, judges("be short"), "openai:/m").status == DONE
    assert "up to date" in assets.register_judges(experiment, judges("be short"), "openai:/m").detail
    assert (versions("judge_safety"), versions("judge_guidelines")) == (1, 1)
    assert "judge_guidelines registered" in assets.register_judges(experiment, judges("be brief"), "openai:/m").detail
    assert (versions("judge_safety"), versions("judge_guidelines")) == (1, 2)


def test_the_order_of_a_judges_columns_is_no_change():
    from lighthouse_poc.experiment_assets import _same_judge

    judge = lambda *columns, model="m": SimpleNamespace(
        model_dump=lambda: {
            "name": "j",
            "builtin_scorer_pydantic_data": {"model": model, "required_columns": list(columns)},
        }
    )
    assert _same_judge(judge("inputs", "outputs"), judge("outputs", "inputs"))
    assert not _same_judge(judge("inputs"), judge("inputs", "outputs")) and not _same_judge(
        judge("inputs"), judge("inputs", model="n")
    )


def test_the_golden_set_is_added_once_and_never_merged_over(tracking):
    experiment, assets = tracking.create_experiment("uc"), ExperimentAssets(LOG, tracking)
    other = tracking.create_experiment("other")
    records = [{"inputs": {"a": "1"}, "expectations": {"b": "2"}}]
    assert assets.missing_dataset("uc_golden", experiment, lambda: records, {}).status == DONE
    unread = lambda: pytest.fail("records must not be read")
    assert "is there" in assets.missing_dataset("uc_golden", experiment, unread, {}).detail
    assert (
        "shown here too" in assets.missing_dataset("uc_golden", other, unread, {}).detail
    )  # one dataset, two experiments


def test_mlflow_finds_the_prompt_by_the_link_we_write(tracking):
    import mlflow

    experiment = tracking.create_experiment("uc")
    mlflow.genai.register_prompt("p", "Hello {{name}}")
    assert ExperimentAssets(LOG, tracking).link_prompt_to_experiment("p", experiment).status == DONE
    found = tracking.search_prompts(filter_string=f"experiment_id = '{experiment}'")
    assert [p.name for p in found] == ["p"]


def test_judge_copies_hold_no_credentials(monkeypatch):
    monkeypatch.setenv("KONG_API_KEY", "not-a-real-key")
    judges, model = judge_copies(load_profile("local"), load_spec("claim_settlement_review"))
    assert model.startswith("openai:/") and len(judges) == 3
    assert "not-a-real-key" not in str([j.model_dump() for j in judges])


@pytest.mark.parametrize(
    "served, registered",
    [
        ("system.ai.gpt-oss-120b", "databricks:/databricks-gpt-oss-120b"),  # Unity Gateway model service
        ("databricks-claude-haiku-4-5", "databricks:/databricks-claude-haiku-4-5"),  # serving endpoint
        ("my-own-endpoint", None),
    ],
)
def test_databricks_gets_the_judge_model_as_its_endpoint(monkeypatch, served, registered):
    from lighthouse_poc import scorers

    monkeypatch.setattr(
        scorers,
        "build_judge_binding",
        lambda profile, alias=None: SimpleNamespace(alias="j", model_uri=f"openai:/{served}"),
    )
    profile = SimpleNamespace(
        tracking_uri="databricks", model=lambda alias: SimpleNamespace(request_model=lambda: served)
    )
    judges, model = judge_copies(profile, load_spec("claim_settlement_review"))
    assert model == registered
    result = ExperimentAssets(LOG, Client()).register_judges("7", judges, model) if model is None else None
    assert result is None or (result.status == SKIPPED and "databricks:/" in result.detail)


def test_a_note_signed_with_the_old_product_name_is_still_ours():
    from types import SimpleNamespace

    saved = {}
    client = SimpleNamespace(
        get_experiment=lambda i: SimpleNamespace(
            tags={NOTE_TAG: "Checks\n\nLighthouse writes this note. Change scorers there."}
        ),
        set_experiment_tag=lambda i, key, text: saved.update({key: text}),
    )
    assets = ExperimentAssets.__new__(ExperimentAssets)
    assets._client, assets._logger = client, LOG
    assert assets.describe("1", f"new text\n\n{NOTE_MARK}").status == DONE and NOTE_MARK in saved[NOTE_TAG]
