"""Custom scorers from draft to approved (US4, ADR-030): save, check, decide.

  draft     every save; the file followed the format
  approved  a person decided, after the scorer got its own examples right; evaluations may use it (US5)
  rejected  final: save a corrected version instead
  retired   was approved, no longer offered for new evaluations

Who may decide is checked by the caller (permission, separation of duties); the rules about the version
itself are here. An approved judge is also registered in the use case's MLflow experiment, without
credentials. That copy is for MLflow's own pages: if it fails the approval stands and the reason is shown.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Callable

from ..exceptions import LighthouseError
from ..guidance import Trial, nothing_to_try, read_trial, trial_file
from ..rubric import use_case_of
from ..scorer_check import ExampleResult, ScorerChecker, judge_scorer, probe_pattern
from ..scorer_format import ScorerFile, parse
from .scorer_repository import DRAFT, ScorerNotFound, ScorerRepository, ScorerVersion

APPROVED, REJECTED, RETIRED = "approved", "rejected", "retired"
_FROM = {APPROVED: DRAFT, REJECTED: DRAFT, RETIRED: APPROVED}


class ScorerCheckNeeded(LighthouseError):
    """Approval without a passing check."""


class ScorerAlreadyDecided(LighthouseError):
    """The version is not in the state this decision starts from."""


class JudgeMirror:
    """Registers approved judges in their experiment (MLflow's copy; our tables stay the source)."""

    def __init__(self, model_uri: Callable[[], str | None], logger: logging.Logger):
        self._model_uri, self._logger = model_uri, logger

    def register(self, scorer: ScorerFile, experiment_id: str | None, use_case_id: str = "") -> dict[str, Any]:
        """{status, detail, name, version}; never raises. Where a use case has several prompts, the name of the
        prompt's evaluation spec is added: two of them may have a judge of the same name."""
        if scorer.kind != "judge":
            return {"status": "skipped", "detail": "rubric criteria run in the platform, not in MLflow"}
        if not experiment_id:
            return {"status": "skipped", "detail": "the use case has no MLflow experiment yet"}
        try:
            model = self._model_uri()
            if not model:
                return {"status": "skipped", "detail": "the judge model is not served by Databricks"}
            judge = judge_scorer(scorer, {"model": model})  # never the gateway key
            if use_case_of(use_case_id) != use_case_id:
                judge = judge.model_copy(update={"name": f"{judge.name}_{use_case_id}"})
            judge.register(name=judge.name, experiment_id=experiment_id)
            return {
                "status": "done",
                "detail": f"{judge.name} registered",
                "name": judge.name,
                "version": self._version(judge.name, experiment_id),
            }
        except Exception as exc:
            self._logger.warning("judge_registration_failed", extra={"error_type": type(exc).__name__})
            return {"status": "skipped", "detail": f"MLflow did not accept it ({type(exc).__name__})"}

    @staticmethod
    def _version(name: str, experiment_id: str) -> int | None:
        from mlflow.genai.scorers.registry import list_scorer_versions

        try:
            return max(int(v) for _, v in list_scorer_versions(name=name, experiment_id=experiment_id))
        except Exception:  # Databricks may not list versions: the name is enough
            return None


class ScorerReview:
    def __init__(self, repository: ScorerRepository, checker: ScorerChecker, mirror: JudgeMirror):
        self.repository, self._checker, self._mirror = repository, checker, mirror

    @staticmethod
    def validate(text: str) -> ScorerFile:
        """ScorerFormatError when the file cannot be saved."""
        scorer = parse(text)
        probe_pattern(scorer)
        return scorer

    def save(
        self,
        org_id: str,
        use_case_id: str,
        text: str,
        *,
        author_principal_id: str | None = None,
        change_note: str | None = None,
        ai_drafted: bool = False,
    ) -> ScorerVersion:
        scorer = self.validate(text)
        return self.repository.save(
            org_id,
            use_case_id,
            scorer.name,
            scorer.kind,
            text,
            change_note=change_note,
            author_principal_id=author_principal_id,
            ai_drafted=ai_drafted,
        )

    def version(self, org_id: str, use_case_id: str, name: str, version: int) -> ScorerVersion:
        found = next(
            (v for v in self.repository.versions(org_id, use_case_id, name) if v.version == int(version)), None
        )
        if found is None:
            raise ScorerNotFound(f"{name} v{version}")
        return found

    def check(self, org_id: str, use_case_id: str, name: str, version: int) -> list[ExampleResult]:
        """Run the version on its examples and record whether it got all of them right. Drafts only: the
        check an approval rests on is never overwritten."""
        if self.version(org_id, use_case_id, name, version).status != DRAFT:
            raise ScorerAlreadyDecided(f"{name} v{version}")
        scorer = parse(self.repository.load(org_id, use_case_id, name, version))
        results = self._checker.run(scorer, use_case_id=use_case_id, org_id=org_id)
        wrong = [str(r.example) for r in results if not r.correct]
        summary = (
            (
                f"{len(results) - len(wrong)} of {len(results)} examples correct"
                + (f"; wrong: {', '.join(wrong)}" if wrong else "")
            )
            if results
            else "no examples"
        )
        self.repository.update(
            org_id,
            use_case_id,
            name,
            version,
            DRAFT,
            {
                "check_status": "failed" if wrong else "passed",
                "check_summary": summary,
                "check_model": self._checker.judge_model if scorer.kind == "judge" else None,
                "checked_at": datetime.now(timezone.utc),
            },
        )
        return results

    def trial(self, org_id: str, use_case_id: str, scorer: ScorerFile, records: list[dict]) -> Trial:
        """The scorer on the expected answers of real records: a correct answer it fails is worth a look (X-26).
        Advice for the person who approves; it never blocks."""
        filled, cases = trial_file(scorer, records)
        if filled is None:
            return nothing_to_try(scorer, records)
        return read_trial(
            filled,
            cases,
            self._checker.run(filled, use_case_id=use_case_id, org_id=org_id, kpi="scorer_trial_accepted"),
        )

    def decide(
        self,
        org_id: str,
        use_case_id: str,
        name: str,
        version: int,
        decision: str,
        *,
        note: str,
        reviewer: str | None,
        self_approved: bool,
        experiment_id: str | None,
    ) -> dict[str, Any]:
        found = self.version(org_id, use_case_id, name, version)
        if found.status != _FROM[decision]:
            raise ScorerAlreadyDecided(f"{name} v{version} is {found.status}")
        if decision == APPROVED and found.check_status != "passed":
            raise ScorerCheckNeeded(f"{name} v{version}")
        scorer = parse(self.repository.load(org_id, use_case_id, name, version)) if decision == APPROVED else None
        # only from the expected state: of two reviewers deciding at once, the first one counts
        self.repository.update(
            org_id,
            use_case_id,
            name,
            version,
            _FROM[decision],
            {
                "status": decision,
                "decided_by": reviewer,
                "decided_at": datetime.now(timezone.utc),
                "self_approved": self_approved,
                "decision_note": note,
            },
        )
        now = self.version(org_id, use_case_id, name, version)
        if now.status != decision or now.decided_by != reviewer:
            raise ScorerAlreadyDecided(f"{name} v{version} is {now.status}")
        if scorer is None:
            return {"version": now, "mlflow": None}
        mirrored = self._mirror.register(scorer, experiment_id, use_case_id)
        if mirrored["status"] == "done":
            self.repository.update(
                org_id,
                use_case_id,
                name,
                version,
                APPROVED,
                {"mlflow_scorer_name": mirrored["name"], "mlflow_scorer_version": mirrored["version"]},
            )
        return {"version": self.version(org_id, use_case_id, name, version), "mlflow": mirrored}
