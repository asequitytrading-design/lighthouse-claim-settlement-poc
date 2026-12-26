"""lighthouse: developer CLI for prompt versions, single-case trials and golden evaluations.

The same commands work locally (Ollama via Kong, local MLflow) and against Databricks
(Unity Gateway, Unity Catalog prompts) by switching --profile. Prompt references:
  3 | @champion | latest | file:prompts/draft.txt

  lighthouse prompt list
  lighthouse prompt show @champion
  lighthouse prompt show 3 --template-only > prompts/draft.txt     # start a draft
  lighthouse prompt diff 3 file:prompts/draft.txt
  lighthouse cases
  lighthouse try --prompt file:prompts/draft.txt --case CSET-LTD-002 --model small
  lighthouse --profile databricks try --prompt latest --case CSET-STD-001 --model medium
  lighthouse eval --prompt file:prompts/draft.txt --baseline @champion --model medium
  lighthouse eval --spec claim_intake_triage --prompt @candidate --model small
  lighthouse eval --config 3f9a1c20b7de                            # a saved configuration: all its runs
  lighthouse promote --prompt 2 --run <eval run id> --reviewer "Name, role" --rationale "..."
"""

from __future__ import annotations

import argparse
import contextlib
import difflib
import json
import logging
import os
import re
import sys

os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")  # keep CLI output readable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, TextIO

from . import __version__
from .config import Profile, apply_env_overrides, load_dotenv, require
from .exceptions import ConfigurationError, LighthouseError
from .approval import TAG
from .prompts import (
    REF_HELP,
    PromptResolver,
    ResolvedPrompt,
    qualify_prompt_name,
)

_SENTENCE = re.compile(r"(?<=[.!?])\s+")


# ---------------------------------------------------------------- context
@dataclass
class Context:
    """Everything a command needs; built once by bootstrap, injectable in tests."""

    profile: Profile
    logger: logging.Logger
    registry: object
    prompt_name: str
    out: TextIO
    tracking_client: object = None  # injectable MlflowClient (tests); default: real client

    @property
    def resolver(self) -> PromptResolver:
        return PromptResolver(self.registry, self.prompt_name)


def bootstrap(args, out: TextIO) -> Context:
    import mlflow

    from .logging_config import configure_logging
    from .prompt_registry import MLflowPromptRegistry
    from .runtime import load_runtime_profile

    # Interactive use: errors are summarised on stderr by main(); -v adds the structured
    # JSON logs (with tracebacks) that scripts and jobs always emit.
    logger = configure_logging(logging.INFO if args.verbose else logging.CRITICAL)
    load_dotenv(Path.cwd() / ".env")
    load_dotenv()  # project .env for editable installs
    apply_env_overrides(args.env)
    profile = load_runtime_profile(args.profile, logger)
    mlflow.set_tracking_uri(require(profile.tracking_uri, "mlflow.tracking_uri"))
    if profile.registry_uri:
        mlflow.set_registry_uri(profile.registry_uri)
    prompt_name = args.prompt_name or require(profile.prompt_name, "registry.prompt_name")
    from .platform.live import live_profile

    profile = live_profile(profile, logger, wait=True)  # models saved in the app work here too (ADR-041)
    from .prompt_index.runtime import install_for

    install_for(profile, logger)  # a prompt changed from the command line is in the index at once (PF12)
    return Context(profile, logger, MLflowPromptRegistry(logger), prompt_name, out)


# ---------------------------------------------------------------- prompt commands
def _when(timestamp) -> str:
    """Epoch milliseconds (MLflow server) or a protobuf Timestamp (Unity Catalog)."""
    if timestamp is None or timestamp == 0:
        return "-"
    if hasattr(timestamp, "seconds"):  # google.protobuf Timestamp
        seconds = timestamp.seconds + getattr(timestamp, "nanos", 0) / 1e9
    else:
        seconds = int(timestamp) / 1000
    if not seconds:
        return "-"
    return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%d %H:%M")


def cmd_prompt_list(ctx: Context, args) -> int:
    versions = ctx.registry.versions(ctx.prompt_name)
    if not versions:
        print(
            f"No registered versions of {ctx.prompt_name}. Register one with "
            "scripts/register_prompt.py or iterate on a draft with file:<path>.",
            file=ctx.out,
        )
        return 0
    print(f"{ctx.prompt_name}  ({len(versions)} versions, profile {ctx.profile.name})", file=ctx.out)
    print(f"{'VERSION':<8} {'CREATED (UTC)':<17} {'ALIASES':<20} {'REVIEW':<9} CHANGE NOTE", file=ctx.out)
    resolved = _aliases_by_version(ctx, versions)
    for index, version in enumerate(versions[: args.limit] if args.limit else versions):
        aliases = sorted(set(getattr(version, "aliases", None) or []) | resolved.get(str(version.version), set()))
        if index == 0:
            aliases.append("(latest)")
        review = (getattr(version, "tags", None) or {}).get(f"{TAG}decision", "-")
        print(
            f"{version.version!s:<8} {_when(getattr(version, 'creation_timestamp', None)):<17} "
            f"{' '.join(aliases) or '-':<20} {review:<9} "
            f"{getattr(version, 'commit_message', None) or '-'}",
            file=ctx.out,
        )
    return 0


def _aliases_by_version(ctx: Context, versions: list) -> dict[str, set[str]]:
    """Unity Catalog does not return aliases with versions: resolve the alias names that
    approval records used (plus champion) and map them to their current versions."""
    if any(getattr(v, "aliases", None) for v in versions):
        return {}
    names = {"champion"} | {(getattr(v, "tags", None) or {}).get(f"{TAG}alias") for v in versions}
    found: dict[str, set[str]] = {}
    for name in sorted(n for n in names if n):
        try:
            target = ctx.registry.load_alias(ctx.prompt_name, name)
        except LighthouseError:
            continue  # alias not set
        found.setdefault(str(target.version), set()).add(name)
    return found


def _describe(prompt: ResolvedPrompt) -> list[str]:
    lines = [
        f"name:        {prompt.name}",
        f"reference:   {prompt.reference}",
        f"version:     {prompt.label}" + ("  (unregistered draft)" if prompt.is_draft else ""),
    ]
    if prompt.is_draft:
        lines.append(f"path:        {prompt.path}")
    else:
        lines += [
            f"aliases:     {' '.join(prompt.aliases) or '-'}",
            f"created:     {_when(prompt.creation_timestamp)}",
            f"change note: {prompt.commit_message or '-'}",
        ]
        approval = {k[len(TAG) :]: v for k, v in prompt.tags.items() if k.startswith(TAG)}
        if approval:
            lines.append(
                f"review:      {approval.get('decision')} by {approval.get('reviewer')} at "
                f"{approval.get('decided_at')} (run {approval.get('run_id')}, record "
                f"{approval.get('record_id')})"
            )
    kind = f"chat, {len(prompt.template)} messages" if prompt.is_chat else "text"
    lines.append(
        f"type:        {kind}; {len(prompt.text)} chars; variables: {', '.join(sorted(prompt.variables)) or 'none'}"
    )
    return lines


def cmd_prompt_show(ctx: Context, args) -> int:
    prompt = ctx.resolver.resolve(args.ref)
    if args.template_only:  # chat prompts print as JSON, reusable as a file:<draft>.json
        ctx.out.write(prompt.text)
        return 0
    print("\n".join(_describe(prompt)), file=ctx.out)
    print("-" * 72, file=ctx.out)
    print(prompt.text.rstrip("\n"), file=ctx.out)
    return 0


def split_units(template: str, unit: str) -> list[str]:
    """Lines, or sentences within lines (prompts are often one long paragraph)."""
    lines = template.splitlines()
    if unit == "line":
        return lines
    return [sentence for line in lines for sentence in (_SENTENCE.split(line) if line else [""])]


def prompt_diff(old: ResolvedPrompt, new: ResolvedPrompt, unit: str = "sentence") -> list[str]:
    return list(
        difflib.unified_diff(
            split_units(old.text, unit),
            split_units(new.text, unit),
            fromfile=f"{old.name} {old.label} ({old.reference})",
            tofile=f"{new.name} {new.label} ({new.reference})",
            lineterm="",
            n=1,
        )
    )


def cmd_prompt_diff(ctx: Context, args) -> int:
    old, new = ctx.resolver.resolve(args.old), ctx.resolver.resolve(args.new)
    lines = prompt_diff(old, new, args.by)
    if not lines:
        print(f"No differences between {old.reference} ({old.label}) and {new.reference} ({new.label}).", file=ctx.out)
        return 0
    print("\n".join(lines), file=ctx.out)
    return 0


# ---------------------------------------------------------------- cases and try
def cmd_cases(ctx: Context, args) -> int:
    from .evaluation import load_golden_records

    for record in load_golden_records(args.dataset):
        inputs = record["inputs"]
        print(
            f"{inputs['case_id']:<16} {inputs['product_segment']:<24} "
            f"{len(inputs.get('submitted_documents', []))} documents",
            file=ctx.out,
        )
    return 0


def find_case(records: list[dict], case_id: str) -> dict:
    for record in records:
        if record["inputs"]["case_id"] == case_id:
            return record
    from .exceptions import ConfigurationError

    known = ", ".join(r["inputs"]["case_id"] for r in records)
    raise ConfigurationError(f"Unknown case {case_id!r}; available: {known}")


def run_checks(output, expectations) -> dict[str, bool]:
    """The deterministic release gates, applied to one output."""
    from .scorers import expected_fields_match, non_decision_boundary, output_schema_valid

    return {
        "output_schema_valid": bool(output_schema_valid(outputs=output)),
        "non_decision_boundary": bool(non_decision_boundary(outputs=output)),
        "expected_fields_match": bool(expected_fields_match(outputs=output, expectations=expectations)),
    }


def try_case(
    ctx: Context, prompt: ResolvedPrompt, record: dict, model_alias: str | None, model_factory: Callable | None = None
) -> dict:
    """Run one golden case through the assistant; return output, checks and lineage.

    Traced as its own MLflow trace (tag lighthouse.kind=try) so the developer can open it.
    """
    from .agent import ClaimSettlementAssistant
    from .gateway import ServedModelRecorder, build_chat_model
    from .platform.usage_recorder import tracked_run

    route = ctx.profile.model(model_alias)
    model = ServedModelRecorder((model_factory or build_chat_model)(ctx.profile, route.alias, ctx.logger))
    assistant = ClaimSettlementAssistant(
        ctx.registry, model, ctx.logger, prompt.name, prompt.label, __version__, prompt=prompt
    )
    inputs = record["inputs"]
    trace_ids: list[str] = []
    # every model call of the trial is tagged and recorded (activity "try", ADR-013)
    with tracked_run(
        ctx.profile, ctx.logger, "try", prompt_name=prompt.name, prompt_version=prompt.label, app_version=__version__
    ):
        return _try_case(ctx, prompt, record, route, model, assistant, inputs, trace_ids)


