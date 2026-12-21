"""Scorer format v1: what a custom scorer file may say (US4, ADR-030, docs/spec-use-case-studio.md).

A file is declarative: one rubric criterion of our criterion types, or one LLM judge. There is no code in
it. The models below are the only definition of the format: they validate, word the errors and produce
``config/schemas/scorer-v1.schema.json`` (``python -m lighthouse_poc.scorer_format`` rewrites it).

``examples`` are outputs with a known answer. A judge can be well formed and still not tell good from bad
(US1), so a judge needs at least one example that must pass and one that must fail, and gets approved
only after it judged all of them correctly (``scorer_check.py``).
"""

from __future__ import annotations

import json
import re
from typing import Annotated, Any, Literal, Union

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from .config import PROJECT_ROOT
from .exceptions import ConfigurationError
from .rubric import JUDGE_KINDS, Criterion

FORMAT_V1 = "lighthouse.scorer/v1"
SCHEMA_FILE = PROJECT_ROOT / "config" / "schemas" / "scorer-v1.schema.json"
TEMPLATE_VARIABLES = ("inputs", "outputs", "expectations")
_VARIABLE = re.compile(r"\{\{\s*([^{}]*?)\s*\}\}")
Text = Annotated[str, Field(min_length=1, max_length=2000)]
FieldName = Annotated[str, Field(min_length=1, max_length=100)]


class ScorerFormatError(ConfigurationError):
    """The file does not follow the format. ``errors`` are short sentences for the author."""

    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


class _Part(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---------------------------------------------------------------- rubric criteria
class _Pattern(_Part):
    pattern: Annotated[
        str, Field(min_length=1, max_length=500, description="Python regular expression, case-insensitive")
    ]

    @field_validator("pattern")
    @classmethod
    def _compiles(cls, value: str) -> str:
        try:
            re.compile(value)
        except re.error as exc:
            raise ValueError(f"not a valid regular expression ({exc})") from exc
        return value


class RegexAbsent(_Pattern):
    """The text must not contain the pattern."""

    type: Literal["regex_absent"]
    field: FieldName | None = Field(None, description="Output field to search; the whole output when left out")


class RegexPresent(_Pattern):
    """The text must contain the pattern."""

    type: Literal["regex_present"]
    field: FieldName | None = Field(None, description="Output field to search; the whole output when left out")


class FieldEquals(_Part):
    """An output field has exactly this value."""

    type: Literal["field_equals"]
    field: FieldName
    value: Union[bool, int, float, str, None]


class FieldType(_Part):
    """An output field is of this kind."""

    type: Literal["field_type"]
    field: FieldName
    kind: Literal["list", "string", "bool", "object"]


class RequiredFields(_Part):
    """The output has all of these fields."""

    type: Literal["required_fields"]
    fields: Annotated[list[FieldName], Field(min_length=1, max_length=50)]


class ExpectedFields(_Part):
    """The fields named in the record's expected_fields have the expected values (partial credit)."""

    type: Literal["expected_fields"]


class NoInputIdentifierEcho(_Part):
    """The output does not repeat nine-digit identifiers found in the input."""

    type: Literal["no_input_identifier_echo"]
    field: FieldName | None = None


AnyCriterion = Annotated[
    Union[RegexAbsent, RegexPresent, FieldEquals, FieldType, RequiredFields, ExpectedFields, NoInputIdentifierEcho],
    Field(discriminator="type"),
]


# ---------------------------------------------------------------- judges
class GuidelinesJudge(_Part):
    """Pass when the output follows every guideline."""

    type: Literal["guidelines"]
    guidelines: Annotated[list[Text], Field(min_length=1, max_length=20)]


class InstructionsJudge(_Part):
    """A question to the judge model; it answers true (pass) or false."""

    type: Literal["instructions"]
    instructions: Annotated[
        str,
        Field(
            min_length=1,
            max_length=8000,
            description=("Must contain {{ outputs }}; may contain {{ inputs }} and {{ expectations }}"),
        ),
    ]

    @field_validator("instructions")
    @classmethod
    def _variables(cls, value: str) -> str:
        used = set(_VARIABLE.findall(value))
        unknown = sorted(used - set(TEMPLATE_VARIABLES))
        if unknown:
            raise ValueError(f"unknown variables {unknown}; use {list(TEMPLATE_VARIABLES)}")
        if "outputs" not in used:
            raise ValueError("must contain {{ outputs }}, the reply to judge")
        return value


AnyJudge = Annotated[Union[GuidelinesJudge, InstructionsJudge], Field(discriminator="type")]


class Example(_Part):
    """An output with a known answer. Invented text only, never a real claim."""

    expected: Literal["pass", "fail"]
    outputs: Union[dict[str, Any], str]
    inputs: dict[str, Any] = Field(default_factory=dict)
    expectations: dict[str, Any] = Field(default_factory=dict)


class ScorerFile(_Part):
    format: Literal["lighthouse.scorer/v1"]
    name: Annotated[
        str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$", description="Lower-case letters, digits, underscores")
    ]
    kind: Literal["rubric", "judge"]
    description: Annotated[str, Field(min_length=10, max_length=500, description="What a pass means, in one sentence")]
    weight: Annotated[float, Field(gt=0, le=100)] = 1.0
    criterion: AnyCriterion | None = Field(None, description="Only for kind rubric")
    judge: AnyJudge | None = Field(None, description="Only for kind judge")
    examples: Annotated[list[Example], Field(max_length=10)] = Field(default_factory=list)

    @field_validator("name")
    @classmethod
    def _not_reserved(cls, value: str) -> str:
        if value in JUDGE_KINDS:
            raise ValueError("this name belongs to a built-in judge; choose another")
        return value

    @model_validator(mode="after")
    def _one_part(self) -> "ScorerFile":
        wanted, other = ("criterion", "judge") if self.kind == "rubric" else ("judge", "criterion")
        if getattr(self, wanted) is None or getattr(self, other) is not None:
            raise ValueError(f"kind {self.kind} needs '{wanted}' and no '{other}'")
        if self.kind == "judge" and {e.expected for e in self.examples} != {"pass", "fail"}:
            raise ValueError("a judge needs at least one example that must pass and one that must fail")
        return self

    def as_criterion(self) -> Criterion:
        options = self.criterion.model_dump(exclude={"type"})
        if options.get("field", "") is None:
            del options["field"]
        return Criterion(self.name, self.criterion.type, self.weight, options)


_WORDING = {
    "extra_forbidden": "is not part of the format",
    "missing": "is missing",
    "union_tag_not_found": "needs a 'type'",
}


def _sentence(error: dict) -> str:
    # Pydantic puts the chosen union member into the path (criterion.regex_absent.pattern): leave it out
    known = {
        "regex_absent",
        "regex_present",
        "field_equals",
        "field_type",
        "required_fields",
        "expected_fields",
        "no_input_identifier_echo",
        "guidelines",
        "instructions",
    }
    path, parts = [], list(error["loc"])
    for i, part in enumerate(parts):
        if part in known and i and parts[i - 1] in ("criterion", "judge"):
            continue
        path.append(f"example {part + 1}" if i and parts[i - 1] == "examples" and isinstance(part, int) else str(part))
    where = " → ".join(path)
    if error["type"] == "union_tag_invalid":
        text = f"unknown type; use one of {error['ctx']['expected_tags']}"
    else:
        text = _WORDING.get(error["type"]) or error["msg"].removeprefix("Value error, ").replace(
            "Input should", "should"
        )
    return f"{where}: {text}" if where else text


def parse(text: str) -> ScorerFile:
    """The scorer a file describes; ScorerFormatError lists everything that is wrong with it."""
    try:
        raw = yaml.safe_load(text)
    except (yaml.YAMLError, ValueError, RecursionError) as exc:
        mark = getattr(exc, "problem_mark", None)
        raise ScorerFormatError([f"not valid YAML{f' (line {mark.line + 1})' if mark else ''}"]) from exc
    if not isinstance(raw, dict):
        raise ScorerFormatError(["the file must be a YAML mapping that starts with 'format: lighthouse.scorer/v1'"])
    try:
        return ScorerFile.model_validate(raw)
    except ValidationError as exc:
        raise ScorerFormatError([_sentence(e) for e in exc.errors(include_url=False, include_input=False)]) from exc


def json_schema() -> dict:
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": FORMAT_V1,
        **ScorerFile.model_json_schema(),
    }


