"""X-25 (ADR-033): one use case, one MLflow experiment, several prompts with an evaluation spec each."""

import logging
from types import SimpleNamespace

import pytest
from test_experiment_view import view
from test_use_cases import SHARED, Table

from lighthouse_poc import tracking
from lighthouse_poc.config import load_profile
from lighthouse_poc.exceptions import ConfigurationError
from lighthouse_poc.experiment_assets import DONE, NOTE_TAG, ExperimentAssets, judge_copies
from lighthouse_poc.platform.use_cases import Experiment, UseCaseExperiments, UseCaseNameTaken
from lighthouse_poc.rubric import SPEC_DIR, load_spec, use_case_of

LOG = logging.getLogger("test_use_case_prompts")
STUDIO = ("studio_dataset_draft", "studio_scorer_draft")


class Source:
    def __init__(self, found):
        self.found = found

    def list(self, limit):
        return list(self.found)

    def rename(self, experiment_id, name):
        self.found = [
            Experiment(e.experiment_id, name if e.experiment_id == experiment_id else e.name, e.tags, e.updated_ms)
            for e in self.found
        ]


def _index(*found):
    table, run = Table(), lambda statement: statement()
    group = {"write": "letters", "check": "letters"}
    specs = {"write": f"{SHARED}-letters", "check": f"{SHARED}-letters", "triage": f"{SHARED}-triage"}
    return UseCaseExperiments(
        Source([Experiment("1", SHARED, {}), *found]),
        run,
        run,
        lambda: table,
        SHARED,
        lambda: specs,
        LOG,
        use_case_of=lambda spec: group.get(spec, spec),
    )


# -------------------------------------------------------------------- specs
def test_the_studio_is_one_use_case_with_two_prompts():
    assert {use_case_of(n) for n in STUDIO} == {"use_case_studio"}
    assert len({load_spec(n).prompt_name for n in STUDIO}) == 2
    assert (
        use_case_of("claim_intake_triage") == "claim_intake_triage"
        and use_case_of("made_in_the_app") == "made_in_the_app"
    )


def test_both_prompts_are_evaluated_in_one_experiment():
    profile = load_profile("local", env={})
    assert {tracking.use_case_experiment(profile, n) for n in STUDIO} == {f"{profile.experiment}-use_case_studio"}


def test_naming_the_use_case_keeps_the_evidence_of_earlier_runs(tmp_path):
    text = (SPEC_DIR / "studio_scorer_draft.yaml").read_text(encoding="utf-8")
    line = next(x for x in text.splitlines(keepends=True) if x.startswith("use_case:"))
    digest = lambda body: (
        (tmp_path / "s.yaml").write_text(body, encoding="utf-8") and load_spec(tmp_path / "s.yaml").digest
    )
    assert digest(text) == digest(text.replace(line, "")) == digest(text.replace(line, "use_case: another_name\n"))
    assert digest(text) != digest(text.replace("pass_threshold: 0.8", "pass_threshold: 0.7"))
    with pytest.raises(ConfigurationError, match="use_case"):
        digest(text.replace(line, "use_case: Not A Name\n"))


# -------------------------------------------------------------- experiments
def test_the_prompts_share_the_experiment_of_their_use_case():
    index = _index(Experiment("7", f"{SHARED}-letters", {}))
    assert index.spec_ids() == {"write": "7", "check": "7"}
    assert [(e.use_case_id, e.kind) for e in index.all() if e.experiment_id == "7"] == [("letters", "spec")]
    assert (
        index.specs_of("letters") == index.specs_of("write") == ["check", "write"] and index.specs_of("nothing") == []
    )
    with pytest.raises(UseCaseNameTaken):
        index.create("letters", "", "org", lambda name: None, {})


def test_the_newest_earlier_experiment_becomes_the_use_cases():
    index = _index(Experiment("5", f"{SHARED}-write", {}, 10), Experiment("6", f"{SHARED}-check", {}, 20))
    assert index.adopt_earlier("triage") is None  # a use case with one prompt: nothing to do
    assert index.adopt_earlier("write") == f"{SHARED}-check"
    assert index.spec_ids() == {"write": "6", "check": "6"}
    assert index.adopt_earlier("check") is None  # done once
    assert index.get("5").kind == "external"  # its runs stay readable there


# ----------------------------------------------------------------- in MLflow
class StudioExperiments:
    def spec_names(self):
        return list(STUDIO)

    def experiment_id_of(self, use_case):
        return "7"

    def is_shared(self, experiment_id):
        return False


def test_the_description_has_a_line_for_each_prompt():
    notes = {"7": {}}
    client = SimpleNamespace(
        get_experiment=lambda i: SimpleNamespace(tags=notes[i]),
        set_experiment_tag=lambda i, key, value: notes[i].update({key: value}),
    )
    assert view(client, StudioExperiments()).checks_changed(STUDIO[0]).status == DONE
    text = notes["7"][NOTE_TAG]
    assert "use case use_case_studio" in text and "its 2 prompts" in text and all(f"**{n}**" in text for n in STUDIO)


def test_judges_of_two_prompts_do_not_replace_each_other(monkeypatch):
    monkeypatch.setenv("KONG_API_KEY", "test-key")
    names = [{j.name for j in judge_copies(load_profile("local"), load_spec(n))[0]} for n in STUDIO]
    assert names[0] and not names[0] & names[1]
    assert "judge_safety" in {
        j.name for j in judge_copies(load_profile("local"), load_spec("claim_settlement_review"))[0]
    }


def test_a_golden_set_is_shown_in_a_second_experiment(monkeypatch):
    from mlflow.genai import datasets

    added = []
    monkeypatch.setattr(datasets, "search_datasets", lambda experiment_ids: [])
    monkeypatch.setattr(datasets, "get_dataset", lambda name: SimpleNamespace(dataset_id="d1", name=name))
    monkeypatch.setattr(datasets, "add_dataset_to_experiments", lambda i, e: added.append((i, e)))
    assets = ExperimentAssets(LOG, SimpleNamespace())
    assert assets.missing_dataset("golden", "7", list, {}).status == DONE and added == [("d1", ["7"])]

    def one_experiment_only(*_):
        raise NotImplementedError("Databricks")

    monkeypatch.setattr(datasets, "add_dataset_to_experiments", one_experiment_only)
    assert assets.missing_dataset("golden", "7", list, {}).status != DONE
