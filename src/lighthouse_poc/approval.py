"""Human review gate: record an approval or rejection bound to exact evaluation evidence.

``lighthouse promote`` approves (or rejects) one registered prompt version on the basis of
one ``lighthouse eval`` run. Approval requires that the run:
- is a finished ``lighthouse eval`` run of exactly this prompt name and version,
- has verdict READY FOR HUMAN REVIEW with every hard gate passing,
- was scored by the evaluation spec as it is now (same digest).

The decision is written as an approval record:
1. ``approvals/<record_id>.json`` on the evaluation run (one file per decision: full history),
2. ``lighthouse_approval_*`` tags on the run and on the prompt version (latest decision;
   Unity Catalog prompt tag keys may not contain dots),
3. on approval only, the alias (default ``champion``) moved to the version; the previous
   target is kept in the record for rollback.

The record is administrative release evidence about a prompt. It is not a claim decision.
"""

from __future__ import annotations

import getpass
import json
import logging
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Callable

from . import __version__
from .exceptions import ConfigurationError, PromptRegistryError
from .model_names import current_model_name
from .prompt_index.changes import changing
from .prompts import ResolvedPrompt
from .review import READY

APPROVE, REJECT = "approved", "rejected"
TAG = "lighthouse_approval_"
MIN_RATIONALE = 20
RESERVED_ALIASES = {"latest"}
PUBLISHED_ALIAS = "champion"  # the released version (ADR-010)
RETIRED_TAG = "lighthouse_retired"  # version tag: who retired it and when (ADR-037); retired is final


@dataclass(frozen=True)
class Check:
    name: str
    passed: bool
    detail: str


@dataclass
class ApprovalRecord:
    record_id: str
    decision: str
    reviewer: str
    rationale: str
    decided_at: str
    recorded_by: str
    prompt_name: str
    prompt_version: str
    alias: str | None
    previous_alias_version: str | None
    run_id: str
    experiment_id: str
    eval_spec: str
    scorer_version: str
    model_service: str
    judge_model: str
    dataset: str
    dataset_version: str
    verdict: str
    combined_score: float | None
    hard_gate_pass_rate: float | None
    evaluated_git_commit: str
    application_version: str = __version__
    checks: list[dict] = field(default_factory=list)
    org_id: str | None = None  # access control (ADR-028): the prompt's organization
    author_principal_id: str | None = None  # who registered the version
    reviewer_principal_id: str | None = None  # who decided (the signed-in principal)
    self_approved: bool = False  # the author approved their own version (ADR-029)

    def summary_tags(self) -> dict[str, str]:
        return {
            f"{TAG}decision": self.decision,
            f"{TAG}reviewer": self.reviewer,
            f"{TAG}decided_at": self.decided_at,
            f"{TAG}record_id": self.record_id,
            f"{TAG}run_id": self.run_id,
            f"{TAG}prompt_version": self.prompt_version,
            f"{TAG}alias": self.alias or "",
            f"{TAG}self_approved": "true" if self.self_approved else "false",
        }


