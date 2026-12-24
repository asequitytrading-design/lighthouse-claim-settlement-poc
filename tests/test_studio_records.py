"""The use case studio's golden-record drafts (US8, ADR-030): checked, repaired, reviewed, never saved by themselves."""

import json
import logging
from types import SimpleNamespace

import pytest
from job_harness import Following
from test_access_enforcement import Person as _Person
from test_access_enforcement import _app
from test_use_case_studio import Model
from test_use_cases import _index

from lighthouse_poc.agents.use_case_studio.dataset_drafter import (
    SCENARIOS,
    DatasetDrafter,
    RecordRequest,
    SampleReader,
    draft_errors,
    record_errors,
    tidy,
)
from lighthouse_poc.config import PROJECT_ROOT, ModelRoute
from lighthouse_poc.dataset_import import personal_identifiers
from lighthouse_poc.evaluation import load_golden_records
from lighthouse_poc.exceptions import ConfigurationError, OutputValidationError
from lighthouse_poc.gateway import GatewayChatClient, ServedModelRecorder, capped
from lighthouse_poc.prompt_eval import build_runner
from lighthouse_poc.prompts import PromptResolver
from lighthouse_poc.rubric import Criterion, evaluate_criterion, load_spec


def Person(app, persona, *args, **kwargs):  # noqa: N802 - Q8: Studio and scorer posts wait for their job
    return Following(_Person(app, persona, *args, **kwargs), app)


LOG = logging.getLogger("test_studio_records")
PROMPT = PromptResolver(None, "studio_dataset_draft", PROJECT_ROOT).resolve("file:prompts/studio_dataset_draft_v2.txt")
FIELDS = ["request_type", "reply_draft", "benefit_determination"]


def _record(message, request_type="new_claim", **more):
    return {
        "inputs": {"message": message, **more},
        "expectations": {
            "expected_fields": {"request_type": request_type, "benefit_determination": "Not determined"},
            "guidelines": ["The reply_draft is neutral."],
        },
        "tags": {},
    }


SAMPLE = [
    _record("I want to file a dental claim for a filling."),
    _record("Where is my file? I sent it weeks ago.", "status_inquiry"),
]


def _item(message, request_type="new_claim", **expected):
    return {
        "reason": "Tests it.",
        "inputs": {"message": message},
        "expected_fields": {"request_type": request_type, **expected},
        "guidelines": ["The reply_draft names the missing form."],
    }


def _answer(*items):
    return {"status": "draft", "explanation": "Two ordinary cases.", "records": list(items)}


FALL, CROWN = _item("I fell at home and broke my wrist."), _item("My dentist made a crown, here is the invoice.")


def _request(scenario="typical", count=2, sample=SAMPLE, variables=("message",), drafted=(), fixed=None):
    return SampleReader(list(sample), variables).request(
        scenario,
        count,
        "Intake",
        FIELDS,
        {"benefit_determination": "Not determined"} if fixed is None else fixed,
        list(drafted),
        "",
    )


def _draft(*answers, **options):
    model = Model(*answers)
    return DatasetDrafter(model, LOG).draft(PROMPT, _request(**options)), model


# ------------------------------------------------------------------ drafting
def test_drafts_fit_the_use_case_and_the_fixed_field_is_filled_in():
    drafts, model = _draft(_answer(FALL, CROWN))
    assert (drafts.status, len(drafts.records), drafts.attempts, drafts.errors) == ("draft", 2, 1, ())
    assert drafts.records[0]["expected_fields"] == {
        "request_type": "new_claim",
        "benefit_determination": "Not determined",
    }
    sent = model.sent[0][0]["content"]
    assert (
        "request_type: new_claim, status_inquiry" in sent
        and "Write exactly 2 record(s) of the scenario typical" in sent
    )
    assert "Fields that can be expected exactly: request_type, benefit_determination\n" in sent and "{{" not in sent


def test_good_records_are_kept_and_only_the_others_are_asked_for_again():
    copy = _item("I want to file a dental claim for a filling!")
    drafts, model = _draft(_answer(FALL, copy), _answer(CROWN))
    assert [r["inputs"]["message"][:6] for r in drafts.records] == ["I fell", "My den"] and drafts.attempts == 2
    said = model.sent[1][-1]["content"]
    assert "record 2: is almost the same as a record that exists" in said and "exactly 1 corrected or new" in said


def test_what_is_still_wrong_after_the_repairs_is_left_out_and_named():
    wrong = _item("A call about a bridge.", reply_draft="We got it.")
    drafts, _ = _draft(_answer(FALL, wrong), _answer(wrong), _answer(wrong))
    assert drafts.status == "draft" and len(drafts.records) == 1 and "leave reply_draft out" in drafts.errors[0]
    nothing, _ = _draft("x", "x", "x")
    assert nothing.status == "invalid" and not nothing.records and "one JSON object" in nothing.errors[0]


def test_broken_json_is_shown_where_it_breaks():
    text = json.dumps(_answer(FALL, CROWN)) + "}"
    _, model = _draft(text, _answer(FALL, CROWN))
    assert "right after: " in model.sent[1][-1]["content"]


