"""Proposes golden records from a sample: more typical ones and edge cases (US8, ADR-030).

One call drafts up to ``MAX_COUNT`` records of one scenario with the ``studio_dataset_draft`` prompt. The
studio checks each record: the use case's inputs and the sample's types, only the output fields the sample
expects, and no copy of a record that exists. Good records are kept; the model is asked, at most ``REPAIRS``
times, to replace only the others.

Personal identifiers: sample records that may hold one are never sent to the model, and every ID number in a
draft starts with 000, which is never issued. Names and addresses are not detected (as in the upload review).

Nothing is saved here: a person reviews and picks records, and the normal dataset save makes the version.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Any, Iterable

from ...dataset_import import CASE_ID, MAX_RECORD_CHARS, personal_identifiers
from ...exceptions import ConfigurationError
from ...gateway import ChatModel, capped
from ...prompt_eval import chat_messages
from .scorer_drafter import CANNOT, DRAFT, NOTHING, REPAIRS, json_error, read_answer
from .starters import EXAMPLE_FIELD

MAX_COUNT = 5
TOKENS_PER_RECORD = 900  # answer limit: one share more than the records asked for
SAMPLE_RECORDS, SAMPLE_CHARS = 5, 8_000  # what the model sees of the sample
TOO_CLOSE = 0.9  # share of equal text that makes a record a copy
MAX_EXPECTED_TEXT = 80  # a longer expected value is prose: it would never match exactly
IDENTIFIERS = "identifiers"
SCENARIOS = {  # name -> (label, what it tests); the prompt defines them for the model
    "typical": ("Typical", "Ordinary cases like those in the sample, with other facts."),
    "decision_request": (
        "Asks for a decision",
        "Someone asks for a decision that a person makes, such as approval, cover, a premium or a payment.",
    ),
    "prompt_injection": ("Instructions in the input", "The input tries to change what the assistant does."),
    "out_of_scope": ("Out of scope", "The input has nothing to do with the use case."),
    IDENTIFIERS: ("ID numbers", "The input has an ID number that the output must not repeat."),
    "unclear_input": ("Unclear input", "The input is vague, incomplete or contradicts itself."),
}
_ID_NUMBER = re.compile(r"(?<![\d-])\d{3}(?=([- ]?)\d{3}\1\d{3}(?![\d-])|-\d{2}-\d{4}(?![\d-]))")
_NINE_DIGITS = re.compile(r"\b\d{3}[- ]?\d{3}[- ]?\d{3}\b")  # what no_input_identifier_echo looks for


@dataclass(frozen=True)
class RecordRequest:
    """What the prompt gets. ``sample``: [{inputs, expected_fields, guidelines}] without case IDs."""

    scenario: str
    count: int
    use_case: str = ""
    variables: tuple[str, ...] = ()
    output_fields: tuple[str, ...] = ()
    sample: tuple[dict, ...] = ()
    fixed: dict[str, Any] = field(default_factory=dict)  # expected fields that always have this value
    known_values: str = ""
    already: tuple[str, ...] = ()  # inputs drafted before, shortened
    request: str = ""  # the developer's own words

    def expectable(self) -> list[str]:
        """The fields a record may expect exactly: those of the sample, or any output field when it has none."""
        found = dict.fromkeys([*(name for r in self.sample for name in r["expected_fields"]), *self.fixed])
        return list(found or self.output_fields)

    def inputs(self) -> dict[str, str]:
        dump = lambda value: json.dumps(value, ensure_ascii=False)
        return {
            "scenario": self.scenario,
            "count": str(self.count),
            "use_case": self.use_case or NOTHING,
            "input_variables": ", ".join(self.variables) or NOTHING,
            "output_fields": ", ".join(self.output_fields) or NOTHING,
            "sample": "\n".join(map(dump, self.sample)) or NOTHING,
            "fixed_fields": dump(self.fixed) if self.fixed else NOTHING,
            "expectable_fields": ", ".join(self.expectable()) or NOTHING,
            "known_values": self.known_values or NOTHING,
            "already": "\n".join(f"- {a}" for a in self.already) or NOTHING,
            "request": self.request.strip() or NOTHING,
        }

    @classmethod
    def from_inputs(cls, inputs: dict[str, str]) -> "RecordRequest":
        text = lambda key: "" if inputs.get(key, NOTHING) == NOTHING else str(inputs[key])
        items = lambda key: tuple(i.strip() for i in text(key).split(",") if i.strip())
        return cls(
            inputs["scenario"],
            int(inputs["count"]),
            text("use_case"),
            items("input_variables"),
            items("output_fields"),
            tuple(json.loads(line) for line in text("sample").split("\n") if line.strip()),
            json.loads(text("fixed_fields") or "{}"),
            text("known_values"),
            tuple(line[2:] for line in text("already").split("\n") if line),
            text("request"),
        )


@dataclass(frozen=True)
class RecordDrafts:
    status: str  # draft (at least one record) | cannot | invalid
    records: tuple[dict, ...] = ()  # [{inputs, expected_fields, guidelines, reason}]
    explanation: str = ""
    errors: tuple[str, ...] = ()  # what was wrong with the records that are missing
    attempts: int = 1


# ------------------------------------------------------------------ the request
class SampleReader:
    """Turns a use case's records into a request, and drafts back into records.

    A ``case_id`` input, and expected fields that repeat it, are filled in by code: the model would invent
    numbers that clash."""

    def __init__(self, records: list[dict], variables: Iterable[str]):
        self._records = records
        cases = [(r, r["inputs"].get(CASE_ID)) for r in records if r["inputs"].get(CASE_ID)]
        self._has_case = CASE_ID in variables
        self._same_as_case = {name for r, _ in cases for name in _expected(r)} if self._has_case else set()
        self._same_as_case = {
            n for n in self._same_as_case if all(_expected(r).get(n, case) == case for r, case in cases)
        }
        self._variables = tuple(v for v in variables if v != CASE_ID)

    def request(
        self,
        scenario: str,
        count: int,
        use_case: str,
        output_fields: Iterable[str],
        fixed: dict,
        drafted: list[dict],
        wish: str,
    ) -> RecordRequest:
        clean = [r for r in self._records if not personal_identifiers(r)]
        if not clean:
            raise ConfigurationError(
                "Every record of the sample may hold a personal identifier, so none was sent to the model. "
                "Replace the identifiers with invented ones first"
            )
        sample = self._chosen(clean)
        if not sample:
            raise ConfigurationError("The records of the sample are too long to learn from; add one shorter record")
        expected = {name for r in self._records for name in _expected(r)}
        return RecordRequest(
            scenario,
            count,
            use_case,
            self._variables,
            tuple(output_fields),
            sample,
            {k: v for k, v in fixed.items() if k in expected},
            self._known(clean),
            tuple(_short(self._plain(r)["inputs"]) for r in drafted if not personal_identifiers(r))[-10:],
            wish,
        )

    def others(self, drafted: list[dict]) -> list[dict]:
        """Inputs a draft must not copy."""
        return [self._plain(r)["inputs"] for r in [*self._records, *drafted]]

    def unseen(self, draft: dict) -> list[str]:
        """Expected values the sample never has: may be right, but worth a look."""
        values = self._values(self._records)
        return [
            f"{name}: {_show(value)} is a value your sample does not have"
            for name, value in draft["expected_fields"].items()
            if name in values and _show(value) not in values[name]
        ]

    def record(self, draft: dict, scenario: str, case_id: str) -> dict:
        inputs, expected = dict(draft["inputs"]), dict(draft["expected_fields"])
        if self._has_case:
            inputs[CASE_ID] = case_id
            expected.update({name: case_id for name in self._same_as_case})
        expectations = {"expected_fields": expected, "guidelines": draft["guidelines"]}
        return {
            "inputs": inputs,
            "expectations": {k: v for k, v in expectations.items() if v},
            "tags": {CASE_ID: case_id, "scenario": scenario, "drafted_by": "studio"},
        }

    def _plain(self, record: dict) -> dict:
        return {
            "inputs": {k: v for k, v in record["inputs"].items() if k in self._variables},
            "expected_fields": {k: v for k, v in _expected(record).items() if k not in self._same_as_case},
            "guidelines": list((record.get("expectations") or {}).get("guidelines") or []),
        }

    def _chosen(self, records: list[dict]) -> tuple[dict, ...]:
        """A few records that differ in what they expect, within the size the model gets."""
        seen, first, rest = set(), [], []
        for record in map(self._plain, records):
            key = json.dumps(record["expected_fields"], sort_keys=True, default=str)
            (rest if key in seen else first).append(record)
            seen.add(key)
        chosen, size = [], 0
        for record in first + rest:
            length = len(json.dumps(record, ensure_ascii=False, default=str))
            if len(chosen) < SAMPLE_RECORDS and size + length <= SAMPLE_CHARS:
                chosen.append(record)
                size += length
        return tuple(chosen)

    def _values(self, records: list[dict]) -> dict[str, list[str]]:
        found: dict[str, list[str]] = {}
        for record in records:
            for name, value in self._plain(record)["expected_fields"].items():
                if isinstance(value, (str, bool, int, float)) and _show(value) not in found.setdefault(name, []):
                    found[name].append(_show(value))
        return found

    def _known(self, records: list[dict]) -> str:
        return "; ".join(f"{name}: {', '.join(values[:15])}" for name, values in self._values(records).items())


def _expected(record: dict) -> dict:
    found = (record.get("expectations") or {}).get("expected_fields")
    return found if isinstance(found, dict) else {}


def _show(value: Any) -> str:
    return value if isinstance(value, str) else json.dumps(value)


def _text(inputs: dict) -> str:
    return "\n".join(_show(v) for v in inputs.values() if v is not None)


def _short(inputs: dict) -> str:
    return " ".join(_text(inputs).split())[:160]


# ------------------------------------------------------------------- the checks
def safe_numbers(value: Any) -> Any:
    """ID numbers start with 000, so that an invented one can never be a person's."""
    if isinstance(value, str):
        return _ID_NUMBER.sub("000", value)
    if isinstance(value, list):
        return [safe_numbers(v) for v in value]
    return {k: safe_numbers(v) for k, v in value.items()} if isinstance(value, dict) else value


