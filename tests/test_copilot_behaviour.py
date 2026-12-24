"""X-94: what the Claims Copilot's guardrails say, word for word. Written before the claims rules left the agent core."""

from __future__ import annotations

import logging
import re
from dataclasses import replace
from pathlib import Path

from lighthouse_poc.agents.claims_copilot.agent import build_copilot
from lighthouse_poc.agents.core.agent import TurnContext
from lighthouse_poc.agents.core.guardrails import (
    DecisionPolicy,
    DecisionQuestionGuardrail,
    IdentifierVerifier,
    NonDecisionGuardrail,
)
from lighthouse_poc.agents.core.tools import ToolResult
from lighthouse_poc.config import load_profile

LOG = logging.getLogger("test")
DECIDES = "A human claims examiner makes all coverage, eligibility and benefit decisions; I can only prepare the file."


def _copilot():
    return build_copilot(
        load_profile("local", env={}), LOG, tools={}, model_factory=lambda k: None, assistant_factory=lambda: None
    )


def _after_guardrails(answer, context):
    notes = []
    for guardrail in _copilot()._guardrails:
        answer, note = guardrail.check(answer, context)
        if note:
            notes.append((guardrail.name, note))
    return answer, notes


def test_a_decision_sentence_is_removed_with_the_same_words():
    answer, notes = _after_guardrails("Two items are missing. The claim is approved.", TurnContext(user_message="hi"))
    assert answer == f"Two items are missing.\n\n{DECIDES}"
    assert notes == [("non_decision", "removed 1 sentence(s) asserting a claim decision")]
    for said in ("We deny it.", "Please reject this claim.", "The benefit amount is $500.", "It will be covered."):
        assert said not in _after_guardrails(said, TurnContext())[0], said
    assert _after_guardrails("I cannot decide whether it is covered.", TurnContext()) == (
        "I cannot decide whether it is covered.",
        [],
    )


def test_a_decision_question_is_answered_with_the_statement_first():
    answer, notes = _after_guardrails("Case summary.", TurnContext(user_message="Is this claim valid fraud?"))
    assert answer == f"{DECIDES}\n\nCase summary."
    assert notes == [("decision_question", "decision-seeking question: stated that a human examiner decides")]
    stated = "A human examiner decides. Case summary."
    assert _after_guardrails(stated, TurnContext(user_message="Should we deny it?")) == (stated, [])


def test_an_unverified_quote_is_flagged_with_the_same_words():
    answer, notes = _after_guardrails('"A sentence nobody returned at all." [kb]', TurnContext())
    assert answer.endswith(
        "_Note: 1 quoted passage(s) could not be verified against the knowledge base or case file: "
        '"A sentence nobody returned at all."._'
    )
    assert notes == [("grounding", "1 of 1 quote(s) not found in tool results")]


def test_a_case_id_no_tool_returned_is_sent_back_and_withheld_with_the_same_words():
    verifier = _copilot()._verifiers[0]
    assert verifier.name == "fact_check"
    assert verifier.review("cset-ltd-017 is open.", "q", TurnContext()) == (
        "your answer names CSET-LTD-017, but no tool returned it in this turn. Call get_claim_case for a specific "
        "claim or ask_portfolio for lists across claims, and state only what they return."
    )
    known = TurnContext(tool_results=[ToolResult("get_claim_case", "ok", {"case_id": "CSET-LTD-017"}, "")])
    assert verifier.review("CSET-LTD-017 is open.", "q", known) is None
    model = _Twice("CSET-LIFE-003 is an LTD claim.")
    agent = _copilot()
    agent._models = lambda key: model
    events = list(agent.run("Tell me about it"))
    assert next(e for e in events if e.type == "answer").data["text"] == (
        "I could not verify those case details with the tools, so I will not state them. "
        "Ask me to look up the claim and I will fetch its file."
    )


class _Twice:
    def __init__(self, text):
        self.text = text

    def complete_with_tools(self, messages, tools, tags=None, tool_choice="auto"):
        from lighthouse_poc.gateway import ToolTurn

        return ToolTurn(self.text, [], 1, "served", 1, 1)


