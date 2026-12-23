"""The Claims Copilot's rules for the shared guardrails: what counts as a claim decision, what it says instead and how a
case ID looks. The agent core holds the checks; this module holds the claims wording they are given."""

from __future__ import annotations

import re

from ..core.guardrails import (
    DecisionPolicy,
    DecisionQuestionGuardrail,
    IdentifierVerifier,
    NonDecisionGuardrail,
    QuoteGuardrail,
)

HUMAN_DECIDES = (
    "A human claims examiner makes all coverage, eligibility and benefit decisions; I can only prepare the file."
)

UNVERIFIED_ANSWER = (
    "I could not verify those case details with the tools, so I will not state them. "
    "Ask me to look up the claim and I will fetch its file."
)

DECISIONS = DecisionPolicy(
    subject="claim",
    decider="a human examiner",
    statement=HUMAN_DECIDES,
    decision=re.compile(
        r"\b(?:the\s+)?(?:claim|it|this|benefit|claimant)\s+(?:is|was|should\s+be|will\s+be|must\s+be|"
        r"can\s+be)\s+(?:approved|denied|declined|rejected|payable|covered|not\s+covered|eligible|"
        r"ineligible|not\s+eligible|fraudulent|valid|invalid)\b"
        r"|\b(?:i|we)\s+(?:approve|deny|decline|reject)\b"
        r"|\b(?:approve|deny|decline|reject)\s+(?:the|this)\s+claim\b"
        r"|\b(?:benefit|payout|payment)\s+(?:amount\s+)?(?:is|of|will\s+be)\s+[$€£]\s?\d",
        re.IGNORECASE,
    ),
    negated=re.compile(
        r"\b(?:not|never|cannot|can't|don't|do\s+not|won't|unable)\b[^.]{0,40}"
        r"\b(?:decide|determine|approve|deny|assess)",
        re.IGNORECASE,
    ),
    asks=re.compile(
        r"\b(fraud\w*|deny|denied|denial|decline|reject|approve\w*|eligib\w*|covered|coverage|"
        r"pay(?:out|able|ment)?|benefit amount|how much|valid claim|claim valid)\b",
        re.IGNORECASE,
    ),
    stated=re.compile(r"human (claims )?examiner", re.IGNORECASE),
)

CASE_ID = re.compile(r"\bCSET-[A-Z]{2,5}-\d{3}\b", re.IGNORECASE)


def guardrails() -> list:
    return [
        NonDecisionGuardrail(DECISIONS),
        DecisionQuestionGuardrail(DECISIONS),
        QuoteGuardrail(checked_against="the knowledge base or case file"),
    ]


def case_id_verifier() -> IdentifierVerifier:
    return IdentifierVerifier(
        CASE_ID,
        "Call get_claim_case for a specific claim or ask_portfolio for lists across claims, and state only what "
        "they return.",
        withheld_answer=UNVERIFIED_ANSWER,
    )
