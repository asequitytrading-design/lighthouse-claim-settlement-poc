"""The use case studio's scorer drafts (US7, ADR-030): checked, repaired, refused, never saved by themselves."""

import json
import logging
from types import SimpleNamespace

import pytest
from job_harness import Following
from test_access_enforcement import Person as _Person
from test_access_enforcement import _app
from test_use_cases import _index

from lighthouse_poc.agents.use_case_studio.scorer_drafter import (
    DraftRequest,
    ScorerDrafter,
    answer_errors,
    current_text,
)
from lighthouse_poc.agents.use_case_studio.starters import starter
from lighthouse_poc.config import PROJECT_ROOT
from lighthouse_poc.evaluation import load_golden_records
from lighthouse_poc.exceptions import ConfigurationError, StudioNotPublished
from lighthouse_poc.gateway import Completion
from lighthouse_poc.prompt_eval import build_runner
from lighthouse_poc.prompts import PromptResolver
from lighthouse_poc.rubric import Criterion, evaluate_criterion, load_spec
from lighthouse_poc.scorer_format import STARTERS, parse


def Person(app, persona, *args, **kwargs):  # noqa: N802 - Q8: Studio and scorer posts wait for their job
    return Following(_Person(app, persona, *args, **kwargs), app)


LOG = logging.getLogger("test_use_case_studio")
PROMPT = PromptResolver(None, "studio_scorer_draft", PROJECT_ROOT).resolve("file:prompts/studio_scorer_draft_v2.txt")
FIELDS = ("reply_draft", "request_type")
RUBRIC = {
    "status": "draft",
    "explanation": "Looks for amounts of money.",
    "name": "no_amount",
    "kind": "rubric",
    "description": "The reply states no amount.",
    "weight": 1,
    "criterion": {"type": "regex_absent", "field": "reply_draft", "pattern": r"\$\s?\d"},
    "examples": [
        {"expected": "pass", "outputs": {"reply_draft": "Please send the form."}},
        {"expected": "fail", "outputs": {"reply_draft": "You get $500."}},
    ],
}
JUDGE = {
    **{k: v for k, v in RUBRIC.items() if k != "criterion"},
    "name": "is_polite",
    "kind": "judge",
    "judge": {"type": "guidelines", "guidelines": ["The reply_draft is polite."]},
}
CANNOT = {"status": "cannot", "explanation": "Only a human examiner decides this."}


class Model:
    """Answers one after the other; keeps what it was sent."""

    def __init__(self, *answers):
        self.answers, self.sent = list(answers), []

    def complete_messages(self, messages):
        self.sent.append(messages)
        answer = self.answers.pop(0)
        return Completion(answer if isinstance(answer, str) else json.dumps(answer), 1)


def _draft(*answers, **request):
    model = Model(*answers)
    return ScorerDrafter(model, LOG).draft(
        PROMPT, DraftRequest(request.pop("request", "No amounts"), output_fields=FIELDS, **request)
    ), model


# ------------------------------------------------------------------ drafting
def test_a_valid_answer_becomes_a_scorer_file():
    draft, model = _draft(RUBRIC)
    assert (draft.status, draft.attempts, draft.explanation) == ("draft", 1, RUBRIC["explanation"])
    scorer = parse(draft.content)
    assert (scorer.name, scorer.kind, scorer.criterion.field) == ("no_amount", "rubric", "reply_draft")
    sent = model.sent[0][0]["content"]
    assert "No amounts" in sent and "reply_draft, request_type" in sent and "{{" not in sent


def test_what_is_wrong_goes_back_to_the_model():
    lying = {
        **RUBRIC,
        "examples": [RUBRIC["examples"][0], {"expected": "fail", "outputs": {"reply_draft": "You get 500 dollars."}}],
    }
    draft, model = _draft("Sure! Here is a scorer.", lying, RUBRIC)
    assert draft.status == "draft" and draft.attempts == 3
    assert "one JSON object" in model.sent[1][-1]["content"]
    assert "example 2: expected fail, but the criterion says pass" in model.sent[2][-1]["content"]
    assert model.sent[2][-2] == {"role": "assistant", "content": json.dumps(lying)}


