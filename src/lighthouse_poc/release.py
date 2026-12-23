"""One release decision, for the app and ``lighthouse promote`` alike (ADR-009, X-91).

``assess`` checks the evidence of one evaluation run, ``prepare`` builds the record a decision would write and
``commit`` writes it and records its evidence. A rule about what may be approved belongs here, so neither caller can
miss it. Who may decide stays with the caller, which knows the signed-in person; it hands in ``authorize``.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Callable

from .approval import APPROVE, REJECT, ApprovalRecord, ApprovalService, Check, evidence_checks
from .exceptions import ConfigurationError
from .platform.eval_configs import current_scorer_version
from .prompts import ResolvedPrompt


@dataclass(frozen=True)
class Assessment:
    """The evidence checked for one decision on one prompt version. Nothing has been written."""

    decision: str
    prompt: ResolvedPrompt
    run: Any
    checks: list[Check]
    current_scorer_version: str | None

    @property
    def allowed(self) -> bool:
        return all(check.passed for check in self.checks)


@dataclass(frozen=True)
class Proposal:
    """An assessment with the record it would write."""

    assessment: Assessment
    record: ApprovalRecord


class ReleaseDecisionService:
    def __init__(
        self,
        approvals: ApprovalService,
        resolve: Callable[[str, str], ResolvedPrompt],
        eval_configs: Callable[[], Any],
        evidence: Callable[[ApprovalRecord, Any], Any],
        written: Callable[[ApprovalRecord], None] = lambda record: None,
    ):
        """``resolve``: (prompt name, reference) to a prompt. ``evidence``: records a written decision's evidence
        (now or as a job) and returns how. ``written``: runs right after the write, before the evidence, which can
        take long or fail: a caller says there what was written."""
        self._approvals, self._resolve, self._eval_configs = approvals, resolve, eval_configs
        self._evidence, self._written = evidence, written

    def assess(
        self, reference: str, run_id: str, decision: str, name: str | None = None, default_name: str | None = None
    ) -> Assessment:
        """Without ``name``, the prompt the run evaluated is decided on (``default_name`` if the run names none)."""
        if decision not in (APPROVE, REJECT):
            raise ConfigurationError(f"decision must be {APPROVE} or {REJECT}")
        run = self._approvals.get_run(run_id)
        prompt = self._resolve(name or run.data.params.get("prompt_name") or default_name, reference)
        current = current_scorer_version(run.data.params, self._eval_configs)
        checks = evidence_checks(prompt, run, current, decision)
        if decision == APPROVE and not prompt.is_draft:  # a rejection moves nothing, so it stays possible
            checks.append(self._approvals.retired_check(prompt.name, prompt.label))
        return Assessment(decision, prompt, run, checks, current)

    def prepare(
        self,
        assessment: Assessment,
        reviewer: str,
        rationale: str,
        alias: str | None,
        authorize: Callable[[ResolvedPrompt], dict | None] | None = None,
    ) -> Proposal:
        """``alias``: the one an approval moves (None: approve without publishing); a rejection moves none.
        ``authorize`` raises when this person may not decide, else returns what the record says about who did."""
        alias = alias if assessment.decision == APPROVE else None
        record = self._approvals.build_record(
            assessment.prompt, assessment.run, assessment.decision, reviewer, rationale, alias, assessment.checks
        )
        who = authorize(assessment.prompt) if authorize else None
        if who:  # org, author and reviewer principal IDs (ADR-028, AC8)
            record = replace(record, **{key: value for key, value in who.items() if value})
        return Proposal(assessment, record)

    def commit(self, proposal: Proposal) -> Any:
        """Write the record (and move the alias), then record its evidence; returns what ``evidence`` returned."""
        if not proposal.assessment.allowed:
            raise ConfigurationError("The evidence does not support this decision. Nothing was written.")
        self._approvals.write(proposal.record)
        self._written(proposal.record)
        return self._evidence(proposal.record, proposal.assessment.run)
