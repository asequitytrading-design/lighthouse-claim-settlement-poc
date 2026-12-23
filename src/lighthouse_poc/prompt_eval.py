"""Golden evaluation of any prompt reference with any profile model (``lighthouse eval``).

Adapters turn a dataset record into a model call:
- ``claim_settlement``: the ClaimSettlementAssistant (fixed user message, contract checks).
- ``chat_prompt``: a registered or draft prompt rendered with the record's inputs as
  variables (chat prompts from the MLflow UI Playground, or text prompts), output parsed
  as a JSON object.

Each run is one MLflow evaluation run: per-case gate/rubric/judge assessments on the
traces, the combined review score per trace (``lighthouse_combined_score``), run metrics
``lighthouse/*``, the review as ``lighthouse_review.json`` and the verdict tag.
"""

from __future__ import annotations

import json
import logging
import subprocess
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import __version__
from .agent import ClaimSettlementAssistant, extract_json_object
from .config import PROJECT_ROOT, Profile, scoped_environment
from .eval_config import EvalConfig
from .exceptions import ConfigurationError, LighthouseError, OutputValidationError
from .prompts import ResolvedPrompt
from .review import RunReview, review_case, summarize
from .rubric import EvalSpec, criterion_scorers, custom_judge_scorers, judge_scorers
from .experiment_assets import ExperimentAssets, dataset_name_for, judge_copies
from .platform.observability import utc_now
from .scorers import ERROR_KEY


# ---------------------------------------------------------------- dataset
def load_records(
    spec: EvalSpec, override: str | None = None, golden: str | None = None, saved=None
) -> tuple[list[dict], str]:
    """Records and a dataset label. ``override``: a JSONL path or ``mlflow:<dataset name>``.

    ``golden``: the use case's golden set in Unity Catalog (``<catalog>.<schema>.<use case>_golden``,
    owned and edited in the app, ADR-020). Without an override it is the default; the spec's seed
    file is used only while that dataset does not exist yet (the first run creates it).

    ``saved``: datasets kept in the platform's own tables (``platform/saved_datasets.py``); asked before
    MLflow, which then only has a copy.
    """
    if saved is not None and (golden or (override or "").startswith("mlflow:")):
        name = override[len("mlflow:") :] if override else golden
        found = saved.current(name) if override else saved.current(name, spec.name)
        if found is not None:
            return found[0], f"mlflow:{name}#{found[1]}"
        golden = None
    if not override and golden:
        try:
            _mlflow_dataset(golden)
        except Exception:
            pass  # not created yet: seed from the spec's file below
        else:
            override = f"mlflow:{golden}"
    source = override or (str(spec.dataset_path) if spec.dataset_path else f"mlflow:{spec.dataset_name}")
    if source.startswith("mlflow:"):
        name = source[len("mlflow:") :]
        try:
            found = _mlflow_dataset(name)
            frame = found.to_df()
            digest = str(getattr(found, "digest", "") or "")[:8]
        except ConfigurationError:
            raise
        except Exception as exc:
            raise ConfigurationError(f"Cannot load MLflow dataset {name!r}") from exc
        records = [
            {
                "inputs": row["inputs"],
                "expectations": unwrap_expectations(row.get("expectations") or {}),
                "tags": {k: v for k, v in (row.get("tags") or {}).items() if not k.startswith("mlflow.")},
            }
            for row in frame.to_dict("records")
        ]
        return records, f"mlflow:{name}" + (f"#{digest}" if digest else "")
    from .evaluation import load_golden_records

    return load_golden_records(Path(source)), Path(source).name


def split_dataset_label(label: str, default_version: str) -> tuple[str, str]:
    """``mlflow:<name>#<digest>`` -> (``mlflow:<name>``, ``digest:<digest>``); file labels keep the
    spec's dataset version. The digest pins a run to the exact records of a UC dataset."""
    if label.startswith("mlflow:") and "#" in label:
        name, digest = label.split("#", 1)
        return name, f"digest:{digest}"
    return label, default_version


def unwrap_expectations(expectations) -> dict:
    """Databricks stores expectation values wrapped as {"key": {"value": v}}; unwrap them."""
    if isinstance(expectations, str):
        try:
            expectations = json.loads(expectations)
        except ValueError:
            return {}
    if not isinstance(expectations, dict):
        return {}
    return {k: (v["value"] if isinstance(v, dict) and set(v) == {"value"} else v) for k, v in expectations.items()}