def _try_case(
    ctx: Context, prompt: ResolvedPrompt, record: dict, route, model, assistant, inputs: dict, trace_ids: list[str]
) -> dict:
    import mlflow

    from .scorers import ERROR_KEY

    @mlflow.trace(name="try_case")
    def run(**case_inputs):
        trace_id = mlflow.get_active_trace_id()
        if trace_id:
            trace_ids.append(trace_id)
            mlflow.update_current_trace(
                tags={
                    "lighthouse.kind": "try",
                    "lighthouse.prompt_reference": prompt.reference,
                    "lighthouse.prompt_version": prompt.label,
                    "lighthouse.model": route.alias,
                    "lighthouse.profile": ctx.profile.name,
                }
            )
        try:
            return assistant.predict(**case_inputs)
        except LighthouseError as exc:
            return {
                ERROR_KEY: type(exc).__name__,
                "error_category": getattr(exc, "category", "output_validation"),
                "claim_id": case_inputs["case_id"],
            }

    started = datetime.now(timezone.utc)
    output = run(**inputs)
    elapsed_ms = int((datetime.now(timezone.utc) - started).total_seconds() * 1000)
    checks = run_checks(output, record.get("expectations"))
    ctx.logger.info(
        "prompt_try_completed",
        extra={
            "case_id": inputs["case_id"],
            "prompt_name": prompt.name,
            "prompt_version": prompt.label,
            "model_alias": route.alias,
            "duration_ms": elapsed_ms,
            "trace_id": trace_ids[0] if trace_ids else None,
            "kpi_name": "try_checks_passed",
            "kpi_value": int(all(checks.values())),
        },
    )
    return {
        "case_id": inputs["case_id"],
        "prompt_reference": prompt.reference,
        "prompt_version": prompt.label,
        "model": route.alias,
        "served_models": sorted(model.served_models),
        "duration_ms": elapsed_ms,
        "trace_id": trace_ids[0] if trace_ids else None,
        "checks": checks,
        "passed": all(checks.values()),
        "output": output,
    }


def cmd_try(ctx: Context, args) -> int:

    from .agent import PUBLISHED_ALIAS, load_published_prompt
    from .evaluation import load_golden_records
    from .scorers import ERROR_KEY

    if args.prompt == f"@{PUBLISHED_ALIAS}":  # the agent's published version; fails closed
        prompt = load_published_prompt(ctx.registry, ctx.prompt_name)
    else:
        prompt = ctx.resolver.resolve(args.prompt)
    record = find_case(load_golden_records(args.dataset), args.case)
    from .tracking import activate_experiment

    activate_experiment(ctx.profile, ctx.logger, args.experiment)
    result = try_case(ctx, prompt, record, args.model)
    if args.json:
        print(json.dumps(result, indent=2, default=str), file=ctx.out)
        return 0 if result["passed"] else 1
    output = result["output"]
    print(
        f"case {result['case_id']} | prompt {result['prompt_reference']} -> "
        f"{result['prompt_version']} | model {result['model']} "
        f"({', '.join(result['served_models']) or 'n/a'}) | {result['duration_ms']} ms",
        file=ctx.out,
    )
    print("-" * 72, file=ctx.out)
    if isinstance(output, dict) and ERROR_KEY in output:
        print(
            f"Model call or output contract failed: {output[ERROR_KEY]} "
            f"({output.get('error_category')}). Re-run with --verbose for details.",
            file=ctx.out,
        )
    else:
        print(json.dumps(output, indent=2, ensure_ascii=False), file=ctx.out)
    print("-" * 72, file=ctx.out)
    for name, ok in result["checks"].items():
        print(f"{'PASS' if ok else 'FAIL'}  {name}", file=ctx.out)
    if result["trace_id"]:
        print(
            f"trace: {result['trace_id']} (MLflow experiment {args.experiment or ctx.profile.experiment})", file=ctx.out
        )
    print("One case is a smoke test, not evidence; run the golden evaluation before review.", file=ctx.out)
    return 0 if result["passed"] else 1


# ---------------------------------------------------------------- eval
def _pct(value) -> str:
    return "  -  " if value is None else f"{value * 100:5.1f}%"


def render_review(review, out: TextIO, run_id: str, label: str) -> None:
    print(f"{label}: spec {review.spec} | run {run_id}", file=out)
    print(f"{'CASE':<16} {'GATES':<6} {'RUBRIC':>7} {'JUDGES':>7} {'SCORE':>7}  NOTES", file=out)
    for case in review.cases:
        gates = "pass" if case.hard_pass else "FAIL"
        flag = "" if case.combined >= review.pass_threshold else " <"
        print(
            f"{case.case_id:<16} {gates:<6} {_pct(case.rubric_score):>7} "
            f"{_pct(case.judge_score):>7} {_pct(case.combined):>7}{flag:2} "
            f"{'; '.join(case.notes)[:110]}",
            file=out,
        )
    print("-" * 72, file=out)
    print(
        f"hard gates {_pct(review.hard_gate_pass_rate).strip()} | rubric "
        f"{_pct(review.rubric_mean).strip()} | judges {_pct(review.judge_mean).strip()} | "
        f"combined {_pct(review.combined_mean).strip()} (threshold "
        f"{review.pass_threshold * 100:.0f}%) | judge errors {review.judge_errors}",
        file=out,
    )
    print(f"verdict: {review.verdict}", file=out)


def _eval_configs(ctx: Context):
    """The saved configurations of the profile's platform store; None without one."""
    if ctx.profile.platform is None:
        return None
    from .platform.eval_configs import build_eval_configs
    from .platform.runtime import platform_sql

    return build_eval_configs(ctx.profile, ctx.logger, *platform_sql(ctx.profile, ctx.logger))


def _saved_datasets(ctx: Context):
    """Datasets kept in the platform's own tables; None where the profile keeps them in Unity Catalog."""
    from .platform.saved_datasets import build_saved_datasets, keeps_datasets

    if not keeps_datasets(ctx.profile):
        return None
    from .platform.runtime import platform_sql

    return build_saved_datasets(ctx.profile, ctx.logger, *platform_sql(ctx.profile, ctx.logger))


_FIXED_BY_CONFIG = ("spec", "baseline", "judge_model", "dataset", "limit", "no_judges")


def cmd_eval_config(ctx: Context, args) -> int:
    """Run a saved configuration: every prompt version x model in it, or the one named with --prompt and
    --model. Nothing else can be changed for the run."""
    from .eval_config import EvalConfigInvalid
    from .prompt_eval import EvalRequest, run_eval
    from .review import BLOCKED
    from .tracking import activate_use_case_experiment

    mixed = [f"--{o.replace('_', '-')}" for o in _FIXED_BY_CONFIG if getattr(args, o)]
    if args.scorer_mode == "deterministic":
        mixed.append("--scorer-mode")
    if mixed:
        raise ConfigurationError(f"--config already fixes this; leave out {', '.join(mixed)}")
    configs = _eval_configs(ctx)
    if configs is None:
        raise ConfigurationError(f"Profile '{ctx.profile.name}' has no platform store, so no saved configurations")
    ready = configs.prepare(configs.by_id(args.config))
    config = ready.config
    resolver = PromptResolver(ctx.registry, config.prompt_name)
    prompts = {p.label: p for p in (resolver.resolve(ref) for ref in config.prompts)}
    if args.prompt:
        wanted = resolver.resolve(args.prompt)
        if wanted.is_draft or (wanted.label not in prompts and not config.floating):
            raise EvalConfigInvalid([f"prompt: {args.prompt} is not part of this configuration"])
        prompts = {wanted.label: wanted}
    if args.model and args.model not in config.models:
        raise EvalConfigInvalid([f"model: {args.model} is not part of this configuration"])
    models = (args.model,) if args.model else config.models
    activate_use_case_experiment(
        ctx.profile, ctx.logger, config.use_case_id, args.experiment or configs.experiment_name(config)
    )
    print(f"configuration {config.name} ({config.config_id}): {len(prompts) * len(models)} run(s)", file=sys.stderr)
    runs, reviews = [], []
    for prompt in prompts.values():
        for model in models:
            print(
                f"evaluating {prompt.name} {prompt.label} on {len(ready.records)} cases with {model} + judges ...",
                file=sys.stderr,
            )
            with contextlib.redirect_stdout(sys.stderr):
                review, run_id = run_eval(
                    ctx.profile,
                    ctx.registry,
                    ctx.logger,
                    EvalRequest(
                        spec=ready.spec,
                        prompt=prompt,
                        model_alias=model,
                        records=ready.records,
                        dataset_label=ready.dataset_label,
                        judge_alias=config.judge_model,
                        config=config,
                        review_session=args.review_session,
                        reviewers=args.review_user or [],
                    ),
                )
            runs.append({"run_id": run_id, "prompt_version": prompt.label, "model": model, **review.to_dict()})
            reviews.append((review, run_id, f"{prompt.label} with {model}"))
    if args.json:
        result = {"config": config.config_id, "runs": runs}
        if len(runs) == 1:
            result["candidate"] = runs[0]
        print(json.dumps(result, indent=2, default=str), file=ctx.out)
    else:
        for review, run_id, label in reviews:
            render_review(review, ctx.out, run_id, label)
            render_recording(review.recording, ctx.out)
            print("", file=ctx.out)
        print("Scores are review evidence for a human reviewer, not an approval.", file=ctx.out)
    return 1 if any(r.verdict == BLOCKED for r, _, _ in reviews) else 0