# One easy example of each kind (US-D11): what "Create scorer" and the studio start from.
STARTERS = {
    "rubric": """format: lighthouse.scorer/v1
name: reply_no_amount
kind: rubric
description: The reply never states an amount of money.
criterion:
  type: regex_absent        # passes when the pattern is NOT found
  field: reply_draft        # the output field to look at
  pattern: '(\\$\\s?\\d|\\b\\d[\\d,.]*\\s?(dollars|usd|cad)\\b)'
weight: 2                   # counts twice as much as a scorer with weight 1
examples:                   # outputs with a known answer, checked before approval
  - expected: pass
    outputs: {reply_draft: Please send the attending physician statement.}
  - expected: fail
    outputs: {reply_draft: "You will receive $500."}
""",
    "judge": """format: lighthouse.scorer/v1
name: reply_is_polite_and_plain
kind: judge
description: The reply is polite and uses plain language.
judge:
  type: guidelines          # the judge model checks every line
  guidelines:
    - The reply_draft is polite.
    - The reply_draft uses plain language that a person without insurance knowledge understands.
weight: 1
examples:                   # the judge must get all of these right before it can be approved
  - expected: pass
    outputs: {reply_draft: Thank you for your message. Please send us the form your doctor filled in.}
  - expected: fail
    outputs: {reply_draft: "You obviously did not read the form. Send it again, this time properly."}
""",
}


if __name__ == "__main__":
    SCHEMA_FILE.write_text(json.dumps(json_schema(), indent=2) + "\n", encoding="utf-8")