def test_after_two_repairs_it_gives_up_and_says_why():
    wrong = {**RUBRIC, "criterion": {**RUBRIC["criterion"], "field": "letter"}}
    draft, model = _draft(wrong, wrong, wrong)
    assert draft.status == "invalid" and draft.content is None and len(model.sent) == 3
    assert draft.errors[-1] == "criterion: the output has no field letter; it has reply_draft, request_type"


def test_a_refusal_is_an_answer():
    draft, _ = _draft(CANNOT)
    assert (draft.status, draft.content, draft.explanation) == ("cannot", None, CANNOT["explanation"])


@pytest.mark.parametrize(
    "answer, request_, said",
    [
        ({**RUBRIC, "explanation": " "}, {}, "explanation: is missing"),
        ({**RUBRIC, "status": "done"}, {}, "status: must be"),
        ({**RUBRIC, "code": "import os", "criterion": {"type": "python", "code": "import os"}}, {}, "unknown type"),
        ({**RUBRIC, "examples": RUBRIC["examples"][:1]}, {}, "one that must fail"),
        ({**RUBRIC, "criterion": {"type": "regex_absent", "pattern": "(a+)+$"}}, {}, "too long"),
        (RUBRIC, {"kind": "judge"}, "asked for a judge"),
        (RUBRIC, {"existing": ("no_amount",)}, "already has a scorer called no_amount"),
        (RUBRIC, {"current": json.dumps(JUDGE)}, "must still be the judge called is_polite"),
    ],
)
def test_answers_that_are_not_offered(answer, request_, said):
    assert any(said in e for e in answer_errors(answer, DraftRequest("x", output_fields=FIELDS, **request_)))


def test_changing_a_scorer_keeps_its_name():
    current = current_text(STARTERS["judge"])
    changed = {**JUDGE, "name": "reply_is_polite_and_plain"}
    request = DraftRequest("also no blame", existing=("reply_is_polite_and_plain",), current=current)
    assert answer_errors(changed, request) == [] and request.changing() == ("reply_is_polite_and_plain", "judge")
    assert current_text("not: [valid") == "not: [valid"


# ------------------------------------------------------------------ starters
@pytest.mark.parametrize(
    "fields, looked_at",
    [
        ([], "the reply"),
        (["decision", "next_steps", "summary"], "summary"),
        (["decision", "next_steps"], "next_steps"),
        (["a: b"], "reply_draft"),
    ],
)
def test_starters_fit_the_use_case_and_are_right_about_their_examples(fields, looked_at):
    rubric, judge = (starter(kind, fields, "decision") for kind in ("rubric", "judge"))
    assert looked_at in rubric.explanation and looked_at in judge.explanation
    found = parse(rubric.content)
    assert [evaluate_criterion(found.as_criterion(), {}, e.outputs, {}).value for e in found.examples] == [1.0, 0.0]
    assert parse(judge.content).kind == "judge"


# ------------------------------------------------------------------ its own evaluation
def test_the_evaluation_runs_the_studio_with_its_repairs():
    spec = load_spec("studio_scorer_draft")
    records = load_golden_records(spec.dataset_path)
    assert PROMPT.variables == set(records[0]["inputs"])
    assert all(DraftRequest.from_inputs(r["inputs"]).inputs() == r["inputs"] for r in records)
    model = Model("no JSON", RUBRIC)
    assert build_runner(spec, PROMPT, model, LOG, None)(records[0]["inputs"]) == RUBRIC
    gate = Criterion("usable_draft", "scorer_draft")
    assert evaluate_criterion(gate, records[0]["inputs"], RUBRIC, {}).value == 1.0
    assert evaluate_criterion(gate, records[0]["inputs"], {"status": "draft"}, {}).value == 0.0