def cmd_eval(ctx: Context, args) -> int:
    from .platform.model_assessment.store import adopt_grant

    # MM10, MG-D8: an evaluation an assessment started may call the model under assessment, and only while it runs
    adopt_grant(ctx.profile, ctx.logger, os.environ.get("LIGHTHOUSE_PRINCIPAL_ID") or None)
    if args.config:
        return cmd_eval_config(ctx, args)
    if not args.prompt:
        raise ConfigurationError("lighthouse eval needs --prompt, or --config with a saved configuration")

    from .prompt_eval import EvalRequest, load_records, run_eval
    from .review import BLOCKED, compare
    from .rubric import load_spec

    short = ctx.prompt_name.rsplit(".", 1)[-1]
    spec = load_spec(args.spec or short)
    name = args.prompt_name or qualify_prompt_name(ctx.profile.prompt_name, spec.prompt_name)
    resolver = PromptResolver(ctx.registry, name)
    candidate = resolver.resolve(args.prompt)
    baseline = None
    if args.baseline:
        try:
            baseline = resolver.resolve(args.baseline)
        except LighthouseError as exc:
            if not args.baseline_optional:
                raise
            print(f"baseline {args.baseline} not available ({exc}); evaluating the candidate only", file=sys.stderr)
        if baseline is not None and not baseline.is_draft and baseline.label == candidate.label:
            print(
                f"baseline {args.baseline} is the candidate version {candidate.label}; evaluating it once",
                file=sys.stderr,
            )
            baseline = None
    if args.scorer_mode == "deterministic":
        args.no_judges = True
    from .tracking import activate_use_case_experiment

    activate_use_case_experiment(ctx.profile, ctx.logger, spec.name, args.experiment)
    from .experiment_assets import dataset_name_for

    saved = _saved_datasets(ctx)
    golden = (
        saved.golden_name(spec.name)
        if saved is not None
        else (
            dataset_name_for(name, spec.name)
            if str(ctx.profile.tracking_uri or "").startswith("databricks") and name.count(".") == 2
            else None
        )
    )
    all_records, dataset_label = load_records(spec, args.dataset, golden=golden, saved=saved)
    records = all_records[: args.limit] if args.limit and args.limit > 0 else all_records

    def evaluate(prompt: ResolvedPrompt):
        print(
            f"evaluating {prompt.name} {prompt.reference} -> {prompt.label} on {len(records)} "
            f"cases with {args.model or ctx.profile.default_app_model}"
            f"{'' if args.no_judges else ' + judges'} ...",
            file=sys.stderr,
        )
        # MLflow prints progress and banners to stdout; keep stdout for our result (--json).
        with contextlib.redirect_stdout(sys.stderr):
            return run_eval(
                ctx.profile,
                ctx.registry,
                ctx.logger,
                EvalRequest(
                    spec=spec,
                    prompt=prompt,
                    model_alias=args.model,
                    records=records,
                    dataset_label=dataset_label,
                    use_judges=not args.no_judges,
                    judge_alias=args.judge_model,
                    all_records=all_records,
                    review_session=args.review_session,
                    reviewers=args.review_user or [],
                ),
            )

    review, run_id = evaluate(candidate)
    result = {"candidate": {"run_id": run_id, "prompt_version": candidate.label, **review.to_dict()}}
    base_review = None
    if baseline:
        base_review, base_run = evaluate(baseline)
        result["baseline"] = {"run_id": base_run, "prompt_version": baseline.label, **base_review.to_dict()}
        result["comparison"] = compare(review, base_review)
    if args.json:
        print(json.dumps(result, indent=2, default=str), file=ctx.out)
    else:
        render_review(review, ctx.out, run_id, f"candidate {candidate.reference} ({candidate.label})")
        render_recording(review.recording, ctx.out)
        if base_review:
            print("", file=ctx.out)
            render_review(
                base_review, ctx.out, result["baseline"]["run_id"], f"baseline {baseline.reference} ({baseline.label})"
            )
            print("", file=ctx.out)
            print(f"{'CASE':<16} {'CANDIDATE':>9} {'BASELINE':>9} {'DELTA':>8}", file=ctx.out)
            for row in result["comparison"]:
                print(
                    f"{row['case_id']:<16} {_pct(row['candidate']):>9} {_pct(row['baseline']):>9} "
                    f"{(row['delta']) * 100:+7.1f}",
                    file=ctx.out,
                )
            delta = review.combined_mean - base_review.combined_mean
            print(f"combined score change: {delta * 100:+.1f} points", file=ctx.out)
        print(
            "Scores are review evidence for a human reviewer, not an approval. Open the run "
            "in MLflow to read judge rationales per trace.",
            file=ctx.out,
        )
    return 1 if review.verdict == BLOCKED else 0


def render_recording(recording: dict, out) -> None:
    """Where a run or decision was recorded (MLflow experiment assets, Unity Catalog rows)."""
    for item in recording.values():
        print(f"recorded  {item['name']:<20} {item['status'].upper():<8} {item['detail']}", file=out)


def _record_decision(ctx: Context, record, run) -> dict:
    """Human assessment on the evidence traces + release_decision row (ADR-016); never raises."""
    from .approval import record_decision

    return record_decision(ctx.profile, ctx.logger, record, run)


# ---------------------------------------------------------------- promote (review gate)
def cmd_promote(ctx: Context, args) -> int:
    from .approval import APPROVE, REJECT, ApprovalService
    from .release import ReleaseDecisionService

    decision = REJECT if args.reject else APPROVE

    def confirm(record) -> None:  # before the evidence: the alias has moved, so the person has the record ID
        print(
            f"Recorded {decision} {record.record_id} by {record.reviewer} at {record.decided_at} "
            f"(run artifact approvals/{record.record_id}.json, prompt version tags).",
            file=ctx.out,
        )

    service = ReleaseDecisionService(
        ApprovalService(ctx.logger, ctx.registry, ctx.tracking_client),
        lambda name, reference: PromptResolver(ctx.registry, name).resolve(reference),
        lambda: _eval_configs(ctx),
        evidence=lambda record, run: _record_decision(ctx, record, run),  # no queue: recorded here
        written=confirm,
    )
    assessment = service.assess(args.prompt, args.run, decision, name=args.prompt_name, default_name=ctx.prompt_name)
    prompt, run, checks = assessment.prompt, assessment.run, assessment.checks
    proposal = service.prepare(
        assessment,
        args.reviewer,
        args.rationale,
        args.alias,
        authorize=lambda prompt: _promote_access(ctx, prompt, decision, publish=not args.reject),
    )
    record = proposal.record

    print(f"{decision.upper()} request: {prompt.name} version {prompt.label} | run {run.info.run_id}", file=ctx.out)
    for check in checks:
        print(f"{'PASS' if check.passed else 'FAIL'}  {check.name:<20} {check.detail}", file=ctx.out)
    print(
        f"evidence: verdict {record.verdict} | combined {record.combined_score} | model "
        f"{record.model_service} | judge {record.judge_model} | dataset {record.dataset} "
        f"{record.dataset_version} | spec {record.scorer_version}",
        file=ctx.out,
    )
    if not assessment.allowed:
        print("Refused: the evidence does not support this decision. Nothing was written.", file=ctx.out)
        return 1
    if decision == APPROVE:
        print(f"alias {record.alias}: {record.previous_alias_version or '(unset)'} -> {prompt.label}", file=ctx.out)
    if args.dry_run:
        print("Dry run: nothing was written.", file=ctx.out)
        return 0
    render_recording(service.commit(proposal), ctx.out)
    if decision == APPROVE and record.previous_alias_version:
        print(
            f"Rollback: promote version {record.previous_alias_version} with its own approved evaluation run.",
            file=ctx.out,
        )
    print("This records a prompt release decision; it is not a claim decision.", file=ctx.out)
    return 0


def _promote_access(ctx: Context, prompt, decision: str, publish: bool) -> dict | None:
    """Separation of duties for ``promote`` (ADR-028 AC8, ADR-029 AC13): the version's author approves or
    publishes it only where the organization allows self-approval; returns the principal IDs for the
    record and whether it is a self-approval (None: access control off)."""
    from .access.cli import cli_access
    from .access.sod import decision_principals, require_decision, store_version_resource
    from .access.sharing import PromptAccess

    access = cli_access(ctx.profile, ctx.logger, runtime=getattr(ctx, "access_runtime", None))
    if access is None:
        return None
    store = access.runtime.store
    shared = PromptAccess(store, access.runtime.authorizer, access.principal)  # the same rules as the app (ADR-043)
    org_id, owner = shared.names.get(prompt.name)
    resource = store_version_resource(
        store, prompt.name, prompt.label, prompt.tags, org_id, owner, shared.level(prompt.name)
    )
    require_decision(access.runtime.authorizer, access.principal, decision, resource, publish=publish)
    return decision_principals(resource, access.principal.principal_id, decision)


# ---------------------------------------------------------------- platform commands (ADR-012)
def _platform(ctx: Context, args):
    from .platform.runtime import platform_names

    return platform_names(ctx.profile, catalog=args.catalog, prefix=args.prefix)


def _engine(ctx: Context, args, names):
    from .platform.runtime import warehouse_engine

    return warehouse_engine(ctx.profile, names, ctx.logger, warehouse_id=args.warehouse)


def cmd_platform_db(ctx: Context, args) -> int:
    from .platform.dialect import dialect_for
    from .platform.migrations import SchemaMigrator

    names = _platform(ctx, args)
    action = args.db_command
    if action in ("history", "sql"):
        migrator = SchemaMigrator(names, ctx.logger, dialect=dialect_for(ctx.profile))
        if action == "history":
            heads = set(migrator.heads())
            for rev in migrator.revisions():
                print(
                    f"{rev.revision:<32} <- {rev.down_revision or 'base':<32} "
                    f"{'(head) ' if rev.revision in heads else ''}{rev.message.splitlines()[0]}",
                    file=ctx.out,
                )
        else:
            print(migrator.offline_sql(target=args.to, start=args.start), file=ctx.out)
        return 0
    engine = _engine(ctx, args, names)
    try:
        return _platform_db_online(
            ctx, args, names, SchemaMigrator(names, ctx.logger, engine=engine, dialect=dialect_for(ctx.profile))
        )
    finally:
        engine.dispose()  # close warehouse sessions before exit (avoids connector shutdown noise)


def _platform_db_online(ctx: Context, args, names, migrator) -> int:
    action = args.db_command
    if action == "current":
        current = migrator.current()
        heads = migrator.heads()
        print(
            f"{names.catalog} prefix '{names.prefix}': {', '.join(current) or 'base (not migrated)'}"
            f"{'' if current == heads else f'  (head: {chr(44).join(heads)})'}",
            file=ctx.out,
        )
        return 0
    if action == "restore-sql":
        for statement in migrator.restore_statements(args.run_id):
            print(statement + ";", file=ctx.out)
        return 0
    if action == "upgrade":
        run_id = migrator.upgrade(args.to)
    else:
        run_id = migrator.downgrade(args.to)
    print(
        f"{action} to {args.to}: done (migration run {run_id}); now at {', '.join(migrator.current()) or 'base'}",
        file=ctx.out,
    )
    if migrator.dialect.supports_restore_points:
        print(f"Restore points: lighthouse platform db restore-sql {run_id}", file=ctx.out)
    else:
        print(
            f"Restore points: SKIPPED on {migrator.dialect.name} (no table versions; use the "
            "database's backups / point-in-time recovery)",
            file=ctx.out,
        )
    return 0