def evidence_checks(prompt: ResolvedPrompt, run, current_scorer_version: str | None, decision: str) -> list[Check]:
    """Checks binding the decision to the run. Rejections only need the run to match."""
    params, tags, metrics = run.data.params, run.data.tags, run.data.metrics
    checks = [
        Check(
            "registered_version",
            not prompt.is_draft,
            f"{prompt.name} version {prompt.label}"
            if not prompt.is_draft
            else f"{prompt.label} is an unregistered draft; register it first",
        ),
        Check(
            "eval_run",
            tags.get("lighthouse.kind") == "eval",
            "run created by lighthouse eval"
            if tags.get("lighthouse.kind") == "eval"
            else "run was not created by lighthouse eval",
        ),
        Check("run_finished", run.info.status == "FINISHED", f"run status {run.info.status}"),
        Check(
            "same_prompt",
            params.get("prompt_name") == prompt.name and params.get("prompt_version") == prompt.label,
            f"run evaluated {params.get('prompt_name')} version {params.get('prompt_version')}",
        ),
    ]
    if decision == REJECT:
        return checks
    verdict = tags.get("lighthouse.verdict")
    gate_rate = metrics.get("lighthouse/hard_gate_pass_rate")
    checks += [
        Check("verdict_ready", verdict == READY, f"run verdict {verdict}"),
        Check("hard_gates_all_pass", gate_rate == 1.0, f"hard gate pass rate {gate_rate}"),
        Check(
            "spec_unchanged",
            current_scorer_version is not None and params.get("scorer_version") == current_scorer_version,
            f"run scored with {params.get('scorer_version')}, current {current_scorer_version}",
        ),
        _whole_dataset(params),
        _judges_complete(params, metrics),
    ]
    return checks


def _whole_dataset(params) -> Check:
    """A run on part of its golden set is not evidence for a release (X-80)."""
    scored, total = params.get("dataset_cases"), params.get("dataset_total_cases")
    if total is None:
        return Check("whole_dataset", False, "the run does not record the dataset's size; run the evaluation again")
    dataset = params.get("dataset", "the dataset")  # named: the reviewer sees what was scored, golden set or not
    return Check("whole_dataset", scored == total, f"{scored} of {total} cases of {dataset} scored")


def _judges_complete(params, metrics) -> Check:
    """Every judge of the run's spec ran and answered (X-80); "none": the spec has no judge."""
    required, errors = params.get("judges_required"), metrics.get("lighthouse/judge_errors")
    if required is None:
        passed, detail = False, "the run does not record which judges it needs; run the evaluation again"
    elif required == "none":
        passed, detail = True, "the evaluation spec has no judges"
    elif params.get("judge_model", "not used") == "not used":
        passed, detail = False, "the judges did not run; run the evaluation with judges"
    else:
        passed = errors == 0
        detail = f"{required}: all answered" if passed else f"judge errors: {errors}; run the evaluation again"
    return Check("judges_complete", passed, detail)