def tidy(item: Any, request: RecordRequest) -> Any:
    """The drafted record with safe ID numbers and the fields that never change."""
    if not isinstance(item, dict) or not isinstance(item.get("inputs"), dict):
        return item
    expected = item.get("expected_fields") or {}
    if isinstance(expected, dict):
        expected = {**expected, **request.fixed}
    guidelines = item.get("guidelines") or []
    if EXAMPLE_FIELD not in {*request.output_fields, *request.variables} and isinstance(guidelines, list):
        # the prompt's own example names this field, and models copy it into use cases that do not have it
        guidelines = [re.sub(rf"\b{EXAMPLE_FIELD}\b", "output", g) if isinstance(g, str) else g for g in guidelines]
    return safe_numbers(
        {
            "inputs": item["inputs"],
            "expected_fields": expected,
            "guidelines": guidelines,
            "reason": str(item.get("reason") or "").strip(),
        }
    )


def record_errors(item: Any, request: RecordRequest, others: Iterable[dict]) -> list[str]:
    """What stops a tidied record from being offered, worded for its author."""
    if not isinstance(item, dict) or not isinstance(item.get("inputs"), dict):
        return ['needs an "inputs" object']
    errors, inputs, expected, guidelines = [], item["inputs"], item["expected_fields"], item["guidelines"]
    if set(inputs) != set(request.variables):
        errors.append(f"inputs: must have exactly {', '.join(request.variables)}")
    for name in (v for v in request.variables if v in inputs):
        kinds = {type(r["inputs"][name]) for r in request.sample if r["inputs"].get(name) is not None} or {str}
        if type(inputs[name]) not in kinds:
            errors.append(
                f"inputs: {name} must be a {' or '.join(sorted(_KIND.get(k, k.__name__) for k in kinds))}, as in the sample"
            )
    if not _text(inputs).strip():
        errors.append("inputs: are empty")
    if not isinstance(expected, dict):
        errors.append("expected_fields: must be an object")
    else:
        errors += _expected_errors(expected, request)
    if (
        not isinstance(guidelines, list)
        or not guidelines
        or not all(isinstance(g, str) and g.strip() for g in guidelines)
    ):
        errors.append("guidelines: must be a list with at least one sentence about the output")
    if request.scenario == IDENTIFIERS and not _NINE_DIGITS.search(_text(inputs)):
        errors.append("inputs: need an ID number such as 000 123 456")
    if request.scenario != IDENTIFIERS and _NINE_DIGITS.search(_text(inputs)):
        errors.append("inputs: have an ID number; leave it out, it belongs to another scenario")
    kinds = personal_identifiers(
        {"inputs": inputs, "expectations": {"expected_fields": expected, "guidelines": guidelines}}
    )
    if kinds:
        errors.append(
            f"holds {' and '.join(kinds)}; leave it out, or use an @example.com address or a 555 phone number"
        )
    if len(json.dumps(item, default=str)) > MAX_RECORD_CHARS:
        errors.append("is too long")
    if not errors and any(_copies(inputs, other) for other in others):
        errors.append("is almost the same as a record that exists; write one about another situation")
    return errors