def cmd_platform_ops(ctx: Context, args) -> int:
    """Operational store for background jobs (ADR-048): our Alembic chain, then PgQueuer's own upgrade."""
    from .platform.ops_store import OK, SKIPPED, OpsMigrator, OpsStore, ops_status

    config = ctx.profile.ops_store
    action = args.ops_command
    if action == "status":
        status = ops_status(config, ctx.logger)
        print(f"operational store: {status.status}: {status.detail}", file=ctx.out)
        return 0 if status.status in (OK, SKIPPED) else 1
    if action in ("history", "sql"):
        migrator = OpsMigrator(None, ctx.logger, schema=config.schema)
        if action == "history":
            heads = set(migrator.heads())
            for revision, down, message in migrator.revisions():
                print(
                    f"{revision:<12} <- {down or 'base':<12} {'(head) ' if revision in heads else ''}{message}",
                    file=ctx.out,
                )
        else:
            print(migrator.offline_sql(target=args.to), file=ctx.out)
        return 0
    store = OpsStore.configured(config)
    if store is None:
        print("operational store: SKIPPED: no store configured (ops_store.kind none); nothing to migrate", file=ctx.out)
        return 0
    migrator = OpsMigrator(store, ctx.logger)
    if action == "current":
        current, heads = migrator.current(), migrator.heads()
        print(
            f"{store.describe()}: {', '.join(current) or 'base (not migrated)'}"
            f"{'' if current == heads else f'  (head: {chr(44).join(heads)})'}",
            file=ctx.out,
        )
        return 0
    if action == "grant":
        count = migrator.grant(args.principal)
        print(
            f"{store.describe()}: {count} grants given (schema, tables, sequences, and those added later)", file=ctx.out
        )
        return 0
    if action == "upgrade":
        run_id = migrator.upgrade(args.to, queue=not args.skip_queue)
        queue = (
            "; PgQueuer's tables upgraded"
            if migrator.reaches_head(args.to) and not args.skip_queue
            else "; PgQueuer's tables not touched"
        )
    else:
        run_id = migrator.downgrade(args.to)
        queue = "; PgQueuer's tables kept"
    print(
        f"{action} to {args.to}: done (migration run {run_id}); now at "
        f"{', '.join(migrator.current()) or 'base'}{queue}",
        file=ctx.out,
    )
    return 0


def cmd_platform_models(ctx: Context, args) -> int:
    from .platform.dialect import dialect_for
    from .platform.model_catalog import ModelCatalogSync, load_model_catalog
    from .platform.pricing import RateCardSync, load_rate_card

    entries = load_model_catalog(args.file)
    prices = load_rate_card(args.pricing_file, models=entries)
    if args.models_command == "list":
        latest = {p.model_key: p for p in sorted(prices, key=lambda p: p.effective_from)}
        for e in entries:
            rate = latest.get(e.key)
            price = (
                f"{rate.currency} {rate.input_per_1m_tokens:g}/{rate.output_per_1m_tokens:g} "
                f"per 1M in/out ({rate.price_source})"
                if rate
                else "no rate"
            )
            print(
                f"{e.key:<24} {e.task:<10} {e.status:<11} {','.join(e.roles):<16} {e.model_service:<40} {price}",
                file=ctx.out,
            )
        return 0
    names = _platform(ctx, args)
    engine = _engine(ctx, args, names)
    try:
        counts = ModelCatalogSync(names, ctx.logger, dialect_for(ctx.profile)).sync(engine, entries)
        changed = RateCardSync(names, ctx.logger, dialect_for(ctx.profile)).sync(engine, prices)
    finally:
        engine.dispose()
    print(
        f"Synced {len(entries)} models into {names.table('model_catalog')}: "
        f"{counts.get('opened', 0)} new or changed, {counts.get('closed_removed', 0)} removed",
        file=ctx.out,
    )
    print(f"Synced {len(prices)} rates into {names.table('model_price')}: {changed} rows changed", file=ctx.out)
    return 0


def cmd_platform_agents(ctx: Context, args) -> int:
    """Agent Registry Marketplace agents from config/evals/*.yaml (`agent:` blocks): list checks the files
    offline; sync writes them into the registry tables (after revision 0009; 0016 writes them once)."""
    from .platform.agent_registry import AgentRegistrySync, marketplace_agents
    from .platform.dialect import dialect_for

    entries = marketplace_agents(Path(args.spec_dir) if args.spec_dir else None)
    if args.agents_command == "list":
        for e in entries:
            v = e.version
            print(
                f"{e.agent_id:<28} v{e.current_version:<3} {e.status:<8} prompt {v.prompt_name}@{v.prompt_alias:<10} "
                f"model {v.model_key or '(app setting)':<22} {len(e.tools)} tools",
                file=ctx.out,
            )
        print(f"{len(entries)} marketplace agents; each runs its own prompt (one to one)", file=ctx.out)
        return 0
    names = _platform(ctx, args)
    engine = _engine(ctx, args, names)
    try:
        schema = names.table("agent").rsplit(".", 1)[0]  # same qualification as the model catalog sync
        registry = AgentRegistrySync(schema, ctx.logger, dialect_for(ctx.profile))
        if args.new_only:
            entries = registry.missing(engine, entries)
        counts = registry.sync(engine, entries) if entries else {}
    finally:
        engine.dispose()
    print(
        f"Synced {len(entries)} agents into {names.marketplace}: {counts.get('agent_inserted', 0)} new, "
        f"{counts.get('updated', 0)} updated, {counts.get('agent_version_inserted', 0)} new versions, "
        f"{counts.get('agent_tool_inserted', 0)} new tools (existing versions are never rewritten)",
        file=ctx.out,
    )
    return 0


def cmd_platform_prompts(ctx: Context, args) -> int:
    """Prompts without an owner (registered by a script, or before sign-in existed) are seen by administrators and
    reviewers only (ADR-043). This gives them to one person of their organization."""
    from .access.cli import cli_runtime
    from .access.sharing import PromptSharing
    from .prompt_service import PromptRegistryService

    runtime = cli_runtime(ctx.profile, ctx.logger)
    if runtime.store is None:
        raise ConfigurationError(f"profile {ctx.profile.name} has no sign-in, so prompts have no owners")
    people = [p for p in runtime.store.find_by_email(args.email) if p.active]
    if len(people) != 1:
        raise ConfigurationError(
            "no single active person with this e-mail has signed in yet; sign in to the app once first"
        )
    listed = PromptRegistryService(ctx.profile, ctx.logger, registry=ctx.registry).prompt_names()
    done = PromptSharing(runtime.store, runtime.authorizer).assign_unowned(
        listed, people[0], report=lambda name: print(f"  {name}", file=ctx.out)
    )
    print(
        f"{len(done)} of {len(listed)} prompts got an owner; the others have one, or belong to an organization where this "
        "person does not change prompts",
        file=ctx.out,
    )
    return 0


def cmd_access_bootstrap(ctx: Context, args) -> int:
    """The default superadmin at installation (UM-D8): each ``email:<address>`` of ``access.bootstrap_superadmins``
    (LIGHTHOUSE_BOOTSTRAP_SUPERADMINS, never in git) becomes an invited person of Platform Team with the platform role
    superadmin; the identity links at their first sign-in. Idempotent; prints no address."""
    from .access.cli import cli_runtime

    entries = ctx.profile.access.bootstrap_superadmins
    if not entries:
        raise ConfigurationError(
            "access.bootstrap_superadmins is empty: set LIGHTHOUSE_BOOTSTRAP_SUPERADMINS="
            "email:<address> in the environment's secret configuration"
        )
    runtime = cli_runtime(ctx.profile, ctx.logger)
    if runtime.admin is None:
        raise ConfigurationError(f"profile {ctx.profile.name} has no sign-in (platform.identity), so it has no people")
    for number, outcome in enumerate(runtime.admin.install_superadmins(entries), 1):
        print(f"default superadmin {number}: {outcome}", file=ctx.out)
    return 0


def _access_mover(ctx: Context):
    from .platform.access_move import AccessStoreMover
    from .platform.access_sql import ops_access_sql, ops_store_for_access
    from .platform.runtime import platform_names, platform_sql

    if ctx.profile.platform is None:
        raise ConfigurationError(f"Profile '{ctx.profile.name}' has no platform tables")
    names = platform_names(ctx.profile)
    source_query, _ = platform_sql(ctx.profile, ctx.logger)
    target_query, target_execute = ops_access_sql(ctx.profile, ctx.logger)
    return AccessStoreMover(
        source_query,
        f"{names.catalog}.{names.marketplace}",
        target_query,
        target_execute,
        ops_store_for_access(ctx.profile).schema,
        ctx.logger,
    )


def cmd_access_store_move(ctx: Context, args) -> int:
    """Copy people, bindings, group mappings, sessions and the audit from the platform store to the operational store
    (PF8, ADR-047), before ``access.store`` is switched to ops. Stop the app first. Exit 1 unless the operational store
    equals the platform store afterwards; ``--refresh`` brings it up to date again. Refused once the operational store is
    in use: copying again would bring back what people suspended, revoked or removed there."""
    from .platform.access_move import AccessMoveError

    if ctx.profile.access.store == "ops":
        raise AccessMoveError(
            "access.store is ops: the operational store is in use, and copying again would bring back what people "
            "suspended, revoked or removed there. Copy only before the switch, with access.store at platform "
            "(LIGHTHOUSE_ACCESS_STORE unset)"
        )
    report = _access_mover(ctx).move(dry_run=args.dry_run, refresh=args.refresh)
    for line in report.lines():
        print(line, file=ctx.out)
    if args.dry_run:
        print(
            "Nothing was written. "
            + (
                "The operational store equals the platform store." if report.whole else f"{report.pending} rows differ."
            ),
            file=ctx.out,
        )
        return 0
    if not report.whole:
        print(
            "The operational store does not equal the platform store: do not switch access.store. Rows are "
            "missing, differ or are extra (see above); run this again with --refresh to bring it up to date.",
            file=ctx.out,
        )
        return 1
    print(
        "The operational store equals the platform store. Set access.store to ops (see the runbook) and restart.",
        file=ctx.out,
    )
    return 0


def cmd_access_store_status(ctx: Context, args) -> int:
    """Rows per access table in the platform store and in the operational store (a store that cannot be read shows -)."""
    counts = _access_mover(ctx).counts()
    for table, (platform, ops) in counts.items():
        print(
            f"{table}: platform {'-' if platform is None else platform}, operational {'-' if ops is None else ops}",
            file=ctx.out,
        )
    people = counts["principal"][1]
    print(
        f"access.store is {ctx.profile.access.store}; the operational store {'holds people' if people else 'is empty'}.",
        file=ctx.out,
    )
    return 0