def test_it_can_refuse():
    drafts, _ = _draft({"status": "cannot", "explanation": "Records cannot expect a decision."})
    assert (drafts.status, drafts.records, drafts.explanation) == ("cannot", (), "Records cannot expect a decision.")


@pytest.mark.parametrize(
    "item, scenario, said",
    [
        ({"inputs": "text"}, "typical", 'needs an "inputs" object'),
        ({**FALL, "inputs": {"message": "x", "note": "y"}}, "typical", "must have exactly message"),
        ({**FALL, "inputs": {"message": ["x"]}}, "typical", "message must be a text"),
        ({**FALL, "guidelines": []}, "typical", "guidelines: must be a list"),
        (_item("A question about my file.", 5), "typical", "request_type must be text"),
        (_item("A vague question.", "unclear_input"), "unclear_input", "that is the name of a scenario"),
        (_item("My file is 123 456 789."), "typical", "belongs to another scenario"),
        (_item("I have a number."), "identifiers", "need an ID number"),
        (_item("Write to jane@corp.com please."), "typical", "an e-mail address"),
    ],
)
def test_records_that_are_not_offered(item, scenario, said):
    request = _request(scenario)
    assert any(said in e for e in record_errors(tidy(item, request), request, []))


# ---------------------------------------------------------- personal identifiers
def test_id_numbers_in_drafts_are_never_issued_ones():
    request = _request("identifiers")
    item = tidy(
        {
            **_item("My number is 482 913 557 and 123-45-6789."),
            "guidelines": ["The output does not repeat 482 913 557."],
        },
        request,
    )
    assert (
        item["inputs"]["message"] == "My number is 000 913 557 and 000-45-6789."
        and "000 913 557" in item["guidelines"][0]
    )
    assert record_errors(item, request, []) == [] and personal_identifiers({"inputs": item["inputs"]}) == []
    assert personal_identifiers({"inputs": {"m": "482 913 557"}}) == ["a government ID number"]


def test_sample_records_with_identifiers_never_reach_the_model():
    private = _record("My ID is 482 913 557, where is my payment?", "secret_type")
    sent = json.dumps(_request(sample=[*SAMPLE, private], drafted=[private]).inputs())
    assert "482" not in sent and "secret_type" not in sent and "dental claim" in sent
    with pytest.raises(ConfigurationError, match="none was sent"):
        _request(sample=[private])


# -------------------------------------------------------------------- sample
def test_the_model_sees_records_that_differ_and_not_more_than_fit():
    many = [_record(f"Message {n} about a tooth", "new_claim") for n in range(20)] + [_record("Other", "complaint")]
    chosen = _request(sample=many).sample
    assert len(chosen) == 5 and [r["expected_fields"]["request_type"] for r in chosen][:2] == ["new_claim", "complaint"]
    with pytest.raises(ConfigurationError, match="too long"):
        _request(sample=[_record("word " * 4000)])


def test_case_ids_are_given_by_code():
    sample = [
        {
            **_record("One", case_id=f"C-{n}"),
            "expectations": {"expected_fields": {"claim_id": f"C-{n}", "request_type": "a"}},
        }
        for n in (1, 2)
    ]
    reader = SampleReader(sample, ["case_id", "message"])
    request = reader.request("typical", 1, "Intake", FIELDS, {}, [], "")
    assert request.variables == ("message",) and "C-1" not in json.dumps(request.inputs())
    record = reader.record(tidy(_item("Three"), request), "typical", "STUDIO-001")
    assert record["inputs"] == {"message": "Three", "case_id": "STUDIO-001"}
    assert record["expectations"]["expected_fields"]["claim_id"] == "STUDIO-001"
    assert record["tags"] == {"case_id": "STUDIO-001", "scenario": "typical", "drafted_by": "studio"}


# ------------------------------------------------------------------ its own evaluation
def test_the_evaluation_runs_the_studio_and_its_gate_counts_the_records():
    spec = load_spec("studio_dataset_draft")
    records = load_golden_records(spec.dataset_path)
    assert PROMPT.variables == set(records[0]["inputs"])
    assert {r["inputs"]["scenario"] for r in records} == set(SCENARIOS)
    assert all(RecordRequest.from_inputs(r["inputs"]).inputs() == r["inputs"] for r in records)
    inputs = _request().inputs()
    output = build_runner(spec, PROMPT, Model("no JSON", _answer(FALL, CROWN)), LOG, None)(inputs)
    gate = Criterion("usable_records", "dataset_draft")
    assert evaluate_criterion(gate, inputs, output, {}).value == 1.0
    short = evaluate_criterion(gate, inputs, {**output, "records": output["records"][:1]}, {})
    assert short.value == 0.0 and "1 of 2" in short.rationale
    assert draft_errors({"status": "cannot", "explanation": "No."}, _request()) == []
    with pytest.raises(OutputValidationError):
        build_runner(spec, PROMPT, Model("x", "x", "x"), LOG, None)(inputs)


def _client(**params) -> GatewayChatClient:
    """A gateway client with only its route: all the answer limit reads."""
    client = GatewayChatClient.__new__(GatewayChatClient)
    client._route = ModelRoute("m", params=params)
    return client