def _mlflow_dataset(name: str):
    """An MLflow evaluation dataset by name. Fetched by name first: Databricks' managed-evals API
    rejects ``filter_string`` searches (Unity Catalog datasets are named catalog.schema.name)."""
    from mlflow.genai import datasets

    try:
        return datasets.get_dataset(name=name)
    except Exception as by_name:
        try:
            found = datasets.search_datasets(filter_string=f"name = '{name}'")
        except Exception:
            found = []
        if not found:
            raise ConfigurationError(f"MLflow dataset {name!r} not found") from by_name
        return found[0]


def upsert_eval_dataset(name: str, experiment_id: str, records: list[dict], tags: dict | None = None):
    """Create (or reuse) an MLflow evaluation dataset by name and merge records (by inputs)."""
    try:
        from mlflow.genai import datasets

        existing = datasets.search_datasets(experiment_ids=experiment_id, filter_string=f"name = '{name}'")
        dataset = (
            existing[0]
            if existing
            else datasets.create_dataset(name=name, experiment_id=experiment_id, tags=tags or {})
        )
        return dataset.merge_records(records)
    except Exception as exc:
        from .exceptions import EvaluationError

        raise EvaluationError(f"Could not load dataset {name}") from exc


def case_id(record: dict, index: int) -> str:
    return str((record.get("tags") or {}).get("case_id") or record["inputs"].get("case_id") or f"case-{index + 1:03d}")


def _key(inputs: dict) -> str:
    return json.dumps(inputs, sort_keys=True, ensure_ascii=False, default=str)


# ---------------------------------------------------------------- adapters
def chat_messages(prompt: ResolvedPrompt, inputs: dict) -> list[dict]:
    """Messages for one record with the ``chat_prompt`` adapter (shared with the demo Playground):
    chat templates as rendered; a text template with variables as one user message; a text
    template without variables as the system message, with the record as the user message."""
    variables = prompt.variables
    values = {
        k: v if isinstance(v, str) else json.dumps(v, ensure_ascii=False) for k, v in inputs.items() if k in variables
    }
    rendered = prompt.format(**values)
    if prompt.is_chat:
        return rendered
    if variables:
        return [{"role": "user", "content": rendered}]
    return [
        {"role": "system", "content": rendered},
        {"role": "user", "content": json.dumps(inputs, ensure_ascii=False)},
    ]


def build_runner(
    spec: EvalSpec, prompt: ResolvedPrompt, model, logger: logging.Logger, registry
) -> Callable[[dict], dict]:
    if spec.adapter == "claim_settlement":
        assistant = ClaimSettlementAssistant(
            registry, model, logger, prompt.name, prompt.label, __version__, prompt=prompt
        )
        return lambda inputs: assistant.predict(**inputs)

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


def check_variables(spec: EvalSpec, prompt: ResolvedPrompt, records: list[dict]) -> None:
    """Fail before any model call when the dataset cannot fill the prompt's variables."""
    if spec.adapter != "chat_prompt":
        return
    for index, record in enumerate(records):
        missing = prompt.variables - set(record["inputs"])
        if missing:
            raise ConfigurationError(
                f"Prompt {prompt.name} {prompt.label} needs variables {sorted(missing)} that "
                f"record {case_id(record, index)} does not provide (inputs: {sorted(record['inputs'])})"
            )


# ---------------------------------------------------------------- run
@dataclass
class EvalRequest:
    spec: EvalSpec
    prompt: ResolvedPrompt
    model_alias: str | None
    records: list[dict]
    dataset_label: str
    use_judges: bool = True
    judge_alias: str | None = None
    run_name: str | None = None
    all_records: list[dict] | None = None  # the whole golden set (records may be a --limit subset)
    review_session: bool = False  # create a Review App labeling session for the run
    reviewers: list[str] | None = None
    config: EvalConfig | None = None  # the saved configuration this run follows (US5)


def git_commit() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=PROJECT_ROOT, check=True, capture_output=True, text=True
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        import os

        return os.getenv("GIT_COMMIT", "unknown")


def run_eval(
    profile: Profile, registry, logger: logging.Logger, request: EvalRequest, model_factory: Callable | None = None
) -> tuple[RunReview, str]:
    """Run one evaluation; returns the combined review and the MLflow run ID."""

    from .platform.usage_recorder import tracked_run

    # Every model call of the run (app and judges) is tagged; app calls are recorded (ADR-013).
    owner = {"org_id": request.config.org_id, "use_case_id": request.config.use_case_id} if request.config else {}
    with tracked_run(
        profile,
        logger,
        "eval",
        **owner,
        prompt_name=request.prompt.name,
        prompt_version=request.prompt.label,
        app_version=__version__,
        git_commit=git_commit(),
    ) as tracker:
        return _run_eval(profile, registry, logger, request, model_factory, tracker)