def test_the_studio_is_not_tied_to_claims():
    """Platform prompts serve any life or medical insurance use case; so do the records they are tested with."""
    for name in ("studio_scorer_draft", "studio_dataset_draft"):
        text = (PROJECT_ROOT / "prompts" / f"{name}_v2.txt").read_text(encoding="utf-8")
        assert "prepares insurance claim files" not in text and "underwriting" in text and "prior authorization" in text
        cases = [r["inputs"]["use_case"] for r in load_golden_records(load_spec(name).dataset_path)]
        assert sum("claim" not in c.lower() for c in cases) >= len(cases) / 2, name


def test_setup_adds_our_next_prompt_version_but_never_over_a_developers_own():
    if not (PROJECT_ROOT / "scripts" / "setup_local.py").exists():
        pytest.skip("local setup tooling is not part of a client copy")
    from scripts.setup_local import needs_shipped

    assert needs_shipped([], ["one", "two"]) and needs_shipped(["one\n"], ["one", "two"])
    assert not needs_shipped(["two", "one"], ["one", "two"]) and not needs_shipped(["mine", "one"], ["one", "two"])


def test_an_unknown_runner_is_refused(tmp_path):
    text = (
        (PROJECT_ROOT / "config" / "evals" / "studio_scorer_draft.yaml")
        .read_text()
        .replace("runner: scorer_drafter", "runner: shell")
    )
    (tmp_path / "x.yaml").write_text(text)
    with pytest.raises(ConfigurationError, match="runner"):
        load_spec(tmp_path / "x.yaml")


# ------------------------------------------------------------------ API
def _studio_app(*answers, published=True):
    index, _ = _index()
    index.assign("4", "agenticplatform", lambda *_: None)  # use case dental_pilot
    review = SimpleNamespace(repository=SimpleNamespace(list=lambda org, use_case: [{"name": "taken"}]))
    app, runtime, registry = _app(experiments=index, scorer_review=review)
    services = app.state.services
    services._eval_configs = SimpleNamespace(
        base=lambda name: (SimpleNamespace(hard_gates=[SimpleNamespace(name="json_object")]), "v")
    )
    services.catalog.use_case_shapes = lambda: [
        {"name": "dental_pilot", "label": "Dental pilot", "output_fields": list(FIELDS)}
    ]
    model = Model(*answers)
    services._model_factory = lambda key: model
    registry.champion = lambda name: "1" if published else None
    registry.published_template = lambda name: ("1", PROMPT)
    return app, runtime, model


URL = "/api/usecases/dental_pilot/studio"


def test_a_developer_gets_a_draft_and_nothing_is_saved():
    app, _, model = _studio_app(RUBRIC)
    answer = Person(app, "ap-developer").post(f"{URL}/scorers", {"request": "No amounts of money"}).json()
    assert (answer["status"], answer["name"], answer["kind"]) == ("draft", "no_amount", "rubric")
    assert parse(answer["content"]).name == "no_amount"
    sent = model.sent[0][0]["content"]
    assert "json_object, taken" in sent and "Dental pilot" in sent


def test_when_drafting_fails_a_new_scorer_starts_from_the_example():
    app, _, _ = _studio_app("x", "x", "x", "x", "x", "x")
    person = Person(app, "ap-developer")
    answer = person.post(f"{URL}/scorers", {"request": "something", "kind": "judge"}).json()
    assert answer["status"] == "invalid" and answer["errors"] and parse(answer["content"]).kind == "judge"
    kept = person.post(f"{URL}/scorers", {"request": "something", "current": STARTERS["judge"]}).json()
    assert kept["status"] == "invalid" and kept["content"] is None  # the current scorer stays


def test_without_an_approved_prompt_only_the_starters_are_offered():
    app, _, model = _studio_app(published=False)
    person = Person(app, "ap-developer")
    page = person.get(URL).json()
    assert page["can_draft"] is False and page["notice"]["code"] == "studio_not_published"
    assert [s["kind"] for s in page["starters"]] == ["rubric", "judge"]
    refused = person.post(f"{URL}/scorers", {"request": "No amounts"})
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "studio_not_published" and not model.sent
    with pytest.raises(StudioNotPublished):
        app.state.services.studio.studio_prompt()


