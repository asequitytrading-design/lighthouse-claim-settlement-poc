"""Evaluation adapters (X-95): how a spec's records become model calls and how an output is checked.

``EvalAdapter`` is the port, ``ADAPTERS`` the registry a spec's ``adapter:`` names. A new adapter is a subclass and a
line in the registry; evaluation, the Playground and spec loading ask it instead of comparing names.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Callable

from .exceptions import ConfigurationError, OutputValidationError

if TYPE_CHECKING:  # rubric imports this module for the registry
    from .prompts import ResolvedPrompt
    from .rubric import EvalSpec


class EvalAdapter:
    """One way to run a record through a prompt. The defaults suit an adapter with no contract of its own."""

    name: str
    claim_contract = False  # the claims assistant's output contract applies to its outputs
    record_cases = False  # Playground cases and scorer trials are the dataset's records (else the adapter's own files)

    def runner(
        self, spec: EvalSpec, prompt: ResolvedPrompt, model, logger: logging.Logger, registry
    ) -> Callable[[dict], dict]:
        """A function from one record's inputs to the model's output."""
        raise NotImplementedError

    def check_variables(self, prompt: ResolvedPrompt, records: list[dict]) -> None:
        """Fail before any model call when the dataset cannot fill the prompt."""

    def playground_messages(
        self, prompt: ResolvedPrompt, case: dict | None, variables: dict | None, user_input: str | None
    ) -> tuple[list[dict], str]:
        """The messages of one Playground call and the input shown with it."""
        raise NotImplementedError

    def contract_issues(self, output: dict, case: dict | None) -> list[str]:
        """What is wrong with an output by the adapter's own contract."""
        return []

    def gate_issues(self, gate: str, rationale: str) -> list[str]:
        """What a failed hard gate adds to an output's issues."""
        return [f"{gate}: {rationale}"]


class ChatPromptAdapter(EvalAdapter):
    """The prompt rendered with a record's inputs as ``{{variables}}``."""

    name = "chat_prompt"
    record_cases = True

    def runner(self, spec, prompt, model, logger, registry):
        if spec.runner == "scorer_drafter":
            from .agents.use_case_studio.scorer_drafter import DraftRequest, ScorerDrafter

            drafter = ScorerDrafter(model, logger)

            def draft(inputs: dict) -> dict:
                answer = drafter.draft(prompt, DraftRequest.from_inputs(inputs)).answer
                if not answer:
                    raise OutputValidationError("Model output is not a JSON object")
                return answer

            return draft
        if spec.runner == "dataset_drafter":
            from .agents.use_case_studio.dataset_drafter import DatasetDrafter, RecordRequest

            records_drafter = DatasetDrafter(model, logger)

            def draft_records(inputs: dict) -> dict:
                found = records_drafter.draft(prompt, RecordRequest.from_inputs(inputs))
                if found.status == "invalid":
                    raise OutputValidationError(f"No usable record: {'; '.join(found.errors)}")
                return {"status": found.status, "explanation": found.explanation, "records": list(found.records)}

            return draft_records

        def run(inputs: dict) -> dict:
            from .agent import extract_json_object
            from .prompt_eval import chat_messages

            completion = model.complete_messages(chat_messages(prompt, inputs))
            try:
                return extract_json_object(completion.text)
            except Exception as exc:
                logger.error(
                    "prompt_output_invalid",
                    extra={
                        "prompt_name": prompt.name,
                        "prompt_version": prompt.label,
                        "served_model": completion.served_model,
                        "error_type": type(exc).__name__,
                        "error_category": "output_validation",
                    },
                )
                raise OutputValidationError("Model output is not a JSON object") from exc

        return run

    def check_variables(self, prompt, records):
        from .prompt_eval import case_id

        for index, record in enumerate(records):
            missing = prompt.variables - set(record["inputs"])
            if missing:
                raise ConfigurationError(
                    f"Prompt {prompt.name} {prompt.label} needs variables {sorted(missing)} that "
                    f"record {case_id(record, index)} does not provide (inputs: {sorted(record['inputs'])})"
                )

    def playground_messages(self, prompt, case, variables, user_input):
        from .prompt_eval import chat_messages

        inputs = dict(case["inputs"]) if case else dict(variables or {})
        missing = sorted(prompt.variables - set(inputs))
        if missing:
            raise ValueError(f"fill in the prompt variables: {', '.join(missing)}")
        if not prompt.variables:
            if not (user_input or "").strip() and not case:
                raise ValueError("choose a golden case or enter an input")
            inputs = inputs or {"input": user_input}
        messages = chat_messages(prompt, inputs)
        return messages, messages[-1]["content"]


class ClaimSettlementAdapter(EvalAdapter):
    """``ClaimSettlementAssistant``: a fixed user message per claim case, and its output contract."""

    name = "claim_settlement"
    claim_contract = True

    def runner(self, spec, prompt, model, logger, registry):
        from . import __version__
        from .agent import ClaimSettlementAssistant

        assistant = ClaimSettlementAssistant(
            registry, model, logger, prompt.name, prompt.label, __version__, prompt=prompt
        )
        return lambda inputs: assistant.predict(**inputs)

    def playground_messages(self, prompt, case, variables, user_input):
        from .agent import case_user_message

        if case:
            user_input = case_user_message(
                case["case_id"],
                case["product_segment"],
                case["claim_narrative"],
                case["submitted_documents"],
                case["policy_or_benefit_context"],
            )
        if not (user_input or "").strip():
            raise ValueError("choose a synthetic case or enter an input")
        rendered = prompt.format(**(variables or {}))
        messages = (list(rendered) if isinstance(rendered, list) else [{"role": "system", "content": rendered}]) + [
            {"role": "user", "content": user_input}
        ]
        return messages, user_input

    def contract_issues(self, output, case):
        from .agent import output_issues

        if "benefit_determination" not in output and "claim_id" not in output:
            return []
        return output_issues(output, case and case["case_id"], case and case["product_segment"])

    def gate_issues(self, gate, rationale):
        return []  # the contract's own checks say what is wrong


ADAPTERS: dict[str, EvalAdapter] = {a.name: a for a in (ChatPromptAdapter(), ClaimSettlementAdapter())}


def adapter_for(name: str) -> EvalAdapter:
    try:
        return ADAPTERS[name]
    except KeyError:
        raise ConfigurationError(f"adapter must be one of {sorted(ADAPTERS)}") from None