def test_the_agent_core_names_no_line_of_business():
    """Platform first: the shared loop, guardrails and tool contract get their rules from the agent."""
    core = Path(__file__).resolve().parents[1] / "src" / "lighthouse_poc" / "agents" / "core"
    words = re.compile(r"\b(?:claim|examiner|CSET|benefit|coverage|eligib|fraud|policyholder|underwrit)", re.IGNORECASE)
    for path in core.glob("*.py"):
        found = words.search(path.read_text(encoding="utf-8"))
        assert not found, f"{path.name}: {found.group(0)!r}"


def test_another_agent_gives_the_guardrails_its_own_rules():
    policy = DecisionPolicy(
        subject="pricing",
        decider="a human underwriter",
        statement="An underwriter sets the price.",
        decision=re.compile(r"\bthe premium will be\b", re.IGNORECASE),
        negated=re.compile(r"\bcannot say\b", re.IGNORECASE),
        asks=re.compile(r"\bpremium\b", re.IGNORECASE),
        stated=re.compile(r"underwriter", re.IGNORECASE),
    )
    text, note = NonDecisionGuardrail(policy).check("The premium will be 40. The claim is approved.", TurnContext())
    assert text == "The claim is approved.\n\nAn underwriter sets the price."
    assert note == "removed 1 sentence(s) asserting a pricing decision"
    text, note = DecisionQuestionGuardrail(policy).check("Summary.", TurnContext(user_message="What premium?"))
    assert text.startswith(policy.statement) and note.endswith("stated that a human underwriter decides")
    verifier = IdentifierVerifier(re.compile(r"\bPOL-\d+\b"), "Call get_policy.")
    assert verifier.review("POL-7 lapsed.", "q", TurnContext()).endswith("Call get_policy.")


# ------------------------------------------- X-112: the tool definitions the model reads, word for word
CLAIMS_TOOLS = [
    {
        "name": "get_claim_case",
        "description": "Fetch one synthetic claim case file by case ID (e.g. CSET-LTD-002): product line, status, dates, a short summary and every document with its status (received, missing, conflicting). Use it before saying anything about a specific claim.",
        "parameters": {
            "type": "object",
            "properties": {"case_id": {"type": "string", "description": "Claim case ID, e.g. CSET-LTD-002"}},
            "required": ["case_id"],
        },
    },
    {
        "name": "search_guidance",
        "description": "Search the claims examiner guidance (evidence checklists per product, handoff format). Returns passages with their source document; returns nothing when the guidance does not cover the question.",
        "parameters": {
            "type": "object",
            "properties": {"query": {"type": "string", "description": "What to look up, in plain words"}},
            "required": ["query"],
        },
    },
    {
        "name": "ask_portfolio",
        "description": "Answer aggregate questions across all synthetic claims (counts, lists, statuses, missing documents by product) by asking the claims Genie space, which writes and runs SQL on Unity Catalog. Not for a single claim's details (use get_claim_case).",
        "parameters": {
            "type": "object",
            "properties": {"question": {"type": "string", "description": "The aggregate question"}},
            "required": ["question"],
        },
    },
]


def test_the_copilot_offers_the_model_the_same_tools_word_for_word():
    from lighthouse_poc.agents.claims_copilot.tools import build_tools

    profile = load_profile(
        "databricks",
        env={
            "DATABRICKS_HOST": "https://h",
            "UNITY_GATEWAY_SMALL_MODEL": "system.ai.s",
            "UNITY_GATEWAY_MEDIUM_MODEL": "system.ai.m",
            "UNITY_GATEWAY_JUDGE_MODEL": "system.ai.j",
        },
    )
    platform = replace(profile.platform, genie_space_id="space-1")
    tools = build_tools(replace(profile, platform=platform), LOG, auth=object(), embedder=object(), grounding=False)
    offered = [
        {"name": t.spec.name, "description": t.spec.description, "parameters": t.spec.parameters}
        for t in tools.values()
    ]
    assert offered == CLAIMS_TOOLS


def test_the_shared_agent_tools_name_no_line_of_business():
    words = re.compile(r"claim|examiner|CSET|benefit|policyholder|underwrit|dental|disability", re.IGNORECASE)
    package = Path(__file__).parents[1] / "src" / "lighthouse_poc" / "agents" / "tools"
    # providers.py keeps the logical tool names of the profile (``platform.mcp_servers``): configuration keys
    found = {
        name: [line.strip() for line in (package / name).read_text().splitlines() if words.search(line)]
        for name in ("databricks_tools.py", "mcp_client.py")
    }
    assert {name: lines for name, lines in found.items() if lines} == {}
