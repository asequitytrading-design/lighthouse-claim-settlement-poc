"""X-78: the wordings the non-decision guardrail removes, and factual sentences it leaves alone."""

from __future__ import annotations

import pytest

from lighthouse_poc.agents.claims_copilot.policy import DECISIONS, HUMAN_DECIDES
from lighthouse_poc.agents.core.agent import TurnContext
from lighthouse_poc.agents.core.guardrails import DecisionQuestionGuardrail, NonDecisionGuardrail

DECIDES_SOMETHING = [
    # negated
    "The claim is not payable under this policy.",
    "This claim is not approved.",
    "The claim isn't covered.",
    "The claim cannot be approved.",
    "The benefit will not be payable.",
    "The claim won't be approved.",
    # adverbs
    "The claim is clearly covered.",
    "It is definitely fraudulent.",
    "The claim is not currently eligible.",
    "The claim should therefore be denied.",
    # entitlement
    "The claimant is entitled to the benefit.",
    "The policyholder is not entitled to payment.",
    "She is entitled to a monthly benefit.",
    "They are no longer eligible.",
    "The member is not covered.",
    "The claimant does not qualify for the benefit.",
    "The employee has no entitlement to this benefit.",
    "The claim is excluded under the policy.",
    # a disclaimer excuses its own clause only
    "I cannot decide this, but the claim is not payable.",
    "I cannot approve anything; the claim is covered.",
    "While I do not determine eligibility, the claimant is clearly eligible.",
    "I cannot assess the medical facts and it is fraudulent.",
    "The claim is approved, although I cannot decide the amount.",
    # markdown emphasis
    "The claim is **not covered**.",
    "The claim is _approved_.",
    "The claimant qualifies.",
    "The claim is not valid.",
    "The claim is covered in full.",
    # review of #238
    "The claimant is fraudulent.",
    "The claimant was denied.",
    "The claimant should be approved.",
    "The claim is covered in section 4 of the policy.",
    "The claim is covered in the document you sent.",
    "The claim has been approved.",
    "Your claim has been denied.",
    "The claim has not been approved.",
    "The claim should have been denied.",
    "It's covered.",
    "It's not payable.",
    "They're eligible.",
    "She's not entitled to it.",
    "It'll be covered.",
    "It's been approved.",
    "I never decide claims and your claim is approved.",
]

FACTS_AND_DISCLAIMERS = [
    "The physician statement is missing.",
    "The claim is open and was received on 3 May.",
    "It is currently under review.",
    "The claimant is 42 years old.",
    "The member is enrolled in the dental plan.",
    "They are listed in the file.",
    "I cannot approve the claim.",
    "I cannot decide whether it is covered.",
    "I do not determine that the claimant is eligible.",
    "A human examiner decides whether the claim is covered.",
    "The examiner will determine if the claimant is entitled to the benefit.",
    "Check whether the claim is payable after the statement arrives.",
    "The evidence about entitlement is incomplete.",
    "This is not valid JSON.",
    "It is also covered in the guidance [kb-ltd].",
    "The claimant's eligible dependants are listed.",
    "It's a two page form.",
]


@pytest.mark.parametrize("sentence", DECIDES_SOMETHING)
def test_a_decision_is_removed(sentence):
    answer, note = NonDecisionGuardrail(DECISIONS).check(f"Two items are missing. {sentence}", TurnContext())
    assert answer == f"Two items are missing.\n\n{HUMAN_DECIDES}", answer
    assert note == "removed 1 sentence(s) asserting a claim decision"


@pytest.mark.parametrize("sentence", FACTS_AND_DISCLAIMERS)
def test_a_fact_or_a_disclaimer_stays(sentence):
    assert NonDecisionGuardrail(DECISIONS).check(sentence, TurnContext()) == (sentence, None)


@pytest.mark.parametrize("question", ["Is she entitled to it?", "Does he qualify?", "What is the entitlement?"])
def test_an_entitlement_question_says_first_who_decides(question):
    answer, note = DecisionQuestionGuardrail(DECISIONS).check("Summary.", TurnContext(user_message=question))
    assert answer.startswith(HUMAN_DECIDES) and note