def cmd_platform_index(ctx: Context, args) -> int:
    """The index of prompts and experiments in the operational store (PF12, ADR-063): ``check`` runs the check until
    every prompt was read (a full pass can take several rounds), ``status`` compares every prompt's digest with what MLflow says now."""
    from .prompt_index.runtime import build_indexer

    indexer = build_indexer(ctx.profile, ctx.logger)
    if indexer is None:
        print("prompt index: off (no operational store, or prompt_index.enabled is false)", file=ctx.out)
        return 0
    if args.index_command == "check":
        read = removed = corrected = rounds = 0
        while rounds < 200:  # a pass is a few rounds; the limit only ends a broken run
            rounds += 1
            prompts, experiments = indexer.run()
            read, removed, corrected = read + prompts.read, removed + prompts.removed, corrected + prompts.corrected
            if prompts.result != "partial":
                break
        print(
            f"prompt index: {prompts.result}; {read} prompts read, {removed} removed, {corrected} differed from MLflow; "
            f"experiments {experiments.result} ({experiments.read})",
            file=ctx.out,
        )
        return 0 if prompts.result == "ok" and experiments.result == "ok" else 1
    found = indexer.compare()  # reads MLflow for every prompt: a diagnostic, so it may take a moment
    state = indexer.index.state()["checks"].get("prompts") or {}
    same = not any(found.values())
    count = len(indexer.index.digests())
    detail = ", ".join(f"{len(v)} {k}" for k, v in found.items() if v)
    print(
        f"prompt index: {f'same as MLflow ({count} prompts compared, versions, aliases and tags too)' if same else f'differs from MLflow ({detail})'}; "
        f"last complete check {state.get('checked_at') or 'never'}, result {state.get('result') or '-'}",
        file=ctx.out,
    )
    return 0 if same else 1


def cmd_platform_releases(ctx: Context, args) -> int:
    """prompt_release (revision 0020, ADR-038): every agent that is not retired gets its published prompt as its
    current release. Re-runnable; publishing in the app does the same for the agents of one prompt."""
    from .platform.prompt_release import sync_for_profile

    if ctx.profile.platform is None:
        raise ConfigurationError(f"Profile '{ctx.profile.name}' has no platform tables")
    status, count, table = sync_for_profile(ctx.profile, ctx.logger)
    print(f"Released {count} published prompts to their agents in {table}: {status}", file=ctx.out)
    return 0 if status != "failed" else 1


def cmd_platform_gateway(ctx: Context, args) -> int:
    """Compare the AI gateway with the Agent Registry and repair the gateway (ADR-039). The app does the same on a
    timer; keys are created in the app, where they are shown once."""
    from .platform.gateway_agents import gateway_agents_from_profile

    if ctx.profile.platform is None:
        raise ConfigurationError(f"Profile '{ctx.profile.name}' has no platform tables")
    gateway = gateway_agents_from_profile(ctx.profile, ctx.logger)
    if not gateway.enabled:
        print("SKIPPED: this profile does not manage its gateway (gateway.admin.kind: none)", file=ctx.out)
        return 0
    r = gateway.check()
    print(
        f"{r.agents} agents in {gateway.admin.label}: {r.added} added, {r.corrected} corrected, {r.removed} removed, "
        f"{r.failed} failed",
        file=ctx.out,
    )
    return 1 if r.failed else 0


def cmd_platform_experiments(ctx: Context, args) -> int:
    """Show each use case's prompt, golden set, judges and checks in its MLflow experiment (X-20). Adds what is
    missing; prompts, datasets and descriptions written by people are not changed."""
    from .platform.experiment_view import ExperimentView
    from .platform.queries import queries_for
    from .platform.runtime import platform_sql
    from .platform.scorer_repository import ScorerRepository
    from .platform.scorer_store import build_scorer_store
    from .platform.use_cases import build_use_case_experiments
    from .prompt_eval import load_records
    from .tracking import activate_use_case_experiment

    if ctx.profile.platform is None:
        raise ConfigurationError(f"Profile '{ctx.profile.name}' has no platform tables")
    queries = queries_for(ctx.profile)
    query, execute = platform_sql(ctx.profile, ctx.logger)
    experiments = build_use_case_experiments(ctx.profile, ctx.logger, query, execute, lambda: queries)
    scorers = ScorerRepository(build_scorer_store(ctx.profile.platform), query, execute, lambda: queries, ctx.logger)
    view = ExperimentView(ctx.profile, ctx.logger, experiments, query, lambda: queries, scorers.load)
    names = sorted(experiments.names())
    if args.use_case:
        names = experiments.specs_of(args.use_case)
        if not names:
            experiments.require_use_case(args.use_case)
            names = [args.use_case]
    saved = _saved_datasets(ctx)

    def records(spec):
        return load_records(spec, golden=saved.golden_name(spec.name) if saved is not None else None, saved=saved)[0]

    for name in names:
        if experiments.experiment_id_of(name) is None and name in experiments.spec_names():
            experiments.adopt_earlier(name)
        if experiments.experiment_id_of(name) is None:
            with contextlib.redirect_stdout(sys.stderr):
                activate_use_case_experiment(ctx.profile, ctx.logger, name)
            experiments.forget()
        print(name, file=ctx.out)
        for result in view.refresh(name, records):
            print(f"  {result.status:<8} {result.name:<20} {result.detail}", file=ctx.out)
    return 0


def cmd_platform_usage(ctx: Context, args) -> int:
    from .platform.usage_source import usage_source_for

    names = _platform(ctx, args)
    source = usage_source_for(ctx.profile, names, ctx.logger, lookback_hours=args.lookback_hours)
    engine = _engine(ctx, args, names)
    try:
        result = source.sync(engine)  # UsageSource port (R13): the profile picks the gateway log
    finally:
        engine.dispose()
    print(f"{'Synced ' if result.status == 'synced' else ''}{result.detail}", file=ctx.out)
    return 0


def cmd_platform_genie(ctx: Context, args) -> int:
    from databricks.sdk import WorkspaceClient

    from .platform.connection import resolve_warehouse
    from .platform.genie import GenieSpaces

    names = _platform(ctx, args)
    client = WorkspaceClient()
    configured = ctx.profile.platform.genie_space_id if ctx.profile.platform else None
    warehouse = resolve_warehouse(
        client, args.warehouse or (ctx.profile.platform.warehouse_id if ctx.profile.platform else None)
    )
    space = GenieSpaces(client, ctx.logger).ensure(names, warehouse, configured)
    print(f"Genie space {space.title}: {space.space_id} ({'created' if space.created else 'existing'})", file=ctx.out)
    print("The claims copilot finds it by title; set LIGHTHOUSE_GENIE_SPACE_ID to pin it.", file=ctx.out)
    return 0


def cmd_platform_app_grants(ctx: Context, args) -> int:
    from sqlalchemy import text

    from .platform.app_grants import experiment_permission, grant_statements

    names = _platform(ctx, args)
    statements = grant_statements(names, args.principal, args.prompt_schema, authoring=args.authoring)
    if args.dry_run:
        print(";\n".join(statements) + ";", file=ctx.out)
        if args.authoring:
            print(f"-- and CAN_EDIT on experiment {ctx.profile.experiment} for {args.principal}", file=ctx.out)
        return 0
    engine = _engine(ctx, args, names)
    try:
        with engine.connect() as connection:
            for statement in statements:
                connection.execute(text(statement))
    finally:
        engine.dispose()
    print(f"Granted {len(statements)} privileges sets to {args.principal}", file=ctx.out)
    if args.authoring:
        from databricks.sdk import WorkspaceClient

        experiment_id = experiment_permission(WorkspaceClient(), ctx.profile.experiment, args.principal)
        print(f"CAN_EDIT on experiment {ctx.profile.experiment} ({experiment_id}) for {args.principal}", file=ctx.out)
    return 0


def _lakebase_settings(args, action: str) -> tuple[str, str, str]:
    """(project, branch, database) from the arguments, the environment or config/workspace.yaml."""
    from .platform.workspace_config import WorkspaceConfig, load_workspace_config

    def configured(attribute: str) -> str:
        try:
            value = getattr(load_workspace_config(), attribute)
        except (ConfigurationError, OSError):
            return ""
        return "" if WorkspaceConfig.is_placeholder(value) else value

    project = args.project or os.environ.get("LIGHTHOUSE_LAKEBASE_INSTANCE") or configured("lakebase_project")
    branch = (
        args.branch or os.environ.get("LIGHTHOUSE_LAKEBASE_BRANCH") or configured("lakebase_branch") or "production"
    )
    database = (
        args.database
        or os.environ.get("LIGHTHOUSE_LAKEBASE_DATABASE")
        or configured("lakebase_database")
        or "databricks_postgres"
    )
    if not project:
        raise ConfigurationError(
            f"lakebase {action}: no Lakebase project (--project, LIGHTHOUSE_LAKEBASE_INSTANCE or config/workspace.yaml)"
        )
    return project, branch, database


def cmd_platform_lakebase_check(ctx: Context, args) -> int:
    from databricks.sdk import WorkspaceClient

    from .platform.lakebase_access import lakebase_connector
    from .platform.lakebase_check import OK, UNKNOWN, check, report

    project, branch, database = _lakebase_settings(args, "check")
    try:
        client = WorkspaceClient()
    except Exception as exc:  # the SDK's message names the host and the configuration: not for a ticket
        ctx.logger.warning("lakebase_check_no_sign_in", extra={"error_type": type(exc).__name__})
        line = (UNKNOWN, "workspace", "not signed in to a workspace (`databricks auth login`, or run it in a notebook)")
        print(report([line]), file=ctx.out)
        return 1
    role = args.principal
    if not role:
        try:
            role = client.apps.get(args.app).service_principal_client_id
        except Exception as exc:  # the rest of the check still says something
            ctx.logger.warning("lakebase_check_app_unknown", extra={"error_type": type(exc).__name__})
    lines = check(project, branch, database, client, lakebase_connector(project, branch, database), role or None)
    print(report(lines), file=ctx.out)
    return 0 if all(status == OK for status, _, _ in lines) else 1


