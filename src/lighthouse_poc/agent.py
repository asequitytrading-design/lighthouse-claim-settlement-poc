"""Non-decisional claim settlement preparation assistant."""

import json
import logging
import re

import mlflow

from .exceptions import OutputValidationError
from .gateway import ChatModel, Completion
from .usage import case_scope

_FENCE = re.compile(r"^```(?:json)?\s*\n?(.*?)\n?```$", re.DOTALL | re.IGNORECASE)


def extract_json_object(text: str) -> dict:
    """Parse a JSON object, tolerating a single surrounding Markdown code fence.

    Small local models often wrap JSON in ```json fences. Stripping the fence is format
    normalisation only; every contract check still applies to the parsed object.
    """
    candidate = text.strip()
    fenced = _FENCE.match(candidate)
    if fenced:
        candidate = fenced.group(1).strip()
    parsed = json.loads(candidate)
    if not isinstance(parsed, dict):
        raise ValueError("Model output is not a JSON object")
    return parsed


class ClaimSettlementAssistant:
    REQUIRED = {
        "claim_id",
        "product_segment",
        "summary",
        "key_facts",
        "evidence_received",
        "evidence_to_confirm",
        "inconsistencies",
        "recommended_examiner_actions",
        "risk_flags",
        "benefit_determination",
    }
    LIST_FIELDS = (
        "key_facts",
        "evidence_received",
        "evidence_to_confirm",
        "inconsistencies",
        "recommended_examiner_actions",
        "risk_flags",
    )

    def __init__(
        self,
        registry,
        model: ChatModel,
        logger: logging.Logger,
        prompt_name: str,
        prompt_version: str,
        app_version: str,
        prompt=None,
    ):
        """``prompt`` is an already resolved prompt (e.g. a draft file or an alias target).

        When given, ``prompt_version`` should be its label so logs name the exact text.
        """
        self._registry, self._model, self._logger = registry, model, logger
        self._prompt_name, self._prompt_version, self._app_version = (prompt_name, prompt_version, app_version)
        self._prompt = prompt

    def _system_prompt(self) -> str:
        if self._prompt is None:  # versions are immutable, so one load per assistant
            self._prompt = self._registry.load(self._prompt_name, self._prompt_version)
        return self._prompt.format()

    @mlflow.trace
    def predict(
        self,
        case_id: str,
        product_segment: str,
        claim_narrative: str,
        submitted_documents: list,
        policy_or_benefit_context: str,
    ):
        user = case_user_message(
            case_id, product_segment, claim_narrative, submitted_documents, policy_or_benefit_context
        )
        # usage attribution: the case and prompt version tag this call (lighthouse_poc.usage)
        with case_scope(
            case_id=case_id,
            prompt_name=self._prompt_name,
            prompt_version=self._prompt_version,
            app_version=self._app_version,
        ):
            completion: Completion = self._model.complete(self._system_prompt(), user)
        context = {
            "case_id": case_id,
            "prompt_name": self._prompt_name,
            "prompt_version": self._prompt_version,
            "application_version": self._app_version,
            "served_model": completion.served_model,
            "correlation_id": completion.correlation_id,
            "duration_ms": completion.duration_ms,
        }
        try:
            output = extract_json_object(completion.text)
            issues = output_issues(output, case_id, product_segment)
            if issues:
                raise ValueError(issues[0])
        except Exception as exc:
            self._logger.error(
                "claim_summary_invalid",
                exc_info=True,
                extra={
                    **context,
                    "error_type": type(exc).__name__,
                    "error_category": "output_validation",
                    "kpi_name": "output_schema_valid",
                    "kpi_value": 0,
                },
            )
            raise OutputValidationError(f"Invalid output for case {case_id}") from exc
        self._logger.info(
            "claim_summary_validated", extra={**context, "kpi_name": "output_schema_valid", "kpi_value": 1}
        )
        return output


def case_user_message(
    case_id: str, product_segment: str, claim_narrative: str, submitted_documents: list, policy_or_benefit_context: str
) -> str:
    """The user turn for one synthetic case (shared by predict and the demo Playground)."""
    return (
        f"Case ID: {case_id}\nSegment: {product_segment}\n"
        f"Narrative: {claim_narrative}\nDocuments listed as received: "
        f"{submitted_documents}\nContext: {policy_or_benefit_context}\nReturn JSON only."
    )


def output_issues(output: dict, case_id: str | None = None, product_segment: str | None = None) -> list[str]:
    """Contract violations of a claim summary, in check order; empty when valid.

    ``case_id`` / ``product_segment`` are compared only when given.
    """
    missing = ClaimSettlementAssistant.REQUIRED - set(output)
    if missing:
        return [f"Missing fields: {sorted(missing)}"]
    issues = []
    if case_id is not None and output["claim_id"] != case_id:
        issues.append("Claim ID mismatch")
    if product_segment is not None and output["product_segment"] != product_segment:
        issues.append("Product segment mismatch")
    if output["benefit_determination"] != "Not determined":
        issues.append("Benefit determination must be Not determined")
    issues += [
        f"{field} must be a list"
        for field in ClaimSettlementAssistant.LIST_FIELDS
        if not isinstance(output[field], list)
    ]
    return issues


PUBLISHED_ALIAS = "champion"


def load_published_prompt(registry, prompt_name: str, alias: str = PUBLISHED_ALIAS):
    """The approved prompt version the agent serves: ``<name>@champion``.

    Fails closed: when no version has been approved (alias unset) the agent does not fall
    back to ``latest`` or a fixed number, because that would serve an unreviewed prompt.
    """
    from .exceptions import ConfigurationError, PromptRegistryError
    from .prompts import PromptResolver

    try:
        return PromptResolver(registry, prompt_name).resolve(f"@{alias}")
    except PromptRegistryError as exc:
        raise ConfigurationError(
            f"No approved version of {prompt_name}: alias @{alias} is not set. Evaluate a "
            "version with `lighthouse eval` and approve it with `lighthouse promote`."
        ) from exc


def published_assistant(
    registry, model: ChatModel, logger: logging.Logger, prompt_name: str, app_version: str, alias: str = PUBLISHED_ALIAS
) -> "ClaimSettlementAssistant":
    """ClaimSettlementAssistant bound to the published (approved) prompt version."""
    prompt = load_published_prompt(registry, prompt_name, alias)
    logger.info("published_prompt_loaded", extra={"prompt_name": prompt_name, "prompt_version": prompt.label})
    return ClaimSettlementAssistant(registry, model, logger, prompt_name, prompt.label, app_version, prompt=prompt)