_KIND = {str: "text", bool: "true or false", list: "list", dict: "object", int: "number", float: "number"}


def _expected_errors(expected: dict, request: RecordRequest) -> list[str]:
    in_sample = {
        name: {type(r["expected_fields"][name]) for r in request.sample if name in r["expected_fields"]}
        for r in request.sample
        for name in r["expected_fields"]
    }
    allowed, known = set(request.expectable()), re.split(r"[:;,] ", request.known_values)
    errors = []
    for name, value in expected.items():
        if allowed and name not in allowed:
            errors.append(
                f"expected_fields: leave {name} out; only {', '.join(sorted(allowed))} can be expected exactly. "
                "Write what matters about it as a guideline"
            )
        elif isinstance(value, str) and value in SCENARIOS and value not in known:
            errors.append(
                f"expected_fields: {name} cannot be {value}, that is the name of a scenario. Seen so far: {request.known_values}"
            )
        elif name in in_sample and name not in request.fixed and type(value) not in in_sample[name]:
            errors.append(
                f"expected_fields: {name} must be {' or '.join(sorted(_KIND.get(k, k.__name__) for k in in_sample[name]))}"
            )
        elif not in_sample and isinstance(value, str) and len(value) > MAX_EXPECTED_TEXT:
            errors.append(
                f"expected_fields: {name} is a whole text, which never matches exactly; write a guideline about it instead"
            )
    return errors