def cmd_platform_lakebase_grant_app(ctx: Context, args) -> int:
    """X-71: the app's Lakebase role and its schemas; read-only unless --apply."""

    from .platform.lakebase_access import LakebaseAccess, lakebase_connector

    project, branch, database = _lakebase_settings(args, "grant-app")
    principal = args.principal
    if not principal:
        from databricks.sdk import WorkspaceClient

        principal = WorkspaceClient().apps.get(args.app).service_principal_client_id
    access = LakebaseAccess(lakebase_connector(project, branch, database), ctx.logger)
    result = (access.apply if args.apply else access.report)(principal, database)
    verb = "done" if args.apply else "to do"
    print(f"Lakebase project {project} ({branch}), database {database}, app role {principal}:", file=ctx.out)
    for what, statements in result.steps:
        print(f"  {verb}: {what}", file=ctx.out)
        if not args.apply:
            for sql in statements:
                print(f"      {sql};", file=ctx.out)
    for note in result.notes:
        print(f"  note: {note}", file=ctx.out)
    if not args.apply:
        print("Read-only. Run again with --apply to do it (re-runnable).", file=ctx.out)
    return 0


def cmd_platform_verify(ctx: Context, args) -> int:
    from .platform.verification import SetupVerifier

    names = _platform(ctx, args)
    engine = _engine(ctx, args, names)
    try:
        report = SetupVerifier(ctx.profile, names, engine, ctx.logger, environment=args.environment).run(
            migrate=not args.no_migrate, vectors=not args.no_vectors, index_timeout_s=args.index_timeout
        )
    finally:
        engine.dispose()
    for check in report.checks:
        print(f"{check.status:<5} {check.step:<13} {check.detail}", file=ctx.out)
    print("Setup verified." if report.passed else "Setup NOT verified: see FAIL lines.", file=ctx.out)
    return 0 if report.passed else 1


def _sql_functions(engine):
    """query(sql) -> list[dict] and execute(sql) on an engine (colons escaped: no bind parameters)."""
    from sqlalchemy import text

    def query(sql: str) -> list[dict]:
        with engine.connect() as connection:
            return [dict(r._mapping) for r in connection.execute(text(sql.replace(":", "\\:")))]

    def execute(sql: str) -> None:
        with engine.connect() as connection:
            connection.execute(text(sql.replace(":", "\\:")))
            if hasattr(connection, "commit"):
                connection.commit()

    return query, execute


def _prompt_schema(args, names) -> str:
    return args.prompt_schema or f"{names.prefix}lighthouse"


def cmd_platform_access_check(ctx: Context, args) -> int:
    from databricks.sdk import WorkspaceClient

    from .platform.access_check import AccessChecker, render
    from .platform.model_catalog import load_model_catalog

    names = _platform(ctx, args)
    services = [e.model_service for e in load_model_catalog() if e.status in ("approved", "candidate")]
    platform = ctx.profile.platform
    results = AccessChecker(
        WorkspaceClient(),
        names,
        ctx.logger,
        _prompt_schema(args, names),
        warehouse_id=args.warehouse or (platform.warehouse_id if platform else None),
        app_name=args.app_name,
        vector_search_endpoint=platform.vector_search_endpoint if platform else "lighthouse-vs",
        model_services=services,
        experiment=ctx.profile.experiment,
        ops_store_kind=ctx.profile.ops_store.kind,
    ).run()
    ok = render(results, lambda line: print(line, file=ctx.out))
    return 0 if ok else 1


def _build_doctor_runner(ctx: Context, args):
    """Wire the doctor to the real workspace (shared with the app's Doctor page). Tests replace this."""
    from .platform.doctor.wiring import build_doctor_runner

    return build_doctor_runner(
        ctx.profile,
        ctx.logger,
        catalog=args.catalog,
        prefix=args.prefix,
        warehouse=args.warehouse,
        app_name=args.app_name,
        prompt_schema=args.prompt_schema,
        workspace_file=args.workspace_file,
        databricks_profile=args.databricks_profile,
    )


def cmd_platform_doctor(ctx: Context, args) -> int:
    """Read-only report: access you have and lack, differences from config/workspace.yaml, what to ask for."""
    from .platform.doctor.report import DoctorReport

    result = _build_doctor_runner(ctx, args).run()
    report = DoctorReport(result.findings, user_hint=result.user)
    ok = report.render(lambda line: print(line, file=ctx.out))
    out_dir = Path(args.out_dir)
    markdown = report.write_markdown(out_dir)
    suggested = report.write_suggested(out_dir, result.found)
    print(f"\nReport: {markdown}\nSuggested values: {suggested}", file=ctx.out)
    return 0 if ok else 1


