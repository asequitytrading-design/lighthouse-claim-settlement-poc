"""One easy rubric criterion and one easy LLM judge with an explanation (US-D11): where the studio starts,
and what it falls back to when the model cannot write a valid draft. No model call."""
from __future__ import annotations

from dataclasses import dataclass

from ...scorer_format import STARTERS, ScorerFormatError, parse

EXAMPLE_FIELD = "reply_draft"                    # the output field the published starters look at
EXPLANATIONS = {
    "rubric": "A rubric criterion is a fixed rule: the platform checks it itself, without a model, so the same answer "
              "always gets the same score. This one looks for an amount of money in {where} and passes when there is "
              "none. The weight says how much it counts next to the other scorers. The examples are answers you "
              "already know the result of; the rule must get them right before it can be approved.",
    "judge": "An LLM judge is for what a fixed rule cannot see, such as tone. A second model reads {where} and "
             "says for every line of the guidelines whether it is met. Judges can be wrong, so this one must first "
             "tell its passing example from its failing one. Keep each guideline to one thing that can be checked.",
}


@dataclass(frozen=True)
class Starter:
    kind: str                                    # rubric | judge
    content: str                                 # scorer format v1
    explanation: str


def _field(output_fields: list[str], decision_field: str | None) -> str | None:
    """The field most likely to hold text for a person; None: look at the whole output."""
    texts = [f for f in output_fields if f != decision_field]
    likely = [f for f in texts if any(word in f for word in ("reply", "summary", "draft", "message", "text", "letter"))]
    return next(iter(likely or texts), None)


def starter(kind: str, output_fields: list[str], decision_field: str | None = None) -> Starter:
    """The starter for this use case's output fields."""
    field, published = _field(output_fields, decision_field), STARTERS[kind]
    if field is None:
        text = "\n".join(line for line in published.splitlines() if not line.startswith(f"  field: {EXAMPLE_FIELD}")) + "\n"
        text = text.replace(f"The {EXAMPLE_FIELD}", "The reply")
    else:
        text = published.replace(EXAMPLE_FIELD, field)
    try:
        parse(text)
    except ScorerFormatError:                    # a field name that YAML reads differently
        field, text = EXAMPLE_FIELD, published
    return Starter(kind, text, EXPLANATIONS[kind].format(where=field or "the reply"))
