"""Guidance while a use case is built (X-26). The data is the shape of a first use case made in the app."""

import logging

import pytest

from lighthouse_poc.agents.use_case_studio.dataset_drafter import RecordRequest, tidy
from lighthouse_poc.dataset_import import review
from lighthouse_poc.guidance import (
    nothing_to_try,
    read_trial,
    run_findings,
    sample_advice,
    starter_text_left,
    suggest_scorer,
    trial_file,
    use_case_context,
)
from lighthouse_poc.scorer_check import ScorerChecker
from lighthouse_poc.scorer_format import parse

PLANS = {
    "ADI": "Accidental Death Insurance",
    "COB": "Coordination of Benefits",
    "LTC": "Long Term Care",
    "PPO": "Preferred Provider Organization",
}


def _record(case, term, meaning, kind="Medical insurance"):
    return {
        "inputs": {"term": term},
        "expectations": {"expected_fields": {"meaning": meaning, "area": kind}},
        "tags": {"case_id": case},
    }


RECORDS = [_record(f"A-{n}", k, v) for n, (k, v) in enumerate(PLANS.items(), 1)]


def _rule(kind, pattern, field="meaning"):
    return parse(f"""format: lighthouse.scorer/v1
name: rule
kind: rubric
description: A rule used in this test.
criterion: {{type: {kind}, field: {field}, pattern: '{pattern}'}}
examples:
  - {{expected: pass, outputs: {{{field}: a}}}}
  - {{expected: fail, outputs: {{{field}: b}}}}
""")


def _tried(scorer, records):
    filled, cases = trial_file(scorer, records)
    return read_trial(filled, cases, ScorerChecker._rubric(filled))


# ---------------------------------------------------------------- the sample
def test_an_answer_in_the_decision_field_is_named_per_record_and_for_the_sample():
    rows = review(RECORDS, ["term"], ["meaning", "area"], (), "area")
    assert all(any("decision field" in w for w in r["warnings"]) and r["picked"] for r in rows)
    advice = sample_advice(RECORDS, ["meaning", "area"], "area")
    assert (
        len(advice) == 1
        and advice[0].startswith("All 4 records expect an answer in area")
        and "Describe step" in advice[0]
    )
    fine = [_record("B-1", "ADI", "x", "Not determined")]
    assert sample_advice(fine, ["meaning", "area"], "area") == []
    assert not any(
        "decision field" in w for w in review(fine, ["term"], ["meaning", "area"], (), "area")[0]["warnings"]
    )


def test_a_sample_without_expected_answers_is_pointed_out():
    bare = [{"inputs": {"term": "ADI"}, "expectations": {}, "tags": {}}]
    assert "expected answer" in sample_advice(bare, ["meaning"], None)[0]
    assert sample_advice([], ["meaning"], None) == []


# ------------------------------------------------------ a scorer on real records
def test_a_rule_that_fails_every_correct_answer_says_so():
    found = _tried(_rule("regex_present", r"Short\s+Term\s+Disability"), RECORDS)
    assert (found.level, found.tried, found.passed, len(found.failures)) == ("bad", 4, 0, 3)
    assert (
        "every one of the 4 correct answers" in found.message and "compares with the expected answer" in found.message
    )
    assert "must contain “Short Term Disability”" in found.message
    assert found.failures[0]["case_id"] == "A-1" and found.failures[0]["answer"] == PLANS["ADI"]


@pytest.mark.parametrize("pattern, level, passed", [("Care", "warn", 3), ("dollars", "ok", 4)])
def test_a_rule_is_tried_on_every_record_with_an_answer(pattern, level, passed):
    without = {"inputs": {"term": "X"}, "expectations": {"guidelines": ["g"]}, "tags": {}}
    found = _tried(_rule("regex_absent", pattern), [*RECORDS, without])
    assert (found.level, found.passed, found.tried) == (level, passed, 4)


def test_nothing_to_try_it_on_is_not_a_success():
    scorer = _rule("regex_absent", "x", "other")
    assert trial_file(scorer, RECORDS) == (None, [])
    assert nothing_to_try(scorer, RECORDS).level == "none" and "for other" in nothing_to_try(scorer, RECORDS).message
    assert "no dataset yet" in nothing_to_try(scorer, []).message


# ------------------------------------------------------------- the suggestion
def test_text_answers_suggest_a_judge_and_categories_a_rule():
    judge = suggest_scorer(RECORDS, ["meaning", "area"], "area")
    file = parse(judge.content)
    assert "&id" not in judge.content
    assert judge.kind == file.kind == "judge" and "{{ expectations }}" in file.judge.instructions
    assert [e.expected for e in file.examples] == ["pass", "fail"] and len(
        trial_file(file, RECORDS)[1]
    ) == 3  # model calls
    few = [_record(f"C-{n}", str(n), "medical" if n % 2 else "dental") for n in range(6)]
    rule = suggest_scorer(few, ["meaning"], None)
    checked = ScorerChecker(None, logging.getLogger("t")).run(parse(rule.content), use_case_id="u", org_id="o")
    assert rule.kind == "rubric" and all(r.correct for r in checked)


def test_no_suggestion_without_different_answers():
    assert suggest_scorer([], ["meaning"], None) is None
    assert suggest_scorer([_record("D-1", "a", "same"), _record("D-2", "b", "same")], ["meaning"], None) is None
    assert suggest_scorer(RECORDS, ["meaning"], "meaning") is None


def test_the_studio_hears_what_fields_mean_but_never_an_identifier():
    private = _record("E-1", "x", "call 416 555 0199 or write to jane@corp.com")
    text = use_case_context("Terms", {"meaning": "the full name"}, [private, *RECORDS])
    assert "meaning = the full name" in text and PLANS["ADI"] in text and "jane" not in text
    assert use_case_context("Terms", {}, []) == "Terms"


# ------------------------------------------------------------ prompt and run
def test_starter_text_is_found_and_ordinary_text_is_not():
    assert starter_text_left('You help <team> with <task>.\n- "meaning": ...\n- "area": <what belongs in area>') == [
        "<team>",
        "<task>",
        "<what belongs in area>",
        '- "meaning": ...',
    ]
    assert starter_text_left("Wrap it in <answer> tags. Wait... then reply.\nInput: {{term}}") == []


def test_a_run_says_what_to_look_at_first():
    rates = [
        {"kind": "gate", "criterion": "json_object", "cases": 18, "pass_rate": 1.0},
        {"kind": "gate", "criterion": "required_fields", "cases": 18, "pass_rate": 0.5},
        {"kind": "rubric", "criterion": "rule", "cases": 18, "pass_rate": 0.0},
        {"kind": "judge", "criterion": "tone", "cases": 18, "pass_rate": 0.9},
    ]
    found = run_findings(rates, '- "meaning": ...')
    assert [
        "starter text" in found[0]["text"],
        "9 of 18" in found[1]["text"],
        "failed all 18" in found[2]["text"],
        len(found),
    ] == [True, True, True, 3]
    assert run_findings(rates[:1], "fine") == []


# ------------------------------------------------------------- studio records
@pytest.mark.parametrize(
    "fields, said", [(("meaning",), "The output gives no date"), (("reply_draft",), "The reply_draft gives no date")]
)
def test_drafted_guidelines_do_not_name_the_field_of_the_prompts_example(fields, said):
    request = RecordRequest("typical", 1, variables=("term",), output_fields=fields)
    item = {
        "inputs": {"term": "x"},
        "expected_fields": {},
        "guidelines": ["The reply_draft gives no date"],
        "reason": "r",
    }
    assert tidy(item, request)["guidelines"] == [said]