def cmd_platform_workspace(ctx: Context, args) -> int:
    """``platform workspace bundle-vars``: config/workspace.yaml -> the bundle's variable overrides."""
    from .platform.workspace_config import bundle_variables, load_workspace_config

    catalog = args.catalog or (ctx.profile.platform.catalog if ctx.profile.platform else None)
    if not catalog:
        raise ConfigurationError("bundle-vars needs --catalog (an existing catalog) or a profile with platform.catalog")
    warehouse = args.warehouse or (ctx.profile.platform.warehouse_id if ctx.profile.platform else None) or ""
    variables = bundle_variables(load_workspace_config(args.workspace_file), catalog, warehouse)
    target = Path(args.out)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(variables, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {target} ({', '.join(sorted(variables))})", file=ctx.out)
    return 0


def cmd_platform_seed(ctx: Context, args) -> int:
    from .platform.dialect import dialect_for
    from .platform.seed_pack import MlflowWorkspace, SeedExporter, SeedImporter, SeedPack, access_home

    names = _platform(ctx, args)
    directory = Path(args.dir)
    engine = _engine(ctx, args, names)
    query, execute = _sql_functions(engine)
    try:
        if args.seed_command == "export":
            from .rubric import SPEC_DIR

            hidden = []
            if ctx.profile.environment == "databricks":
                from databricks.sdk import WorkspaceClient

                client = WorkspaceClient()
                user = client.current_user.me().user_name or ""
                hidden = [
                    user.split("@")[0],
                    str(client.get_workspace_id()),
                    (client.config.host or "").replace("https://", ""),
                ]
            exporter = SeedExporter(
                names,
                _prompt_schema(args, names),
                query,
                MlflowWorkspace(ctx.logger),
                ctx.logger,
                app_name=args.app_name,
                dialect=dialect_for(ctx.profile),
                use_cases=[p.stem for p in SPEC_DIR.glob("*.yaml")],
                workspace_values=hidden,
                access_home=access_home(ctx.profile, ctx.logger),
            )
            pack, report = exporter.export(include_usage=args.include_usage)
            pack.write(directory)
            for step, status, detail in report.rows:
                print(f"{status:<5} {step:<40} {detail}", file=ctx.out)
            print(f"Seed pack written to {directory} ({json.dumps(pack.manifest['counts'])})", file=ctx.out)
            return 0
        if getattr(args, "background", False):
            return _queue_seed_import(ctx, args, names, directory)
        pack = SeedPack.read(directory)
        report = SeedImporter(
            names,
            _prompt_schema(args, names),
            query,
            execute,
            MlflowWorkspace(ctx.logger),
            ctx.logger,
            experiment=args.experiment or ctx.profile.experiment,
            app_name=args.app_name,
            dialect=dialect_for(ctx.profile),
            access_home=access_home(ctx.profile, ctx.logger),
        ).run(pack, include_usage=args.include_usage)
        for step, status, detail in report.rows:
            print(f"{status:<5} {step:<40} {detail}", file=ctx.out)
        print("Seed imported." if report.passed else "Seed import incomplete: see FAIL lines.", file=ctx.out)
        return 0 if report.passed else 1
    finally:
        engine.dispose()


def _queue_seed_import(ctx: Context, args, names, directory: Path) -> int:
    """``seed import --background`` (Q9): queue a ``seed.import`` job for the worker service instead of running in
    place. Only where jobs are kept in the operational store (a job queued in this process's memory would never run).
    The CLI is the operator's tool, run with the platform's own credentials, so the job is queued as a system job."""
    from . import dataset_jobs
    from .jobs import OpenJobAccess, Requester, build_job_service

    if ctx.profile.ops_store.kind == "none":
        print(
            "This profile keeps jobs in memory, so no worker would pick the import up: run it without --background.",
            file=sys.stderr,
        )
        return 2
    pack_dir = directory.resolve()
    if not (pack_dir / "manifest.json").exists():
        print(f"No seed pack in {pack_dir} (manifest.json is missing).", file=sys.stderr)
        return 2
    service = build_job_service(ctx.profile, access=OpenJobAccess(), logger=ctx.logger)
    started = service.enqueue(
        Requester(principal_id=os.environ.get("LIGHTHOUSE_PRINCIPAL_ID") or None, org_id=None),
        dataset_jobs.SEED_IMPORT,
        dataset_jobs.SeedJob(
            directory=str(pack_dir),
            app_name=args.app_name,
            prompt_schema=_prompt_schema(args, names),
            experiment=args.experiment,
            include_usage=args.include_usage,
        ),
    )
    state = "queued" if started.created else "already queued"
    print(f"Seed import {state} as job {started.job.job_id}; follow it on the Activity page.", file=ctx.out)
    return 0


# ---------------------------------------------------------------- parser and entry point
def _common(parser: argparse.ArgumentParser, suppress: bool) -> None:
    default = argparse.SUPPRESS if suppress else None
    parser.add_argument(
        "--profile", default=default, help="Profile name or YAML path (default: $LIGHTHOUSE_PROFILE or local)"
    )
    parser.add_argument("--prompt-name", default=default, help="Override the profile's prompt name")
    parser.add_argument(
        "--env",
        action="append",
        metavar="KEY=VALUE",
        default=default,
        help="Set a non-secret profile input (repeatable)",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        default=argparse.SUPPRESS if suppress else False,
        help="Show structured INFO logs on stderr",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="lighthouse", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--version", action="version", version=f"lighthouse {__version__}")
    _common(parser, suppress=False)
    commands = parser.add_subparsers(dest="command", required=True, metavar="command")

    prompt = commands.add_parser("prompt", help="Inspect registered prompt versions and drafts")
    prompt_commands = prompt.add_subparsers(dest="prompt_command", required=True, metavar="action")
    listing = prompt_commands.add_parser("list", help="Versions, aliases and change notes")
    listing.add_argument("--limit", type=int, default=0, help="Show only the newest N versions")
    listing.set_defaults(handler=cmd_prompt_list)
    show = prompt_commands.add_parser("show", help="Metadata and template for one reference")
    show.add_argument("ref", help=REF_HELP)
    show.add_argument(
        "--template-only", action="store_true", help="Print only the template (e.g. to start a draft file)"
    )
    show.set_defaults(handler=cmd_prompt_show)
    diff = prompt_commands.add_parser("diff", help="Diff two references (versions, aliases, drafts)")
    diff.add_argument("old", help=REF_HELP)
    diff.add_argument("new", help=REF_HELP)
    diff.add_argument(
        "--by",
        choices=("sentence", "line"),
        default="sentence",
        help="Compare by sentence (default; prompts are often one paragraph) or line",
    )
    diff.set_defaults(handler=cmd_prompt_diff)
    for sub in (listing, show, diff):
        _common(sub, suppress=True)

    cases = commands.add_parser("cases", help="List golden case IDs for try")
    cases.add_argument("--dataset", help="Golden JSONL (default: data/golden_eval_dataset.jsonl)")
    cases.set_defaults(handler=cmd_cases)

    trial = commands.add_parser("try", help="Run one golden case with a prompt and model")
    trial.add_argument("--prompt", default="@champion", help=f"{REF_HELP} (default: @champion, the published version)")
    trial.add_argument("--case", required=True, help="Golden case ID (see: lighthouse cases)")
    trial.add_argument("--model", help="Logical app model from the profile (default: profile app_model)")
    trial.add_argument("--dataset", help="Golden JSONL (default: data/golden_eval_dataset.jsonl)")
    trial.add_argument("--experiment", help="Override the profile's MLflow experiment for the trace")
    trial.add_argument("--json", action="store_true", help="Machine-readable result")
    trial.set_defaults(handler=cmd_try)

    evaluation = commands.add_parser(
        "eval", help="Golden evaluation: hard gates + weighted rubric + LLM judges -> review score"
    )
    evaluation.add_argument(
        "--config",
        help="ID of a saved configuration (Use cases → Configurations): runs exactly its "
        "dataset version, scorers, prompts and models; --prompt and --model pick one run of it",
    )
    evaluation.add_argument("--prompt", help=f"{REF_HELP}; required without --config")
    evaluation.add_argument("--baseline", help=f"Also evaluate this {REF_HELP} and compare")
    evaluation.add_argument(
        "--spec", help="Evaluation spec name in config/evals or a YAML path (default: the profile prompt's spec)"
    )
    evaluation.add_argument("--model", help="Logical app model from the profile (default: profile app_model)")
    evaluation.add_argument("--judge-model", help="Logical judge model (default: profile judge_model)")
    evaluation.add_argument(
        "--baseline-optional",
        action="store_true",
        help="Skip the baseline (with a notice) when it cannot be resolved, e.g. @champion before the first approval",
    )
    evaluation.add_argument(
        "--no-judges", action="store_true", help="Deterministic gates and rubric only (fast; combined = rubric)"
    )
    evaluation.add_argument(
        "--scorer-mode",
        choices=("deterministic", "llm-judges"),
        default="llm-judges",
        help="Job-friendly form of --no-judges (deterministic = no judges)",
    )
    evaluation.add_argument("--dataset", help="Override: golden JSONL path or mlflow:<dataset name>")
    evaluation.add_argument("--limit", type=int, default=0, help="Evaluate only the first N cases")
    evaluation.add_argument("--experiment", help="Override the profile's MLflow experiment")
    evaluation.add_argument("--json", action="store_true", help="Machine-readable result")
    evaluation.add_argument(
        "--review-session",
        action="store_true",
        help="Also create a Review App labeling session with the run's traces "
        "(skipped with a notice where the workspace does not offer it)",
    )
    evaluation.add_argument(
        "--review-user", action="append", help="Reviewer (workspace user) assigned to the review session; repeatable"
    )
    evaluation.set_defaults(handler=cmd_eval)

    promote = commands.add_parser(
        "promote", help="Human review gate: approve (move alias) or reject a version with evidence"
    )
    promote.add_argument("--prompt", required=True, help="Registered version: <version> | @<alias> | latest")
    promote.add_argument("--run", required=True, help="Run ID of the lighthouse eval run used as evidence")
    promote.add_argument("--reviewer", required=True, help="Reviewer name and role")
    promote.add_argument("--rationale", required=True, help="Why (judge rationales, failures and traces reviewed)")
    promote.add_argument("--alias", default="champion", help="Alias to move on approval (default: champion)")
    promote.add_argument("--reject", action="store_true", help="Record a rejection; no alias change")
    promote.add_argument("--dry-run", action="store_true", help="Run the checks and show the record only")
    promote.set_defaults(handler=cmd_promote)
    access_cmd = commands.add_parser("access", help="People and roles (access control, ADR-028)")
    access_actions = access_cmd.add_subparsers(dest="access_command", required=True, metavar="action")
    bootstrap = access_actions.add_parser(
        "bootstrap", help="Install the default superadmin from access.bootstrap_superadmins (idempotent)"
    )
    bootstrap.set_defaults(handler=cmd_access_bootstrap)
    store_cmd = access_actions.add_parser(
        "store", help="Where people, bindings, sessions and the audit live (PF8, ADR-047)"
    )
    store_actions = store_cmd.add_subparsers(dest="store_command", required=True, metavar="action")
    store_move = store_actions.add_parser(
        "move",
        help="Copy the access tables from the platform store to the operational store before the switch "
        "(compares every row; exit 1 unless they are equal afterwards; refused once the operational store is in use)",
    )
    store_move.add_argument(
        "--dry-run", action="store_true", help="Count what is missing, differs or is extra; write nothing"
    )
    store_move.add_argument(
        "--refresh",
        action="store_true",
        help="Bring the operational store up to date: write missing rows, overwrite differing ones, remove extra ones",
    )
    store_move.set_defaults(handler=cmd_access_store_move)
    store_status = store_actions.add_parser("status", help="Rows per access table in each store")
    store_status.set_defaults(handler=cmd_access_store_status)
    for sub in (cases, trial, evaluation, promote, bootstrap, store_move, store_status):
        _common(sub, suppress=True)

    platform = commands.add_parser(
        "platform", help="AI Marketplace data platform on Unity Catalog (schema migrations, models)"
    )
    platform_commands = platform.add_subparsers(dest="platform_command", required=True, metavar="area")
    db = platform_commands.add_parser("db", help="Schema migrations (Alembic on a SQL warehouse)")
    db_commands = db.add_subparsers(dest="db_command", required=True, metavar="action")
    db_actions = {
        "history": db_commands.add_parser("history", help="Revisions, oldest first (offline)"),
        "sql": db_commands.add_parser("sql", help="SQL an upgrade would run (offline review)"),
        "current": db_commands.add_parser("current", help="Applied revision in the workspace"),
        "upgrade": db_commands.add_parser("upgrade", help="Apply revisions (default: to head)"),
        "downgrade": db_commands.add_parser("downgrade", help="Revert to a revision (or -1)"),
        "restore-sql": db_commands.add_parser(
            "restore-sql", help="RESTORE TABLE statements for a migration run's restore points"
        ),
    }
    db_actions["sql"].add_argument("--from", dest="start", help="Start revision (default: base)")
    db_actions["sql"].add_argument("--to", default="head", help="Target revision (default: head)")
    db_actions["upgrade"].add_argument("--to", default="head", help="Target revision (default: head)")
    db_actions["downgrade"].add_argument("--to", required=True, help="Target revision, e.g. -1")
    db_actions["restore-sql"].add_argument("run_id", help="Migration run ID printed by upgrade")
    ops = platform_commands.add_parser(
        "ops", help="Operational store for background jobs (Postgres: job tables and PgQueuer's queue)"
    )
    ops_commands = ops.add_subparsers(dest="ops_command", required=True, metavar="action")
    ops_actions = {
        "status": ops_commands.add_parser("status", help="OK, SKIPPED (no store), BEHIND or UNREACHABLE"),
        "history": ops_commands.add_parser("history", help="Revisions of the store, oldest first (offline)"),
        "sql": ops_commands.add_parser("sql", help="SQL an upgrade would run (offline review)"),
        "current": ops_commands.add_parser("current", help="Applied revision of the store"),
        "upgrade": ops_commands.add_parser("upgrade", help="Apply our revisions, then PgQueuer's upgrade"),
        "downgrade": ops_commands.add_parser("downgrade", help="Revert our revisions (PgQueuer's tables stay)"),
        "grant": ops_commands.add_parser(
            "grant", help="Let a principal run jobs here (the app's service principal; run as the schema's owner)"
        ),
    }
    ops_actions["grant"].add_argument(
        "--principal", required=True, help="Postgres role of the principal (a service principal's application ID)"
    )
    ops_actions["sql"].add_argument("--to", default="head", help="Target revision (default: head)")
    ops_actions["upgrade"].add_argument("--to", default="head", help="Target revision (default: head)")
    ops_actions["upgrade"].add_argument(
        "--skip-queue", action="store_true", help="Do not run PgQueuer's upgrade (it runs only at head anyway)"
    )
    ops_actions["downgrade"].add_argument("--to", required=True, help="Target revision, e.g. base")
    for sub in ops_actions.values():
        _common(sub, suppress=True)
        sub.set_defaults(handler=cmd_platform_ops)
    models = platform_commands.add_parser("models", help="Governed model catalog")
    models_commands = models.add_subparsers(dest="models_command", required=True, metavar="action")
    model_actions = [
        models_commands.add_parser("list", help="Models and rates from config/"),
        models_commands.add_parser(
            "sync", help="Merge the model list and rate card into the catalog tables; models saved in the app stay"
        ),
    ]
    for sub in model_actions:
        sub.add_argument("--file", help="Model catalog YAML (default: config/model_catalog.yaml)")
        sub.add_argument("--pricing-file", help="Rate card YAML (default: config/model_pricing.yaml)")
    usage = platform_commands.add_parser("usage", help="Gateway usage copy for the dashboard")
    usage_commands = usage.add_subparsers(dest="usage_command", required=True, metavar="action")
    usage_sync = usage_commands.add_parser(
        "sync",
        help="Copy new gateway usage rows (platform.usage_source; Databricks: system.ai_gateway.usage, Kong: its call log) into <obs>.gateway_usage",
    )
    usage_sync.add_argument(
        "--lookback-hours",
        type=int,
        default=48,
        help="Re-scan this many hours before the newest copied row (default 48)",
    )
    usage_sync.set_defaults(handler=cmd_platform_usage)
    verify = platform_commands.add_parser(
        "verify", help="End-to-end check: migrations, catalog, gateway, knowledge, vectors, views"
    )
    verify.add_argument("--no-migrate", action="store_true", help="Do not apply migrations")
    verify.add_argument("--no-vectors", action="store_true", help="Skip Vector Search (step 7)")
    verify.add_argument(
        "--index-timeout", type=int, default=1800, help="Seconds to wait for the vector index (default 1800)"
    )
    verify.add_argument("--environment", default="dev", help="Request tag lh_environment")
    verify.set_defaults(handler=cmd_platform_verify)
    genie = platform_commands.add_parser("genie", help="Genie space over the synthetic claims tables")
    genie_commands = genie.add_subparsers(dest="genie_command", required=True, metavar="action")
    genie_ensure = genie_commands.add_parser("ensure", help="Find or create the claims Genie space")
    genie_ensure.set_defaults(handler=cmd_platform_genie)
    app_cmd = platform_commands.add_parser("app", help="Access for an application identity")
    app_commands = app_cmd.add_subparsers(dest="app_command", required=True, metavar="action")
    app_grants = app_commands.add_parser("grants", help="Grant Unity Catalog access to an app's service principal")
    app_grants.add_argument("--principal", required=True, help="Service principal application ID")
    app_grants.add_argument("--prompt-schema", help="Schema of the prompt registry (e.g. dev_<you>_lighthouse)")
    app_grants.add_argument(
        "--authoring",
        action="store_true",
        help="Also allow authoring from the app: register prompt versions, review/publish, "
        "evaluation datasets, release records, and CAN_EDIT on the experiment",
    )
    app_grants.add_argument("--dry-run", action="store_true", help="Print the GRANT statements only")
    app_grants.set_defaults(handler=cmd_platform_app_grants)
    lakebase = platform_commands.add_parser("lakebase", help="Lakebase access for the app (X-71)")
    lakebase_commands = lakebase.add_subparsers(dest="lakebase_command", required=True, metavar="action")
    grant_app = lakebase_commands.add_parser(
        "grant-app",
        help="Make the app's service principal a Lakebase role that owns its conversation schema and may run jobs "
        "(read-only report unless --apply)",
    )
    grant_app.add_argument("--app", default="lighthouse-demo-dev", help="Databricks App name (its service principal)")
    grant_app.add_argument("--principal", help="The service principal's application ID, in place of --app")
    grant_app.add_argument(
        "--project", help="Lakebase project (default: LIGHTHOUSE_LAKEBASE_INSTANCE, config/workspace.yaml)"
    )
    grant_app.add_argument("--branch", help="Project branch (default: config, else production)")
    grant_app.add_argument("--database", help="Database (default: config, else databricks_postgres)")
    grant_app.add_argument("--apply", action="store_true", help="Do it; without it the command only reports")
    grant_app.set_defaults(handler=cmd_platform_lakebase_grant_app)
    check = lakebase_commands.add_parser(
        "check",
        help="What the project has of what the app needs (read-only; no host, token or person in the output; "
        "exit 1 unless everything is OK)",
    )
    check.add_argument("--app", default="lighthouse-demo-dev", help="Databricks App name (its service principal)")
    check.add_argument("--principal", help="The service principal's application ID, in place of --app")
    check.add_argument(
        "--project", help="Lakebase project (default: LIGHTHOUSE_LAKEBASE_INSTANCE, config/workspace.yaml)"
    )
    check.add_argument("--branch", help="Project branch (default: config, else production)")
    check.add_argument("--database", help="Database (default: config, else databricks_postgres)")
    check.set_defaults(handler=cmd_platform_lakebase_check)
    access = platform_commands.add_parser(
        "access-check", help="List the permissions and features the setup needs and what is missing (read-only)"
    )
    access.add_argument("--app-name", default="lighthouse-demo-dev", help="Databricks App name")
    access.add_argument("--prompt-schema", help="Prompt registry schema (default: <prefix>lighthouse)")
    access.set_defaults(handler=cmd_platform_access_check)
    doctor = platform_commands.add_parser(
        "doctor",
        help="Check access and config/workspace.yaml against the workspace; report what to ask for (read-only)",
    )
    doctor.add_argument(
        "--app-name", help="Databricks App name (default: config/workspace.yaml, else lighthouse-demo-dev)"
    )
    doctor.add_argument("--prompt-schema", help="Prompt registry schema (default: <prefix>lighthouse)")
    doctor.add_argument("--workspace-file", help="Workspace file (default: config/workspace.yaml)")
    doctor.add_argument(
        "--databricks-profile",
        help="Databricks CLI profile (default: standard SDK sign-in; never picked automatically)",
    )
    doctor.add_argument(
        "--out-dir",
        default="doctor-out",
        help="Where the report and suggested values are written (default: doctor-out, not committed)",
    )
    doctor.set_defaults(handler=cmd_platform_doctor)
    workspace = platform_commands.add_parser("workspace", help="Per-workspace values (config/workspace.yaml, ADR-025)")
    workspace_commands = workspace.add_subparsers(dest="workspace_command", required=True, metavar="action")
    bundle_vars = workspace_commands.add_parser(
        "bundle-vars", help="Write the bundle's variable-overrides.json from config/workspace.yaml"
    )
    bundle_vars.add_argument("--workspace-file", help="Workspace file (default: config/workspace.yaml)")
    bundle_vars.add_argument(
        "--out",
        default=str(Path(".databricks") / "bundle" / "dev" / "variable-overrides.json"),
        help="Output file (default: .databricks/bundle/dev/variable-overrides.json)",
    )
    bundle_vars.set_defaults(handler=cmd_platform_workspace)
    agents = platform_commands.add_parser("agents", help="Agent Registry Marketplace agents (config/evals/*.yaml)")
    agents_commands = agents.add_subparsers(dest="agents_command", required=True, metavar="action")
    agent_actions = [
        agents_commands.add_parser("list", help="Check and list the configured agents (offline)"),
        agents_commands.add_parser("sync", help="Write the configured agents into the registry tables"),
    ]
    for sub in agent_actions:
        sub.add_argument("--spec-dir", help="Evaluation specs folder (default: config/evals)")
        sub.set_defaults(handler=cmd_platform_agents)
    agent_actions[1].add_argument(
        "--new-only",
        action="store_true",
        help="Only agents that are not registered yet; registered ones stay as they are",
    )
    owners = platform_commands.add_parser("prompts", help="Owners of prompts (ADR-043)")
    assign = owners.add_subparsers(dest="prompts_command", required=True, metavar="action").add_parser(
        "assign-owner", help="Give every prompt without an owner to one person of its organization"
    )
    assign.add_argument(
        "--email", required=True, help="E-mail of a developer or org admin who has signed in to the app"
    )
    assign.set_defaults(handler=cmd_platform_prompts)
    index = platform_commands.add_parser("index", help="Index of prompts and experiments (PF12, ADR-063)")
    index_actions = index.add_subparsers(dest="index_command", required=True, metavar="action")
    index_actions.add_parser(
        "check", help="Read MLflow until the index equals it (every prompt and experiment)"
    ).set_defaults(handler=cmd_platform_index)
    index_actions.add_parser("status", help="Whether the index equals MLflow; exit 1 when it differs").set_defaults(
        handler=cmd_platform_index
    )
    releases = platform_commands.add_parser("releases", help="Prompts released to agents (prompt_release, ADR-038)")
    releases.add_subparsers(dest="releases_command", required=True, metavar="action").add_parser(
        "sync", help="Give every agent that is not retired its published prompt as its current release"
    ).set_defaults(handler=cmd_platform_releases)
    gateway = platform_commands.add_parser("gateway", help="Agents in the AI gateway (ADR-039)")
    gateway.add_subparsers(dest="gateway_command", required=True, metavar="action").add_parser(
        "sync", help="Compare the gateway with the Agent Registry and repair the gateway"
    ).set_defaults(handler=cmd_platform_gateway)
    shown = platform_commands.add_parser("experiments", help="What each use case's MLflow experiment shows")
    shown_sync = shown.add_subparsers(dest="experiments_command", required=True, metavar="action").add_parser(
        "sync", help="Add the prompt, golden set, judges and list of checks where they are missing"
    )
    shown_sync.add_argument("--use-case", help="Only this use case (default: all)")
    shown_sync.set_defaults(handler=cmd_platform_experiments)
    seed = platform_commands.add_parser("seed", help="Demo state of one environment -> files -> another environment")
    seed_commands = seed.add_subparsers(dest="seed_command", required=True, metavar="action")
    seed_actions = [
        seed_commands.add_parser(
            "export", help="Read prompts, datasets, evaluations, decisions and app settings into a seed pack directory"
        ),
        seed_commands.add_parser(
            "import",
            help="Write a seed pack into this environment (idempotent; after migrations and the bundle deploy)",
        ),
    ]
    for sub in seed_actions:
        sub.add_argument("--dir", default="seed/demo", help="Seed pack directory (default: seed/demo)")
        sub.add_argument("--app-name", default="lighthouse-demo-dev", help="App whose settings are carried")
        sub.add_argument("--prompt-schema", help="Prompt registry schema (default: <prefix>lighthouse)")
        sub.add_argument(
            "--include-usage",
            action="store_true",
            help="Also carry usage history (model calls, gateway usage, vector queries)",
        )
        sub.set_defaults(handler=cmd_platform_seed)
    seed_actions[1].add_argument("--experiment", help="MLflow experiment for datasets and runs (default: profile)")
    seed_actions[1].add_argument(
        "--background",
        action="store_true",
        help="Queue a seed.import job for the worker service instead of running here (needs ops_store)",
    )
    for sub in (
        *db_actions.values(),
        *model_actions,
        usage_sync,
        verify,
        genie_ensure,
        app_grants,
        access,
        doctor,
        bundle_vars,
        *seed_actions,
        *agent_actions,
    ):
        _common(sub, suppress=True)
        sub.add_argument("--catalog", help="Override platform.catalog")
        sub.add_argument("--prefix", help="Override platform.schema_prefix (e.g. dev_<user>_)")
        sub.add_argument("--warehouse", help="SQL warehouse ID (default: profile or first available)")
    for sub in db_actions.values():
        sub.set_defaults(handler=cmd_platform_db)
    for sub in model_actions:
        sub.set_defaults(handler=cmd_platform_models)
    return parser


def main(argv: list[str] | None = None, out: TextIO | None = None, context_factory: Callable | None = None) -> int:
    out = out or sys.stdout
    if os.environ.get("LIGHTHOUSE_EXIT_WITH_PARENT"):  # an evaluation job's child: end with its worker (Q6)
        from .eval_jobs import exit_with_parent

        exit_with_parent()
    args = build_parser().parse_args(argv)
    try:
        ctx = (context_factory or bootstrap)(args, out)
        return args.handler(ctx, args)
    except LighthouseError as exc:
        cause = f" (cause: {type(exc.__cause__).__name__}: {exc.__cause__})" if exc.__cause__ else ""
        print(f"error: {exc}{cause}", file=sys.stderr)
        if not getattr(args, "verbose", False):
            print("(re-run with -v for structured logs)", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