class ApprovalService:
    """Writes approval records to MLflow. Clients are injectable for tests."""

    def __init__(
        self,
        logger: logging.Logger,
        registry,
        tracking_client=None,
        clock: Callable[[], datetime] | None = None,
        user: Callable[[], str] | None = None,
    ):
        import mlflow

        self._logger, self._registry = logger, registry
        self._client = tracking_client or mlflow.MlflowClient()
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._user = user or _local_user

    def get_run(self, run_id: str):
        try:
            return self._client.get_run(run_id)
        except Exception as exc:
            raise ConfigurationError(f"Evaluation run {run_id!r} not found") from exc

    def current_alias_version(self, name: str, alias: str) -> str | None:
        try:
            return str(self._registry.load_alias(name, alias).version)
        except PromptRegistryError:
            return None  # alias not set yet

    def retired_check(self, name: str, version: str) -> Check:
        """A retired version is never approved or published again (ADR-037, X-79). Read from the registry each
        time: a loaded prompt is cached and may predate the retirement. Unreadable refuses."""
        try:
            tags = self._client.get_prompt_version(name, version).tags or {}
        except Exception as exc:
            raise PromptRegistryError(f"Could not read {name} version {version}") from exc
        retired = RETIRED_TAG in tags
        return Check(
            "not_retired",
            not retired,
            f"version {version} is retired; retired versions stay retired" if retired else "the version is not retired",
        )

    def build_record(
        self,
        prompt: ResolvedPrompt,
        run,
        decision: str,
        reviewer: str,
        rationale: str,
        alias: str | None,
        checks: list[Check],
    ) -> ApprovalRecord:
        reviewer, rationale = (reviewer or "").strip(), (rationale or "").strip()
        if not reviewer:
            raise ConfigurationError("--reviewer is required (name and role)")
        if len(rationale) < MIN_RATIONALE:
            raise ConfigurationError(f"--rationale must explain the decision (at least {MIN_RATIONALE} characters)")
        if alias is not None and (alias in RESERVED_ALIASES or not alias.replace("_", "").replace("-", "").isalnum()):
            raise ConfigurationError(f"Alias {alias!r} is reserved or invalid")
        params, metrics = run.data.params, run.data.metrics
        previous = self.current_alias_version(prompt.name, alias) if alias else None
        return ApprovalRecord(
            record_id=uuid.uuid4().hex,
            decision=decision,
            reviewer=reviewer,
            rationale=rationale,
            decided_at=self._clock().isoformat(timespec="seconds"),
            recorded_by=self._user(),
            prompt_name=prompt.name,
            prompt_version=prompt.label,
            alias=alias if decision == APPROVE else None,
            previous_alias_version=previous if decision == APPROVE else None,
            run_id=run.info.run_id,
            experiment_id=run.info.experiment_id,
            eval_spec=params.get("eval_spec", "unknown"),
            scorer_version=params.get("scorer_version", "unknown"),
            model_service=current_model_name(params.get("model_service", "unknown")),  # a run keeps its old name
            judge_model=current_model_name(params.get("judge_model", "unknown")),
            dataset=params.get("dataset", "unknown"),
            dataset_version=params.get("dataset_version", "unknown"),
            verdict=run.data.tags.get("lighthouse.verdict", "unknown"),
            combined_score=metrics.get("lighthouse/combined_score"),
            hard_gate_pass_rate=metrics.get("lighthouse/hard_gate_pass_rate"),
            evaluated_git_commit=params.get("git_commit", "unknown"),
            checks=[asdict(c) for c in checks],
        )

    def write(self, record: ApprovalRecord) -> None:
        """Persist the record, then (approval only) move the alias.

        Order matters: evidence first, pointer last. If the alias move fails, the record
        exists and says which alias was intended; re-running promote completes it.
        """
        try:
            with changing(record.prompt_name):  # one mark and one read of the prompt for all its tags (PF12)
                self._client.log_text(
                    record.run_id, json.dumps(asdict(record), indent=2), f"approvals/{record.record_id}.json"
                )
                for key, value in record.summary_tags().items():
                    self._client.set_tag(record.run_id, key, value)
                    self._client.set_prompt_version_tag(record.prompt_name, record.prompt_version, key, value)
        except Exception as exc:
            self._logger.exception(
                "approval_record_failed",
                extra={
                    "prompt_name": record.prompt_name,
                    "prompt_version": record.prompt_version,
                    "run_id": record.run_id,
                    "error_type": type(exc).__name__,
                },
            )
            raise PromptRegistryError("Could not write the approval record") from exc
        self._logger.info(
            "approval_recorded",
            extra={
                "prompt_name": record.prompt_name,
                "prompt_version": record.prompt_version,
                "run_id": record.run_id,
                "kpi_name": f"prompt_{record.decision}",
                "kpi_value": 1,
            },
        )
        if record.decision != APPROVE or not record.alias:
            return
        try:
            with changing(record.prompt_name):
                self._client.set_prompt_alias(record.prompt_name, record.alias, int(record.prompt_version))
        except Exception as exc:
            self._logger.exception(
                "approval_alias_failed",
                extra={
                    "prompt_name": record.prompt_name,
                    "prompt_version": record.prompt_version,
                    "error_type": type(exc).__name__,
                },
            )
            raise PromptRegistryError(
                f"Approval {record.record_id} recorded, but alias {record.alias!r} was not moved; "
                "re-run promote to complete it"
            ) from exc
        self._logger.info(
            "prompt_alias_moved",
            extra={
                "prompt_name": record.prompt_name,
                "prompt_version": record.prompt_version,
                "kpi_name": "alias_moves",
                "kpi_value": 1,
            },
        )

    def publish(self, name: str, version: str, alias: str = PUBLISHED_ALIAS) -> dict:
        """Move ``alias`` to a version that already carries an approval record.

        The separate publish step (UI: approve now, publish later) keeps ADR-009's rule: the
        alias only ever points at a version whose latest decision is an evidence-bound
        approval. A version without one, or whose latest decision is a rejection, is refused.
        """
        if alias in RESERVED_ALIASES or not alias.replace("_", "").replace("-", "").isalnum():
            raise ConfigurationError(f"Alias {alias!r} is reserved or invalid")
        retired = self.retired_check(name, str(version))
        if not retired.passed:
            raise ConfigurationError(
                f"{name} version {version} is retired, so it was not published. Choose a version that is not retired."
            )
        try:
            tags = self._client.get_prompt_version(name, version).tags or {}
        except Exception as exc:
            raise PromptRegistryError(f"Could not read {name} version {version}") from exc
        if tags.get(f"{TAG}decision") != APPROVE:
            raise ConfigurationError(
                f"{name} version {version} has no approval record (latest decision: "
                f"{tags.get(f'{TAG}decision') or 'none'}); approve it with an evaluation run first"
            )
        previous = self.current_alias_version(name, alias)
        published_at = self._clock().isoformat(timespec="seconds")
        try:
            with changing(name):
                self._client.set_prompt_alias(name, alias, int(version))
                self._client.set_prompt_version_tag(name, version, f"{TAG}alias", alias)
                self._client.set_prompt_version_tag(name, version, f"{TAG}published_at", published_at)
                self._client.set_prompt_version_tag(name, version, f"{TAG}published_by", self._user())
        except Exception as exc:
            self._logger.exception(
                "prompt_publish_failed",
                extra={"prompt_name": name, "prompt_version": str(version), "error_type": type(exc).__name__},
            )
            raise PromptRegistryError(f"Could not move alias {alias!r} to {name} version {version}") from exc
        self._logger.info(
            "prompt_alias_moved",
            extra={
                "prompt_name": name,
                "prompt_version": str(version),
                "previous_version": previous,
                "approval_record": tags.get(f"{TAG}record_id"),
                "kpi_name": "alias_moves",
                "kpi_value": 1,
            },
        )
        return {
            "alias": alias,
            "version": str(version),
            "previous_version": previous,
            "approval_record": tags.get(f"{TAG}record_id"),
            "published_at": published_at,
        }