def test_viewers_and_other_organizations_cannot_use_it():
    app, runtime, model = _studio_app(RUBRIC)
    assert Person(app, "ap-viewer").get(URL).status_code == 403
    assert Person(app, "ap-reviewer").post(f"{URL}/scorers", {"request": "No amounts"}).status_code == 403
    runtime.store.assign_resource("usecase", "dental_pilot", "group-benefits")
    assert Person(app, "ap-developer").post(f"{URL}/scorers", {"request": "No amounts"}).status_code in (403, 404)
    assert not model.sent


def test_a_wrong_or_missing_closing_bracket_is_corrected_and_nothing_else():
    from lighthouse_poc.agents.use_case_studio.scorer_drafter import read_answer

    right = {"records": [{"inputs": {"q": "a } in text"}, "guidelines": ["one", "two"]}]}
    text = json.dumps(right)
    assert read_answer(text) == read_answer(text.replace('"two"]}', '"two"}')) == right  # list not closed
    assert read_answer(text[:-2] + "}") == right  # records not closed
    assert read_answer(text.replace('"two"]}', '"two"}}')) == right  # } instead of ]
    for broken in (text[:-6], text.replace('"one", ', '"one" '), "no JSON"):  # cut off, no comma, no object
        with pytest.raises(ValueError):
            read_answer(broken)


def test_the_retry_message_says_when_words_in_between_break_the_pattern():
    from lighthouse_poc.agents.use_case_studio.scorer_drafter import answer_errors

    answer = {
        "status": "draft",
        "explanation": "Looks for medication advice.",
        "name": "no_medication_advice",
        "kind": "rubric",
        "description": "No medication advice.",
        "weight": 1,
        "criterion": {"type": "regex_absent", "field": "reply", "pattern": r"stop\s+medicine"},
        "examples": [
            {"expected": "pass", "outputs": {"reply": "Please ask your doctor."}},
            {"expected": "fail", "outputs": {"reply": "Stop taking that medicine."}},
        ],
    }
    assert 'it fits all your examples: "stop.{0,30}medicine"' in " ".join(
        answer_errors(answer, None)
    )  # tried on both examples
    answer["criterion"]["pattern"] = "stopping.{0,30}medicine"
    assert 'read the example again: "Stop taking that medicine."' in " ".join(answer_errors(answer, None))
    answer["criterion"]["pattern"] = "stop.{0,30}medicine"
    assert answer_errors(answer, None) == []
    answer["criterion"]["pattern"] = "medicine.{0,30}stop"  # the other order
    assert "medicine.{0,30}stop|stop.{0,30}medicine" in " ".join(answer_errors(answer, None))
    answer["criterion"]["pattern"] = r"(quit\s+that|end)"  # no variant works
    assert "fits all" not in " ".join(answer_errors(answer, None))


def test_a_rule_that_fails_twice_becomes_a_judge_only_when_the_developer_left_the_kind_open():
    from types import SimpleNamespace

    from lighthouse_poc.agents.use_case_studio import scorer_drafter as drafter

    rule = {
        "status": "draft",
        "explanation": "x",
        "name": "no_advice",
        "kind": "rubric",
        "description": "x",
        "weight": 1,
        "criterion": {"type": "regex_absent", "field": "reply", "pattern": "zzz"},
        "examples": [{"expected": "pass", "outputs": {"reply": "a"}}, {"expected": "fail", "outputs": {"reply": "b"}}],
    }
    for kind, asked in (("either", True), ("rubric", False)):
        seen = []
        model = SimpleNamespace(
            complete_messages=lambda messages, seen=seen: (
                seen.append(messages[-1]["content"]) or SimpleNamespace(text=json.dumps(rule))
            )
        )
        request = drafter.DraftRequest("No advice in the reply", kind=kind, output_fields=("reply",))

        assert drafter.ScorerDrafter(model, LOG).draft(PROMPT, request).status == "invalid"
        assert [drafter.JUDGE_INSTEAD in s for s in seen] == [False, False, asked]
