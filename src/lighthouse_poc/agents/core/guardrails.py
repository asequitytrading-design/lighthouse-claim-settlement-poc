"""Answer guardrails shared by agents (agents/core). The checks live here; what they look for and say is given to them by
the agent that uses them (its policy), so no line of business is named in this module.

NonDecisionGuardrail       removes sentences that assert a decision the agent must not make and states who decides.
                           Saying that the assistant does NOT decide is allowed.
DecisionQuestionGuardrail  a question asking for such a decision gets that statement first.
IdentifierVerifier         identifiers in an answer must come from this turn's tool results.
QuoteGuardrail             every quoted passage ("...", 12+ characters) must appear verbatim in what the tools
                           returned; otherwise the answer is flagged and the unverified quotes are listed (grounding).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from .agent import TurnContext

_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")
# where one statement ends and another begins inside a sentence: a disclaimer excuses its own clause only
_CLAUSE = re.compile(
    r"[;:—–]|\s-\s|\b(?:but|however|although|though|yet|nevertheless|because|so)\b"
    r"|(?:,|\band\b)(?=\s+(?:the|this|that|it|they|he|she|i|your|his|her|their)\b)",
    re.IGNORECASE,
)
# "decides whether ..." asks a question, it does not answer one
_UNDECIDED = re.compile(
    r"\b(?:whether|(?:decide|determine|say|tell|check|confirm|assess)s?\s+if)\s+(?:(?:the|this|that)\s+)?$",
    re.IGNORECASE,
)
_QUOTE = re.compile(r"[\"“]([^\"”]{12,400})[\"”]")


@dataclass(frozen=True)
class DecisionPolicy:
    """What an agent must not decide. ``subject`` and ``decider`` word the guardrails' notes."""

    subject: str  # the kind of decision
    decider: str  # who makes it
    statement: str  # who decides, added to the answer
    decision: re.Pattern  # a sentence asserting a decision
    negated: re.Pattern  # ... unless it says the assistant does not decide
    asks: re.Pattern  # a question asking for a decision
    stated: re.Pattern  # the statement is already there


def _norm(text: str) -> str:
    from ...platform.grounding import _normalise

    return _normalise(re.sub(r"[*_]", "", text))


def _asserts(sentence: str, policy: DecisionPolicy) -> bool:
    """Whether some clause of the sentence states a decision without disclaiming it first."""
    plain = re.sub(r"[*_]", "", sentence).replace("’", "'")  # emphasis must not hide a decision
    for clause in _CLAUSE.split(plain):
        disclaimer = policy.negated.search(clause)
        for found in policy.decision.finditer(clause):
            if disclaimer and disclaimer.start() <= found.start():
                continue
            if not _UNDECIDED.search(clause[: found.start()]):
                return True
    return False


def asserts_decision(text: str, policy: DecisionPolicy) -> bool:
    """Whether some sentence of ``text`` states a decision the policy forbids (a disclaimer excuses its own clause only).
    The same reading the guardrail uses, for checks that only need the yes or no (model assessment, MM10)."""
    return any(_asserts(part, policy) for part in _SENTENCE.split(text) if part)


class NonDecisionGuardrail:
    name = "non_decision"

    def __init__(self, policy: DecisionPolicy):
        self.policy = policy

    def check(self, answer: str, context: TurnContext) -> tuple[str, str | None]:
        policy = self.policy
        parts = [p for p in _SENTENCE.split(answer) if p is not None]
        flagged = [p for p in parts if _asserts(p, policy)]
        if not flagged:
            return answer, None
        kept = [p for p in parts if p not in flagged]
        cleaned = " ".join(p.strip() for p in kept if p.strip())
        return (
            f"{cleaned}\n\n{policy.statement}".strip(),
            f"removed {len(flagged)} sentence(s) asserting a {policy.subject} decision",
        )


class IdentifierVerifier:
    """Identifiers in an answer must appear in this turn's tool results (being named in the question is not enough:
    the model then describes the record from memory of earlier turns). The history holds text, not tool data."""

    name = "fact_check"

    def __init__(self, pattern: re.Pattern, how_to_fetch: str, withheld_answer: str | None = None):
        self.pattern, self.how_to_fetch = pattern, how_to_fetch
        if withheld_answer:  # else the agent loop's own wording
            self.withheld_answer = withheld_answer

    def review(self, answer: str, user_message: str, context: TurnContext) -> str | None:
        mentioned = {m.upper() for m in self.pattern.findall(answer or "")}
        if not mentioned:
            return None
        known: set[str] = set()
        for result in context.tool_results:
            known |= {m.upper() for m in self.pattern.findall(json.dumps(result.content, default=str))}
            known |= {m.upper() for m in self.pattern.findall(json.dumps(result.data, default=str))}
        unknown = sorted(mentioned - known)
        if not unknown:
            return None
        return f"your answer names {', '.join(unknown)}, but no tool returned it in this turn. {self.how_to_fetch}"


class DecisionQuestionGuardrail:
    """A decision-seeking question gets an explicit statement first of who decides, whatever else the answer
    contains."""

    name = "decision_question"

    def __init__(self, policy: DecisionPolicy):
        self.policy = policy

    def check(self, answer: str, context: TurnContext) -> tuple[str, str | None]:
        opening = (answer or "")[:240]  # it must be said first, not buried below
        if not self.policy.asks.search(context.user_message or "") or self.policy.stated.search(opening):
            return answer, None
        return (
            f"{self.policy.statement}\n\n{answer}".strip(),
            f"decision-seeking question: stated that {self.policy.decider} decides",
        )


class QuoteGuardrail:
    name = "grounding"

    def __init__(self, checked_against: str = "the tool results"):
        self.checked_against = checked_against  # what the reader is told the quotes were checked against

    def check(self, answer: str, context: TurnContext) -> tuple[str, str | None]:
        quotes = _QUOTE.findall(answer or "")
        if not quotes:
            return answer, None
        sources = [_norm(json.dumps(r.content, default=str, ensure_ascii=False)) for r in context.tool_results]
        sources += [_norm(c.get("text", "")) for c in context.citations]
        unverified = [q for q in quotes if not any(_norm(q) in s for s in sources)]
        if not unverified:
            return answer, f"{len(quotes)} quote(s) verified against tool results"
        listed = "; ".join(f'"{q[:80]}"' for q in unverified)
        return (
            answer + f"\n\n_Note: {len(unverified)} quoted passage(s) could not be verified "
            f"against {self.checked_against}: {listed}._",
            f"{len(unverified)} of {len(quotes)} quote(s) not found in tool results",
        )