def record_decision(profile, logger: logging.Logger, record: ApprovalRecord, run) -> dict:
    """Human assessment on the evidence traces + release_decision row (ADR-016); never raises.

    Shared by ``lighthouse promote`` and the demo API's review flow.
    """
    from .exceptions import LighthouseError
    from .experiment_assets import ExperimentAssets, run_trace_ids
    from .platform.eval_records import release_rows
    from .platform.usage_recorder import PlatformWriter, should_record

    recording = {
        "human_review": ExperimentAssets(logger)
        .human_review(
            run_trace_ids(run.info.experiment_id, run.info.run_id),
            record.decision,
            record.reviewer,
            record.rationale,
            record.record_id,
        )
        .as_dict()
    }
    if should_record(profile):
        try:
            service = profile.model(record.model_service).request_model() or None
        except LighthouseError:
            service = None
        result = PlatformWriter(profile, logger).write(
            release_rows(record, profile.platform.use_case, service), "release decision"
        )
        recording["platform_records"] = {
            "name": "platform_records",
            "detail": result.detail,
            "status": {"written": "done", "error": "failed"}.get(result.status, "skipped"),
        }
    else:
        recording["platform_records"] = {
            "name": "platform_records",
            "status": "skipped",
            "detail": "not a Databricks platform profile",
        }
    return recording


def _local_user() -> str:
    try:
        return getpass.getuser()
    except Exception:  # no login name in some job runtimes
        return "unknown"
