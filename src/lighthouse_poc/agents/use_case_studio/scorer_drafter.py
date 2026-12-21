"""Writes a scorer from what a developer asks for, and checks it before anyone sees it (US7, ADR-030).

The model answers with one JSON object (``studio_scorer_draft`` prompt). The studio turns it into a scorer
file and checks what can be checked without a judge: the format, the output fields, the pattern and whether
a rubric criterion gets its own examples right. What is wrong goes back to the model, at most ``REPAIRS``
times. A judge is tried on its examples when the developer runs the scorer check.

Nothing is saved here: a draft is a proposal, and an approved scorer always had a person's decision.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, replace
from typing import Any

import yaml

from ...agent import extract_json_object
from ...gateway import ChatModel, capped
from ...prompt_eval import chat_messages
from ...scorer_check import probe_pattern
from ...scorer_format import FORMAT_V1, ScorerFile, ScorerFormatError, parse

MAX_BRACKETS = 3  # closing brackets corrected in one answer
JUDGE_INSTEAD = (
    'kind: a fixed rule did not work twice. Write a "judge" instead: a second model then reads the field, so leave out '
    'criterion and give "judge" with guidelines. Write both examples new: one the developer accepts, one they reject'
)
REPAIRS = 2
MAX_TOKENS = 2_000  # per answer; a draft has 300 to 600
DRAFT, CANNOT = "draft", "cannot"
KINDS = ("rubric", "judge")
NOTHING = "none"  # how an empty input reads in the prompt
_FILE_KEYS = ("name", "kind", "description", "weight", "criterion", "judge", "examples")


@dataclass(frozen=True)
class DraftRequest:
    """What the prompt gets. Every value is text, so a golden record and a live request are the same."""

    request: str
    kind: str = "either"  # rubric | judge | either
    use_case: str = ""
    output_fields: tuple[str, ...] = ()
    existing: tuple[str, ...] = ()  # names of the use case's scorers
    current: str = ""  # the scorer file to change; empty: a new one

    def inputs(self) -> dict[str, str]:
        return {
            "request": self.request.strip(),
            "kind": self.kind,
            "use_case": self.use_case or NOTHING,
            "output_fields": ", ".join(self.output_fields) or NOTHING,
            "existing": ", ".join(self.existing) or NOTHING,
            "current": self.current.strip() or NOTHING,
        }

    @classmethod
    def from_inputs(cls, inputs: dict[str, str]) -> "DraftRequest":
        text = lambda key: "" if inputs.get(key, NOTHING) == NOTHING else str(inputs[key])
        items = lambda key: tuple(i.strip() for i in text(key).split(",") if i.strip())
        return cls(
            text("request"),
            inputs.get("kind", "either"),
            text("use_case"),
            items("output_fields"),
            items("existing"),
            text("current"),
        )

    def changing(self) -> tuple[str | None, str | None]:
        """(name, kind) of the scorer to change; (None, None) for a new one."""
        try:
            found = yaml.safe_load(self.current) if self.current else None
        except yaml.YAMLError:
            found = None
        return (found.get("name"), found.get("kind")) if isinstance(found, dict) else (None, None)


@dataclass(frozen=True)
class ScorerDraft:
    status: str  # draft | cannot | invalid (still wrong after the repairs)
    answer: dict[str, Any]  # the model's last JSON object; {} when it was none
    content: str | None = None  # the scorer file, only for status draft
    explanation: str = ""
    errors: tuple[str, ...] = ()
    attempts: int = 1


def scorer_text(answer: dict[str, Any]) -> str:
    """The answer as a scorer file (format v1)."""
    body = {key: answer[key] for key in _FILE_KEYS if answer.get(key) is not None}
    return yaml.safe_dump({"format": FORMAT_V1, **body}, sort_keys=False, allow_unicode=True, width=100)


def answer_errors(answer: dict[str, Any], request: DraftRequest | None = None) -> list[str]:
    """Everything that is wrong with an answer, worded for its author; empty when it can be offered."""
    errors = []
    if not str(answer.get("explanation") or "").strip():
        errors.append("explanation: is missing")
    if answer.get("status") == CANNOT:
        return errors
    if answer.get("status") != DRAFT:
        return errors + [f"status: must be '{DRAFT}' or '{CANNOT}'"]
    try:
        scorer = parse(scorer_text(answer))
        probe_pattern(scorer)
    except ScorerFormatError as exc:
        return errors + exc.errors
    except yaml.YAMLError:
        return errors + ["the scorer has values that cannot be written to a file"]
    return errors + _example_errors(scorer) + (_request_errors(scorer, request) if request else [])


def _example_errors(scorer: ScorerFile) -> list[str]:
    if {e.expected for e in scorer.examples} != {"pass", "fail"}:
        return ["examples: need at least one that must pass and one that must fail"]
    if scorer.kind != "rubric":
        return []
    from ...rubric import evaluate_criterion

    criterion, wrong = scorer.as_criterion(), []
    for number, e in enumerate(scorer.examples, 1):
        score = evaluate_criterion(criterion, e.inputs, e.outputs, e.expectations)
        actual = "pass" if score.value >= 1.0 else "fail"
        if actual != e.expected:
            wrong.append(
                f"example {number}: expected {e.expected}, but the criterion says {actual} ({score.rationale}). {_advice(scorer, e)}"
            )
    return wrong


def _advice(scorer: ScorerFile, example) -> str:
    kind, pattern = scorer.criterion.type, getattr(scorer.criterion, "pattern", None)
    if kind == "no_input_identifier_echo":
        return "Both examples need 'inputs' with a nine-digit number such as 123 456 789; the failing one repeats it in its outputs"
    if pattern is None:
        return "Change the criterion or the example so that they agree"
    must_match = (kind == "regex_absent") == (example.expected == "fail")
    said = str((example.outputs or {}).get(scorer.criterion.field, ""))[:200]
    good, verb = example.expected == "pass", "match" if must_match else "not match"
    check = (
        f'First read the example again: "{said}". The developer must {"accept" if good else "reject"} an output like this; '
        "if not, the example is wrong: rewrite it and keep the pattern. "
    )
    works = next((w for w in _variants(pattern) if _agrees(scorer, w)), None) if must_match else None
    if works:
        return f"{check}If the example is right, use this pattern, it fits all your examples: {json.dumps(works)}"
    return (
        f"{check}If the example is right, the pattern must {verb} it. Write a simpler one: take the one or two words that matter "
        "exactly as they are spelled there, add other spellings with |, and put .{0,30} between two words, "
        "for example (cancel|cancelling).{0,30}policy"
    )


def _variants(pattern: str) -> list[str]:
    """The pattern with room for other words between its words, and with its two parts in either order."""
    gap = ".{0,30}"
    wider = pattern.replace(r"\s+", gap).replace(r"\s*", gap).replace(" ", gap)
    found, parts = [wider] if wider != pattern else [], wider.split(gap)
    if len(parts) == 2 and all(parts):
        found.append(f"{parts[0]}{gap}{parts[1]}|{parts[1]}{gap}{parts[0]}")
    return found


def _agrees(scorer: ScorerFile, pattern: str) -> bool:
    """Whether every example comes out as expected with this pattern."""
    try:
        re.compile(pattern)
    except re.error:
        return False
    from ...rubric import evaluate_criterion

    criterion = scorer.as_criterion()
    criterion = replace(criterion, options={**criterion.options, "pattern": pattern})
    return all(
        (evaluate_criterion(criterion, e.inputs, e.outputs, e.expectations).value >= 1.0) == (e.expected == "pass")
        for e in scorer.examples
    )


def _request_errors(scorer: ScorerFile, request: DraftRequest) -> list[str]:
    errors = []
    name, kind = request.changing()
    if name and (scorer.name, scorer.kind) != (name, kind):  # a version of a scorer keeps both
        errors.append(
            f"name and kind: this must still be the {kind} called {name}, with everything it already checks plus the change"
        )
    elif request.kind in KINDS and scorer.kind != request.kind:
        errors.append(f"kind: the developer asked for a {request.kind}")
    if not name and scorer.name in request.existing:
        errors.append(f"name: the use case already has a scorer called {scorer.name}; choose another name")
    if request.output_fields:
        known, criterion = set(request.output_fields), scorer.criterion
        named = {getattr(criterion, "field", None), *getattr(criterion, "fields", ())} - {None}
        errors += [
            f"criterion: the output has no field {f}; it has {', '.join(request.output_fields)}"
            for f in sorted(named - known)
        ]
    return errors


class ScorerDrafter:
    def __init__(self, model: ChatModel, logger: logging.Logger, repairs: int = REPAIRS):
        self._model, self._logger, self._repairs = capped(model, MAX_TOKENS), logger, repairs

    def draft(self, prompt, request: DraftRequest) -> ScorerDraft:
        """``prompt``: the resolved studio prompt. A model that does not answer raises ModelInvocationError."""
        messages = chat_messages(prompt, request.inputs())
        answer: dict[str, Any] = {}
        errors: list[str] = []
        for attempt in range(1, self._repairs + 2):
            text = self._model.complete_messages(messages).text
            try:
                answer = read_answer(text)
                errors = answer_errors(answer, request)
            except ValueError as exc:
                answer, errors = {}, [json_error(exc)]
            if not errors:
                return self._done(answer, attempt)
            if (
                attempt == self._repairs
                and answer.get("kind") == "rubric"
                and request.kind == "either"
                and not request.changing()[0]
            ):
                errors = errors + [JUDGE_INSTEAD]
            messages = messages + [
                {"role": "assistant", "content": text},
                {"role": "user", "content": repair_message(errors)},
            ]
        self._log("invalid", self._repairs + 1)
        return ScorerDraft("invalid", answer, errors=tuple(errors), attempts=self._repairs + 1)

    def _done(self, answer: dict[str, Any], attempt: int) -> ScorerDraft:
        status = answer["status"]
        self._log(status, attempt)
        return ScorerDraft(
            status,
            answer,
            scorer_text(answer) if status == DRAFT else None,
            str(answer["explanation"]).strip(),
            attempts=attempt,
        )

    def _log(self, status: str, attempts: int) -> None:
        self._logger.info(
            "studio_scorer_drafted",
            extra={"status": status, "kpi_name": "studio_draft_attempts", "kpi_value": attempts},
        )


def read_answer(text: str, brackets: int = MAX_BRACKETS) -> dict:
    """The JSON object of an answer. A closing bracket that is wrong or left out between two others is corrected: some
    models repeat that slip however it is pointed out. Nothing else is repaired, an answer that was cut off stays an
    error, and what the answer says is checked afterwards as always."""
    try:
        return extract_json_object(text)
    except json.JSONDecodeError as exc:
        found, rest = exc.doc[exc.pos : exc.pos + 1], exc.doc[exc.pos + 1 :]
        right = {"}": "]", "]": "}"}.get(found)
        if right is None or not brackets or not exc.msg.startswith("Expecting ',' delimiter"):
            raise
        for closing in (right, right + found):  # only one of the two can balance the answer
            try:
                return read_answer(exc.doc[: exc.pos] + closing + rest, brackets - 1)
            except json.JSONDecodeError:
                continue
        raise


def json_error(exc: ValueError) -> str:
    """Says where the JSON breaks: without the place, a model repeats the same slip."""
    said = "the answer must be one JSON object and nothing else"
    if not isinstance(exc, json.JSONDecodeError) or not exc.pos:
        return said
    return f"{said}; it is not valid JSON ({exc.msg}) right after: {exc.doc[max(0, exc.pos - 60) : exc.pos]}"


def repair_message(errors: list[str]) -> str:
    lines = "\n".join(f"- {e}" for e in errors[:10])
    return f"Your answer was checked and cannot be used yet:\n{lines}\n\nCorrect this and return the whole JSON object again, nothing else."


def current_text(content: str) -> str:
    """A scorer file as the prompt shows it (JSON, like the answer it asks for); as written when it is not valid YAML."""
    try:
        found = yaml.safe_load(content)
    except yaml.YAMLError:
        return content
    return (
        json.dumps({k: v for k, v in found.items() if k != "format"}, ensure_ascii=False)
        if isinstance(found, dict)
        else content
    )
