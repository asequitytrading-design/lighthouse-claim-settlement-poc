"""Plain-language guidance while a use case is built (X-26): what does not fit together, and what to do next.

Nothing here blocks or decides, except that starter text left in a prompt is refused. No model call: a scorer is
tried on real records by ``ScorerChecker``; this module only chooses the records and words the result.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Iterable

import yaml

from .dataset_import import CASE_ID, personal_identifiers
from .rubric import readable
from .scorer_format import FORMAT_V1, Example, ScorerFile

NOT_DETERMINED = "Not determined"
TRIAL_JUDGE = 3  # records a judge is tried on: each one is a model call
SUGGESTED = "matches_expected_answer"
SHOWN = 3  # records named in a message
MAX_CATEGORY = 40  # a longer expected value is text, not one of a few categories
CONTEXT_CHARS = 1_500  # expected answers the studio sees
_STARTER_TEXT = (  # what the starter prompt leaves for its author to fill in
    (re.compile(r"<(?:team|task|key)>"), lambda m: m.group(0)),
    (re.compile(r"<what belongs in [^<>\n]+>"), lambda m: m.group(0)),
    (re.compile(r"^.*:\s*(?:\.\.\.|…)\s*$", re.M), lambda m: m.group(0).strip()),
)


def starter_text_left(template: str) -> list[str]:
    """Parts of the starter prompt nobody replaced."""
    return list(dict.fromkeys(show(m) for pattern, show in _STARTER_TEXT for m in pattern.finditer(template)))


def expected_of(record: dict) -> dict[str, Any]:
    found = (record.get("expectations") or {}).get("expected_fields")
    return found if isinstance(found, dict) else {}


def case_of(record: dict, number: int) -> str:
    return str((record.get("tags") or {}).get(CASE_ID) or f"record {number}")


# ------------------------------------------------------------------ the sample
def decision_conflict(record: dict, decision_field: str | None) -> str | None:
    value = expected_of(record).get(decision_field) if decision_field else None
    if value is None or value == NOT_DETERMINED:
        return None
    return f'expects "{value}" in {decision_field}, but that is the decision field: it always has to say "{NOT_DETERMINED}"'


def sample_advice(records: list[dict], output_fields: Iterable[str], decision_field: str | None) -> list[str]:
    """What is worth knowing about the sample as a whole."""
    advice, total = [], len(records)
    conflicts = sum(decision_conflict(r, decision_field) is not None for r in records)
    if conflicts:
        advice.append(
            f"{_count(conflicts, total)} an answer in {decision_field}. It is the decision field of this use case, so every "
            f'output must say "{NOT_DETERMINED}" there and a correct answer would fail. If {decision_field} is an ordinary '
            "answer, take it out as the decision field in the Describe step of the use case."
        )
    fields = [f for f in output_fields if f != decision_field]
    if total and fields and not any(expected_of(r).get(f) is not None for r in records for f in fields):
        advice.append(
            f"No record says what a good answer is for {', '.join(fields)}. Add a column with the expected answer, "
            "so that a scorer can compare with it."
        )
    return advice


def _count(some: int, total: int) -> str:
    return (
        "The record expects"
        if total == 1
        else f"All {total} records expect"
        if some == total
        else f"{some} of {total} records expect"
    )


# -------------------------------------------------------- a scorer on real records
@dataclass(frozen=True)
class Trial:
    """``level``: ok | warn (some correct answers fail) | bad (all of them fail) | none (nothing to try it on)."""

    level: str
    message: str
    tried: int = 0
    passed: int = 0
    failures: tuple[dict, ...] = field(default=())  # [{case_id, answer, rationale}], the first few


def trial_file(scorer: ScorerFile, records: list[dict]) -> tuple[ScorerFile | None, list[str]]:
    """The scorer with the records' expected answers as examples that must pass, and their case IDs; a record
    without an expected answer for the field the scorer reads is left out. None: no record is left."""
    criterion = scorer.criterion
    needs = {getattr(criterion, "field", None), *(getattr(criterion, "fields", None) or ())} - {None}
    chosen = [(case_of(r, n), r) for n, r in enumerate(records, 1) if expected_of(r) and needs <= set(expected_of(r))]
    if scorer.kind == "judge":
        chosen = chosen[:TRIAL_JUDGE]
    if not chosen:
        return None, []
    examples = [
        Example(
            expected="pass",
            outputs=expected_of(r),
            inputs=r.get("inputs") or {},
            expectations=r.get("expectations") or {},
        )
        for _, r in chosen
    ]
    return scorer.model_copy(update={"examples": examples}), [case for case, _ in chosen]


def nothing_to_try(scorer: ScorerFile, records: list[dict]) -> Trial:
    if not records:
        return Trial(
            "none",
            "Not tried on your data: this use case has no dataset yet. Upload a sample first, then you see here "
            "whether the scorer accepts your correct answers.",
        )
    named = getattr(scorer.criterion, "field", None)
    return Trial(
        "none",
        f"Not tried on your data: none of your {len(records)} records has an expected answer{f' for {named}' if named else ''}.",
    )


def read_trial(scorer: ScorerFile, cases: list[str], results: list) -> Trial:
    """What ``ScorerChecker`` said about ``trial_file``, in words."""
    failed = [(case, example, r) for case, example, r in zip(cases, scorer.examples, results) if not r.correct]
    tried, wrong = len(results), len(failed)
    shown = tuple(
        {
            "case_id": case,
            "answer": _answer(scorer, example),
            "rationale": r.rationale if scorer.kind == "judge" else "",
        }
        for case, example, r in failed[:SHOWN]
    )
    if not failed:
        return Trial("ok", f"{_tried(tried)} and accepted {'it' if tried == 1 else 'all of them'}.", tried, tried)
    start = f"This scorer would fail {'every one' if wrong == tried and tried > 1 else wrong} of the {tried} correct answers it was tried on"
    return Trial("bad" if wrong == tried else "warn", f"{start}. {_hint(scorer)}", tried, tried - wrong, shown)


def _tried(number: int) -> str:
    return f"Tried on {number} correct answer{'' if number == 1 else 's'} from your dataset"


def _answer(scorer: ScorerFile, example: Example) -> str:
    named = getattr(scorer.criterion, "field", None)
    value = example.outputs.get(named) if named else example.outputs
    return (value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str))[:200]


def _hint(scorer: ScorerFile) -> str:
    kind, pattern = (
        getattr(scorer.criterion, "type", "judge"),
        readable(getattr(scorer.criterion, "pattern", None) or ""),
    )
    where = getattr(scorer.criterion, "field", None) or "the output"
    if kind == "regex_present":
        return (
            f"It wants the same words in every output: {where} must contain “{pattern}”. If the right answer differs per record, "
            "use a scorer that compares with the expected answer instead."
        )
    if kind == "regex_absent":
        return f"It forbids “{pattern}” in {where}, and your own correct answers contain it. Make the pattern narrower, or correct the records."
    if kind == "field_equals":
        return f"It wants one fixed value in {where}. If the right value differs per record, compare with the expected answer instead."
    if kind == "judge":
        return "Either its wording is too strict, or these records are not good examples. Read the reasons below."
    return "Change the rule, or correct the expected answers in the dataset."


# ------------------------------------------------------------ the scorer that fits
@dataclass(frozen=True)
class Suggestion:
    kind: str
    content: str
    explanation: str


def suggest_scorer(records: list[dict], output_fields: Iterable[str], decision_field: str | None) -> Suggestion | None:
    """A scorer that compares with the expected answers, when at least two records have different ones: a rule when
    they are a few categories, a judge when they are text. Its examples are two records of the dataset."""
    for name in (f for f in output_fields if f != decision_field):
        known = [
            (r, expected_of(r)[name])
            for r in records
            if expected_of(r).get(name) not in (None, "") and not personal_identifiers(r)
        ]
        distinct = Counter(json.dumps(v, sort_keys=True, default=str) for _, v in known)
        if len(distinct) < 2 or 2 * len(known) < len(records):
            continue
        exact = all(not isinstance(v, str) or len(v) <= MAX_CATEGORY for _, v in known) and 2 * len(distinct) <= len(
            known
        )
        record, right = known[0]
        wrong = next(v for _, v in known if v != right)
        return _category(name, record, right, wrong) if exact else _meaning(name, record, right, wrong)
    return None


def _file(kind: str, description: str, part: dict, name: str, record: dict, right: Any, wrong: Any) -> str:
    expectations = {"expected_fields": {name: right}}
    examples = [
        {"expected": verdict, "inputs": record["inputs"], "outputs": {name: value}, "expectations": expectations}
        for verdict, value in (("pass", right), ("fail", wrong))
    ]
    content = {
        "format": FORMAT_V1,
        "name": SUGGESTED,
        "kind": kind,
        "description": description,
        **part,
        "weight": 2,
        "examples": json.loads(json.dumps(examples, default=str)),
    }  # copies: YAML would write shared parts as references
    return yaml.safe_dump(content, sort_keys=False, allow_unicode=True, width=100)


def _category(name: str, record: dict, right: Any, wrong: Any) -> Suggestion:
    return Suggestion(
        "rubric",
        _file(
            "rubric",
            f"The output has the expected answer of each record, such as the right {name}.",
            {"criterion": {"type": "expected_fields"}},
            name,
            record,
            right,
            wrong,
        ),
        f"Fits your data: your records say which {name} is right, from a few fixed values. This rule compares each output "
        "with the expected answer of its own record, letter for letter. No model is needed.",
    )


def _meaning(name: str, record: dict, right: Any, wrong: Any) -> Suggestion:
    instructions = (
        f"Compare one field of an output with the expected answer of the same record.\n\nInput: {{{{ inputs }}}}\n"
        f"Output: {{{{ outputs }}}}\nExpected: {{{{ expectations }}}}\n\n"
        f"Answer true when {name} in the output means the same as {name} under expected_fields. Other wording, capitals or "
        "more detail are fine as long as the meaning is the same. Answer false when it means something else, is missing or "
        "is only partly right. Look at no other field."
    )
    return Suggestion(
        "judge",
        _file(
            "judge",
            f"The output's {name} has the same meaning as the expected answer of its record.",
            {"judge": {"type": "instructions", "instructions": instructions}},
            name,
            record,
            right,
            wrong,
        ),
        f"Fits your data: your records say what the right {name} is, and it differs per record. A second model compares each "
        "output with the expected answer of its own record, so other wording with the same meaning passes.",
    )


# ------------------------------------------------------------- what the studio knows
def use_case_context(label: str, meanings: dict[str, str], records: list[dict]) -> str:
    """The use case in words for the studio: its fields and a few expected answers. Records that may hold a
    personal identifier are left out."""
    parts = [label]
    if meanings:
        parts.append("Meaning of the output fields: " + "; ".join(f"{k} = {v}" for k, v in meanings.items()) + ".")
    answers, size = [], 0
    for record in records:
        expected = expected_of(record)
        text = json.dumps(expected, ensure_ascii=False, default=str)
        if expected and text not in answers and not personal_identifiers(record) and size + len(text) <= CONTEXT_CHARS:
            answers.append(text)
            size += len(text)
        if len(answers) == SHOWN:
            break
    if answers:
        parts.append("Correct outputs of different records, which a scorer must accept: " + " ".join(answers))
    return "\n".join(parts)


# ------------------------------------------------------------------- after a run
def run_findings(criteria: list[dict], template: str | None = None) -> list[dict]:
    """[{level, text}], the most important first. ``criteria``: pass rate per scorer (``criteria_rates``)."""
    found = []
    left = starter_text_left(template or "")
    if left:
        found.append(
            {
                "level": "bad",
                "text": f"The prompt still has starter text that was never filled in: {'; '.join(f'“{part}”' for part in left[:SHOWN])}. The model "
                "can only guess what you want there. Write a new version that says it.",
            }
        )
    for c in criteria:
        rate, cases, name = c.get("pass_rate"), c["cases"], c["criterion"]
        if rate is None or rate >= 1:
            continue
        failed = round(cases * (1 - rate))
        if rate == 0 and cases > 1:
            text = (
                f"{name} failed all {cases} records. When one check fails everything, look at the check and the prompt first, not at "
                "the single answers: open a record, read the reason, and ask whether a correct answer could pass at all."
            )
            found.append({"level": "bad", "text": text})
        elif c["kind"] == "gate":
            found.append(
                {
                    "level": "bad",
                    "text": f"{name} failed {failed} of {cases} records. It is a hard gate: the version cannot pass until "
                    "every record does. Open a record marked as failed to read the reason.",
                }
            )
        elif rate < 0.8:
            found.append(
                {
                    "level": "warn",
                    "text": f"{name} failed {failed} of {cases} records. Open a few of them and look for what they share.",
                }
            )
    return found