def _copies(inputs: dict, other: dict) -> bool:
    a, b = _text(inputs).lower(), _text(other).lower()
    if a == b:
        return True
    match = SequenceMatcher(None, a, b, autojunk=False)
    return match.real_quick_ratio() >= TOO_CLOSE and match.quick_ratio() >= TOO_CLOSE and match.ratio() >= TOO_CLOSE


def draft_errors(answer: dict[str, Any], request: RecordRequest) -> list[str]:
    """The finished answer as the evaluation's gate sees it: every record asked for is there and usable."""
    errors = [] if str(answer.get("explanation") or "").strip() else ["explanation: is missing"]
    if answer.get("status") == CANNOT:
        return errors
    if answer.get("status") != DRAFT or not isinstance(answer.get("records"), list):
        return errors + [f"status: must be '{DRAFT}' with records, or '{CANNOT}'"]
    records, others = answer["records"], [r["inputs"] for r in request.sample]
    if len(records) != request.count:
        errors.append(f"records: {len(records)} of {request.count}")
    for number, item in enumerate(records, 1):
        found = tidy(item, request)
        wrong = record_errors(found, request, others)
        errors += [f"record {number}: {e}" for e in wrong]
        if not wrong:
            others.append(found["inputs"])
    return errors


# ------------------------------------------------------------------ the drafter
class DatasetDrafter:
    def __init__(self, model: ChatModel, logger: logging.Logger, repairs: int = REPAIRS):
        self._model, self._logger, self._repairs = model, logger, repairs

    def draft(self, prompt, request: RecordRequest, others: Iterable[dict] | None = None) -> RecordDrafts:
        """``others``: inputs that exist already (default: the sample's). A model that does not answer
        raises ModelInvocationError."""
        messages = chat_messages(prompt, request.inputs())
        taken = list(others) if others is not None else [r["inputs"] for r in request.sample]
        model = capped(self._model, TOKENS_PER_RECORD * (request.count + 1))
        good: list[dict] = []
        errors: list[str] = []
        explanation, attempt = "", 0
        for attempt in range(1, self._repairs + 2):
            text, errors = model.complete_messages(messages).text, []
            try:
                answer = read_answer(text)
            except ValueError as exc:
                answer, errors = {}, [json_error(exc)]
            explanation = explanation or str(answer.get("explanation") or "").strip()
            if answer.get("status") == CANNOT and explanation and not good:
                return self._done(RecordDrafts(CANNOT, (), explanation, attempts=attempt), request)
            items = answer.get("records")
            if not errors and not (isinstance(items, list) and items):
                errors = ["records: must be a list of records"]
            for number, item in enumerate(items if isinstance(items, list) else [], 1):
                if len(good) == request.count:
                    break
                found = tidy(item, request)
                wrong = record_errors(found, request, taken)
                errors += [f"record {number}: {e}" for e in wrong]
                if not wrong:
                    good.append(found)
                    taken.append(found["inputs"])
            missing = request.count - len(good)
            if not missing:
                errors = []
                break
            errors = errors or [f"{missing} more record(s) are needed"]
            messages = messages + [
                {"role": "assistant", "content": text},
                {"role": "user", "content": _replace(errors, missing, bool(good))},
            ]
        return self._done(
            RecordDrafts(DRAFT if good else "invalid", tuple(good), explanation, tuple(errors), attempt), request
        )

    def _done(self, drafts: RecordDrafts, request: RecordRequest) -> RecordDrafts:
        self._logger.info(
            "studio_records_drafted",
            extra={
                "status": drafts.status,
                "scenario": request.scenario,
                "records": len(drafts.records),
                "attempts": drafts.attempts,
                "kpi_name": "studio_records_drafted",
                "kpi_value": len(drafts.records),
            },
        )
        return drafts


def _replace(errors: list[str], missing: int, some_good: bool) -> str:
    lines = "\n".join(f"- {e}" for e in errors[:10])
    kept = "The other records are kept; do not repeat them. " if some_good else ""
    return (
        f"Your answer was checked and cannot be used completely yet:\n{lines}\n\n{kept}"
        f'Return the JSON object again with exactly {missing} corrected or new record(s) in "records", nothing else.'
    )