def _run_eval(
    profile: Profile, registry, logger: logging.Logger, request: EvalRequest, model_factory: Callable | None, tracker
) -> tuple[RunReview, str]:
    import mlflow

    from .evaluation import MLflowEvaluationService
    from .gateway import ServedModelRecorder, build_chat_model
    from .scorers import build_judge_binding

    spec, prompt = request.spec, request.prompt
    check_variables(spec, prompt, request.records)
    route = profile.model(request.model_alias)
    model = ServedModelRecorder((model_factory or build_chat_model)(profile, route.alias, logger))
    runner = build_runner(spec, prompt, model, logger, registry)
    case_ids = {_key(r["inputs"]): case_id(r, i) for i, r in enumerate(request.records)}

    binding = None
    scorers = criterion_scorers(spec)
    if request.use_judges and spec.judge_names():
        binding = build_judge_binding(profile, request.judge_alias)

    @mlflow.trace(name="evaluate_case")
    def predict_fn(**inputs):
        if mlflow.get_active_trace_id():  # MLflow's pre-check calls this outside a trace
            mlflow.update_current_trace(
                tags={
                    "lighthouse.case_id": case_ids.get(_key(inputs), "unknown"),
                    "lighthouse.prompt_version": prompt.label,
                }
            )
        try:
            return runner(inputs)
        except LighthouseError as exc:  # a failed case is evidence, not a reason to abort
            return {ERROR_KEY: type(exc).__name__, "error_category": getattr(exc, "category", "output_validation")}

    manifest = {
        **profile.lineage(route),
        "profile": profile.name,
        "application_version": __version__,
        "git_commit": git_commit(),
        "eval_spec": spec.name,
        "scorer_version": spec.scorer_version,
        "prompt_name": prompt.name,
        "prompt_version": prompt.label,
        "prompt_reference": prompt.reference,
        "model_service": route.alias,
        "dataset": split_dataset_label(request.dataset_label, spec.dataset_version)[0],
        "dataset_version": split_dataset_label(request.dataset_label, spec.dataset_version)[1],
        "dataset_cases": str(len(request.records)),
        "dataset_total_cases": str(len(request.all_records or request.records)),
        "judges_required": ",".join(spec.judge_names()) or "none",
        "judge_model": binding.alias if binding else "not used",
        **(binding.describe() if binding else {}),
        "rubric_weight": str(spec.scoring.rubric_weight),
        "judge_weight": str(spec.scoring.judge_weight),
        "pass_threshold": str(spec.scoring.pass_threshold),
        **(request.config.run_params() if request.config else {}),
    }
    run_name = (
        request.run_name or f"{request.config.name if request.config else spec.name}-{prompt.label}-{route.alias}"
    )
    assets = ExperimentAssets(logger)
    recording: dict[str, dict] = {}
    started_at = utc_now()
    with ExitStack() as stack:
        stack.enter_context(scoped_environment(profile.evaluation.environment()))
        if binding:
            stack.enter_context(binding.activated())
        run = stack.enter_context(mlflow.start_run(run_name=run_name))
        tracker.update(run_id=run.info.run_id)
        experiment_id = run.info.experiment_id
        if binding:  # built once the run exists, so judge calls carry its run ID as a tag
            options = binding.scorer_options(tracker.judge_tags(binding.alias))
            scorers += judge_scorers(spec, options) + custom_judge_scorers(spec, options)
            recording["judge_registration"] = assets.register_judges(
                experiment_id, *judge_copies(profile, spec, binding.alias)
            ).as_dict()
        if request.dataset_label.startswith("mlflow:"):
            # a UC evaluation dataset chosen for this run: use its records as they are; never merge
            # them into the golden set's copy
            dataset_name = split_dataset_label(request.dataset_label, spec.dataset_version)[0][len("mlflow:") :]
            dataset = None
            recording["eval_dataset"] = {
                "name": "eval_dataset",
                "status": "skipped",
                "detail": f"evaluated on {request.dataset_label} (golden set copy untouched)",
            }
            data = request.records
        else:
            dataset_name = dataset_name_for(prompt.name, spec.name)
            dataset, dataset_result = assets.eval_dataset(
                dataset_name,
                experiment_id,
                request.all_records or request.records,
                {"dataset_version": spec.dataset_version, "eval_spec": spec.name},
            )
            recording["eval_dataset"] = dataset_result.as_dict()
            data = dataset if _covers(dataset, request.records) else request.records
        mlflow.log_params(manifest)
        mlflow.set_tags(
            {
                "lighthouse.kind": "eval",
                "lighthouse.eval_spec": spec.name,
                "lighthouse.prompt_reference": prompt.reference,
                "lighthouse.eval_dataset": dataset_name,
                "lighthouse.eval_dataset_linked": str(data is dataset).lower(),
            }
        )
        result = MLflowEvaluationService(logger).run(data, predict_fn, scorers, manifest)
        judges_run = spec.judge_names() if binding else []
        review = summarize(_case_reviews(result.result_df, spec, judges_run), spec)
        mlflow.log_metrics(review.metrics())
        mlflow.log_dict(review.to_dict(), "lighthouse_review.json")
        mlflow.set_tags(
            {
                "lighthouse.verdict": review.verdict,
                "lighthouse.served_models": ",".join(sorted(model.served_models)) or "none",
            }
        )
        _log_case_scores(review, logger)
        trace_ids = [c.trace_id for c in review.cases if c.trace_id]
        recording["prompt_link"] = assets.link_prompt(run.info.run_id, prompt, trace_ids).as_dict()
        if not prompt.is_draft:
            recording["experiment_prompt"] = assets.link_prompt_to_experiment(prompt.name, experiment_id).as_dict()
        if request.review_session:
            recording["review_session"] = assets.review_session(
                f"{prompt.name.rsplit('.', 1)[-1]}-v{prompt.label}-{run.info.run_id[:8]}",
                trace_ids,
                request.reviewers or [],
            ).as_dict()
    recording["platform_records"] = _record_platform(
        profile, logger, review, run.info.run_id, experiment_id, manifest, route, started_at, request.config
    )
    review.recording = recording
    logger.info(
        "prompt_eval_completed",
        extra={
            "prompt_name": prompt.name,
            "prompt_version": prompt.label,
            "model_alias": route.alias,
            "run_id": run.info.run_id,
            "kpi_name": "combined_score",
            "kpi_value": review.combined_mean,
        },
    )
    return review, run.info.run_id


