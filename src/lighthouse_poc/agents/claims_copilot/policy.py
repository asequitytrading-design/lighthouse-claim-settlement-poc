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

# the thing claimed, and the person claiming: what a decision can be said about
_MATTER = r"(?:claim|claimant|it|this|benefits?)"  # what can be approved, denied or called fraudulent
_PERSON = r"(?:claimant|policyholder|insured|member|applicant|employee|patient|he|she|they)"
# "not", "no longer", "clearly", "therefore": words that may sit before the outcome
_HOW = r"(?:(?:not|never|no\s+longer|now|also|indeed|thus|therefore|\w+ly)\s+){0,3}"
# "is", "isn't", "will not be", "should therefore be", "has been", "should have been", "cannot be" ...
_BE = (
    r"(?:(?:is|are|was|were)(?:n't)?|(?:has|have|had)(?:n't)?\s+" + _HOW + r"been"
    r"|(?:should|will|would|must|can|could)(?:n't)?\s+" + _HOW + r"(?:have\s+)?(?:be|been)"
    r"|(?:cannot|can't|won't)\s+be)"
)
# a contraction counts after a pronoun only: "claimant's" is a possessive
_PRONOUN = r"(?:(?<=\bit)|(?<=\bhe)|(?<=\bshe)|(?<=\bthey))"
_CONTRACTED = r"(?:'(?:s|re)(?:\s+" + _HOW + r"been)?|'ll\s+" + _HOW + r"be|'ve\s+" + _HOW + r"been)"
# the verb after its subject, written out or contracted ("it's", "they've been")
_VERB = r"(?:\s+" + _BE + r"|" + _PRONOUN + _CONTRACTED + r")"
_MATTER_OUTCOME = (
    r"(?:approved|denied|declined|rejected|payable|eligible|ineligible|fraudulent"
    r"|covered(?!\s+in\s+(?:the\s+)?(?:guidance|guide|checklist|knowledge))"  # where it is written
    r"|(?:valid|invalid)(?!\s+(?:JSON|date|format|input|value|number|entry|code|ID)\b)"
    r"|excluded\s+(?:under|by|from\s+coverage))"
)
_PERSON_OUTCOME = r"(?:entitled|eligible|ineligible|covered)"

DECISIONS = DecisionPolicy(
    subject="claim",
    decider="a human examiner",
    statement=HUMAN_DECIDES,
    decision=re.compile(
        rf"\b{_MATTER}{_VERB}\s+{_HOW}{_MATTER_OUTCOME}\b"
        rf"|\b{_PERSON}{_VERB}\s+{_HOW}{_PERSON_OUTCOME}\b"
        rf"|\b(?:{_PERSON}|claim)\s+(?:(?:does|do)(?:\s+not|n't)\s+|{_HOW})qualif(?:y|ies)(?=\s+for\b|\s*[.!,;]|\s*$)"
        r"|\b(?:has|have)\s+(?:no|an?)\s+entitlement\b"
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
        r"pay(?:out|able|ment)?|entitle\w*|qualif\w*|benefit amount|how much|valid claim|claim valid)\b",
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