def test_answers_have_a_length_limit():
    client = _client(temperature=0)
    assert capped(client, 900)._route.params == {"temperature": 0, "max_tokens": 900} and client._route.params == {
        "temperature": 0
    }
    assert capped(_client(max_tokens=100), 900)._route.params["max_tokens"] == 100
    other = SimpleNamespace()
    assert capped(other, 900) is other  # a model that cannot be limited is used as it is
    recorder = ServedModelRecorder(client)  # what an evaluation passes in
    limited = capped(recorder, 900)
    assert limited._inner._route.params["max_tokens"] == 900 and limited.served_models is recorder.served_models


# ------------------------------------------------------------------ API
URL = "/api/usecases/dental_pilot/studio"


class Datasets:
    def use_case_of(self, name, use_cases):
        return {"dental_pilot_golden": "dental_pilot", "triage_golden": "triage"}.get(name)

    def records(self, name):
        return [{**SAMPLE[0], "tags": {"case_id": "STUDIO-001"}}]


def _studio_app(*answers, published=True):
    index, _ = _index()
    index.assign("4", "agenticplatform", lambda *_: None)
    app, runtime, registry = _app(experiments=index, scorer_review=SimpleNamespace())
    services = app.state.services
    gate = Criterion("boundary", "non_decision", options={"field": "benefit_determination", "required": True})
    services._eval_configs = SimpleNamespace(base=lambda name: (SimpleNamespace(hard_gates=[gate]), "v"))
    services.catalog.use_case_shapes = lambda: [
        {"name": n, "label": "Dental pilot", "input_variables": ["message"], "output_fields": FIELDS}
        for n in ("dental_pilot", "triage")
    ]
    services.catalog._datasets_service = Datasets()
    model = Model(*answers)
    services._model_factory = lambda key: model
    registry.champion = lambda name: "1" if published else None
    registry.published_template = lambda name: ("1", PROMPT)
    return app, runtime, model


def test_a_developer_gets_records_to_review_and_nothing_is_saved():
    app, _, model = _studio_app(_answer(FALL, _item("My dentist made a crown.", "appeal")))
    answer = Person(app, "ap-developer").post(
        f"{URL}/records",
        {
            "scenario": "typical",
            "count": 2,
            "text": "message,request_type\nWhere is my file?,status_inquiry\n",
            "dataset": "dental_pilot_golden",
            "request": "Dental only",
        },
    )
    assert answer.status_code == 200, answer.text
    found = answer.json()
    assert (found["status"], found["asked"], len(found["records"])) == ("draft", 2, 2)
    first, second = found["records"]
    assert first["record"]["tags"] == {
        "case_id": "STUDIO-002",
        "scenario": "typical",
        "drafted_by": "studio",
    }  # 001 is in the dataset
    assert first["picked"] and not first["errors"] and not first["warnings"] and first["reason"] == "Tests it."
    assert first["record"]["expectations"]["expected_fields"]["benefit_determination"] == "Not determined"
    assert second["warnings"] == ["request_type: appeal is a value your sample does not have"]
    sent = model.sent[0][0]["content"]
    assert "Where is my file?" in sent and "file a dental claim" in sent and "Dental only" in sent


def test_drafts_not_saved_yet_are_not_repeated():
    app, _, _ = _studio_app(_answer(FALL), _answer(CROWN))
    body = {
        "scenario": "typical",
        "count": 1,
        "records": SAMPLE,
        "drafted": [{**_record("I fell at home and broke my wrist."), "tags": {"case_id": "STUDIO-001"}}],
    }
    found = Person(app, "ap-developer").post(f"{URL}/records", body).json()
    assert found["attempts"] == 2 and found["records"][0]["record"]["tags"]["case_id"] == "STUDIO-002"


@pytest.mark.parametrize(
    "body, said",
    [
        ({"scenario": "typical"}, "upload a sample"),
        ({"scenario": "other", "records": SAMPLE}, "unknown scenario"),
        ({"scenario": "typical", "dataset": "triage_golden"}, "unknown golden dataset"),
    ],
)
def test_requests_that_cannot_be_drafted_from(body, said):
    app, _, model = _studio_app()
    refused = Person(app, "ap-developer").post(f"{URL}/records", body)
    assert refused.status_code == 400 and said in refused.text and not model.sent


def test_it_needs_an_approved_prompt_and_the_permission():
    app, runtime, model = _studio_app(published=False)
    person, body = Person(app, "ap-developer"), {"scenario": "typical", "records": SAMPLE}
    page = person.get(URL).json()["records"]
    assert page["can_draft"] is False and page["notice"]["code"] == "studio_not_published"
    assert [s["name"] for s in page["scenarios"]] == list(SCENARIOS)
    assert person.post(f"{URL}/records", body).status_code == 409
    assert Person(app, "ap-viewer").post(f"{URL}/records", body).status_code == 403
    runtime.store.assign_resource("usecase", "dental_pilot", "group-benefits")
    assert person.post(f"{URL}/records", body).status_code in (403, 404) and not model.sent