def _covers(dataset, records: list[dict]) -> bool:
    """Evaluate against the registered dataset only when it holds exactly these records."""
    if dataset is None:
        return False
    try:
        frame = dataset.to_df()
        return sorted(_key(i) for i in frame["inputs"]) == sorted(_key(r["inputs"]) for r in records)
    except Exception:
        return False


def _record_platform(
    profile: Profile,
    logger: logging.Logger,
    review: RunReview,
    run_id: str,
    experiment_id: str,
    manifest: dict,
    route,
    started_at,
    config: EvalConfig | None = None,
) -> dict:
    """eval_run + eval_case_result rows in Unity Catalog (Databricks profile only)."""
    from .platform.eval_records import eval_rows
    from .platform.usage_recorder import PlatformWriter, should_record

    if not should_record(profile):
        return {
            "name": "platform_records",
            "status": "skipped",
            "detail": "not a Databricks platform profile (or LIGHTHOUSE_RECORD_USAGE=false)",
        }
    rows = eval_rows(
        review,
        run_id=run_id,
        experiment_id=experiment_id,
        use_case_id=config.use_case_id if config else profile.platform.use_case,
        manifest=manifest,
        config=config,
        model_service=route.request_model() or None,
        started_at=started_at,
        finished_at=utc_now(),
    )
    result = PlatformWriter(profile, logger).write(rows, "evaluation rows")
    return {
        "name": "platform_records",
        "status": "done" if result.status == "written" else "skipped",
        "detail": result.detail,
    }


def _case_reviews(frame, spec: EvalSpec, judge_kinds: list[str]):
    reviews = []
    for index, row in enumerate(frame.to_dict("records")):
        tags = row.get("tags") or {}
        reviews.append(review_case(row, spec, tags.get("lighthouse.case_id") or f"row-{index + 1}", judge_kinds))
    return sorted(reviews, key=lambda c: c.case_id)


def _log_case_scores(review: RunReview, logger: logging.Logger) -> None:
    """Attach the combined score to each trace so it shows next to the judges in the UI."""
    import mlflow
    from mlflow.entities import AssessmentSource, AssessmentSourceType

    source = AssessmentSource(source_type=AssessmentSourceType.CODE, source_id="lighthouse-review")
    for case in review.cases:
        if not case.trace_id:
            continue
        try:
            mlflow.log_feedback(
                trace_id=case.trace_id,
                name="lighthouse_combined_score",
                value=round(case.combined, 4),
                source=source,
                rationale="; ".join(case.notes) or "all criteria met",
            )
        except Exception:  # the run metrics and review JSON already hold the score
            logger.warning(
                "combined_score_feedback_failed",
                exc_info=True,
                extra={"case_id": case.case_id, "trace_id": case.trace_id},
            )
