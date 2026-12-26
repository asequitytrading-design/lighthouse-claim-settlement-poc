"""Platform operations as worker schedules and job kinds (spec-async-jobs Q10, QD-1).

Job kinds (a route answers ``202`` with the job ID; the result shows where it was started and in Activity):
- ``platform.doctor``: the read-only setup doctor (permission ``doctor.run``); its result is the Doctor page's view;
- ``platform.gateway_check``: the gateway check on request (``org.settings.manage``), as the schedule runs it;
- ``release.record``: an approval's evidence (human assessment on the run's traces, the ``release_decision`` row;
  ADR-016), which used to be a thread after the approval was written. The approval itself is written before, so the
  worker records it as the system (no second access check) and retries a failure before anything is written; when
  the job cannot be queued at all, the app records the evidence itself (``PromptRegistryService._record_evidence``).

Kept synchronous on purpose (QD-1: quick writes stay synchronous, decided 2026-12-21): creating or removing an agent's
gateway key (the key is shown once and never stored, also not in a job's result), stopping and resuming an agent.

Schedules (``lighthouse_poc.jobs.schedules``), which used to be daemon threads of the API process:
- ``gateway.check``: compare the AI gateway with the Agent Registry and repair it (ADR-039), every
  ``gateway.admin.check_seconds`` while the profile manages its gateway;
- ``usage.collect``: Kong's call log into ``gateway_usage`` (B3), every ``platform.usage_collect_seconds`` with
  ``usage_source: kong_log``;
- ``prompts.index_check``: the index of prompts and experiments against MLflow (PF12, ADR-063), every
  ``prompt_index.check_seconds`` while an operational store is configured; ``prompts.index_check`` is also a job kind, asked
  when a list is opened and the last complete check is older (an embedded worker sleeps with the app).

The worker imports this module (``lighthouse_worker.main.KIND_MODULES``); importing it registers everything. What a
round needs (the gateway's state, a warehouse engine) is built once per profile and kept, so a round every 15 seconds
does not open a new engine each time.
"""

from __future__ import annotations

import logging
import threading
from typing import Any, Callable

from pydantic import BaseModel, Field

from ..jobs.kinds import REGISTRY, JobKind
from ..jobs.schedules import SCHEDULES, Schedule

_lock = threading.Lock()
_built: dict[str, tuple[Any, Any]] = {}  # purpose -> (the profile it was built for, what was built)


def once_per_profile(profile: Any, what: str, build: Callable[[], Any]) -> Any:
    """``build()`` once per purpose for the profile in use. The entry keeps the profile itself and is compared with
    ``is``, so a different profile object (another process setup, a test) builds anew and the old entry is dropped (an
    ``id`` could be reused by another object). Settings saved in the app do not need a rebuild: ``live_profile`` keeps
    the same object and its live parts follow the tables, and what is built here reads them on each call."""
    with _lock:
        entry = _built.get(what)
        if entry is None or entry[0] is not profile:
            entry = _built[what] = (profile, build())
        return entry[1]


# ------------------------------------------------------------------ gateway.check
def gateway_check_every(profile: Any) -> float:
    if profile.platform is None or profile.gateway.admin.kind == "none":
        return 0.0
    return float(profile.gateway.admin.check_seconds)


def gateway_check(profile: Any, logger: logging.Logger) -> dict[str, int]:
    from .gateway_agents import gateway_agents_from_profile

    gateway = once_per_profile(profile, "gateway", lambda: gateway_agents_from_profile(profile, logger))
    if not gateway.enabled:
        return {"agents": 0}
    r = gateway.check()
    return {"agents": r.agents, "added": r.added, "corrected": r.corrected, "removed": r.removed, "failed": r.failed}


# ------------------------------------------------------------------ usage.collect
def usage_collect_every(profile: Any) -> float:
    platform = profile.platform
    if platform is None or platform.usage_source != "kong_log":
        return 0.0
    return float(platform.usage_collect_seconds)


def usage_collect(profile: Any, logger: logging.Logger) -> Any:
    from .runtime import platform_names, warehouse_engine
    from .usage_source import usage_source_for

    def build():
        names = platform_names(profile)
        return usage_source_for(profile, names, logger), warehouse_engine(profile, names, logger)

    source, engine = once_per_profile(profile, "usage", build)
    return source.sync(engine)


GATEWAY_CHECK = SCHEDULES.register(
    Schedule("gateway.check", gateway_check_every, gateway_check, "AI gateway matches the Agent Registry (ADR-039)")
)
USAGE_COLLECT = SCHEDULES.register(
    Schedule("usage.collect", usage_collect_every, usage_collect, "Kong's call log into gateway_usage (B3)")
)


# ------------------------------------------------------------------ prompts.index_check
def prompt_index_every(profile: Any) -> float:
    config = getattr(profile, "prompt_index", None)
    if config is None or not config.enabled or profile.ops_store.kind == "none":
        return 0.0
    return max(float(config.check_seconds), 0.0)


def prompt_index_check(profile: Any, logger: logging.Logger) -> dict[str, Any]:
    """One round of the check: prompts (a few per round, oldest first), then experiments. Counts and results only."""
    from ..prompt_index.runtime import build_indexer

    indexer = once_per_profile(profile, "prompt_indexer", lambda: build_indexer(profile, logger))
    if indexer is None:
        return {"index": "off"}
    prompts, experiments = indexer.run()
    if "failed" in (prompts.result, experiments.result):  # a check that could not read MLflow or write the index
        from ..exceptions import LighthouseError

        raise LighthouseError(
            f"the prompt index check could not finish: prompts {prompts.result} ({prompts.error_type or 'ok'}), "
            f"experiments {experiments.result} ({experiments.error_type or 'ok'})"
        )
    return {
        "prompts": prompts.result,
        "prompts_read": prompts.read,
        "prompts_removed": prompts.removed,
        "prompts_due": prompts.due,
        "prompts_corrected": prompts.corrected,
        "experiments": experiments.result,
        "experiments_read": experiments.read,
    }


PROMPT_INDEX_CHECK = SCHEDULES.register(
    Schedule(
        "prompts.index_check",
        prompt_index_every,
        prompt_index_check,
        "Index of prompts and experiments equals MLflow (PF12, ADR-063)",
    )
)


# ------------------------------------------------------------------ jobs.clear_results
CLEAR_RESULTS_SECONDS = 3600.0


def clear_results_every(profile: Any) -> float:
    """Hourly where jobs are kept in the operational store; in memory they end with the process anyway."""
    return (
        CLEAR_RESULTS_SECONDS
        if getattr(profile, "ops_store", None) is not None and profile.ops_store.kind != "none"
        else 0.0
    )


def clear_results(profile: Any, logger: logging.Logger) -> dict[str, int]:
    """Drop results older than their kind's ``keep_result_days`` (Q6: an evaluation's traces after 30 days)."""
    from datetime import datetime, timedelta, timezone

    from ..jobs import build_job_service

    service = once_per_profile(profile, "job_service", lambda: build_job_service(profile, logger=logger))
    now = datetime.now(timezone.utc)
    return {
        kind.name: service.clear_results(kind.name, now - timedelta(days=kind.keep_result_days))
        for kind in REGISTRY.all()
        if kind.keep_result_days
    }


CLEAR_RESULTS = SCHEDULES.register(
    Schedule("jobs.clear_results", clear_results_every, clear_results, "Job results past their kind's keep_result_days")
)


# ------------------------------------------------------------------ job kinds
class NoInput(BaseModel):
    """A platform operation that takes no input: who asked and in which organization is on the job."""


class ReleaseEvidence(BaseModel):
    record: dict = Field(description="the approval record (approval.ApprovalRecord as a dict), already written")


# Said when the doctor cannot sign in to the workspace: the SDK's own text is never shown (it can hold a token).
DOCTOR_NO_SIGN_IN = (
    "The app could not sign in to the workspace to run the checks. "
    "Run `lighthouse platform doctor` from a terminal, or ask the administrator."
)


def run_doctor(ctx, _: NoInput) -> dict:
    """The read-only setup doctor as the account the app runs as (Q5: the Doctor page's run is this job). A doctor
    that cannot be built is a result that says why (as the page showed it before), not a failed job."""
    from datetime import datetime, timezone

    from ..exceptions import ConfigurationError
    from .doctor import wiring
    from .doctor.view import doctor_unavailable, doctor_view

    ctx.progress(0.1, "checking the workspace")
    try:
        runner = wiring.build_doctor_runner(ctx.profile, ctx.logger)
    except ConfigurationError as exc:  # our own message: names what is not configured
        return doctor_unavailable(str(exc))
    except Exception as exc:  # noqa: BLE001 - sign-in problems: the reason is generic, the type is logged
        ctx.logger.warning("doctor_unavailable", extra={"error_type": type(exc).__name__, "job_id": ctx.job.job_id})
        return doctor_unavailable(DOCTOR_NO_SIGN_IN)
    result = runner.run()
    config, _ = runner.load_config()
    if config is not None:  # PF7: where this app keeps conversations, from its own settings
        from .doctor.checks import app_checks

        for check in app_checks(ctx.profile):
            result.findings += runner.run_check(check, config, result.found)
    return doctor_view(
        result.findings, result.found, result.user, datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    )


def run_gateway_check(ctx, _: NoInput) -> dict:
    return gateway_check(ctx.profile, ctx.logger)


def run_prompt_index_check(ctx, _: NoInput) -> dict:
    return prompt_index_check(ctx.profile, ctx.logger)


def record_release(ctx, request: ReleaseEvidence) -> dict:
    """``approval.record_decision`` in the worker; the result names how each part was recorded (statuses only)."""
    from mlflow import MlflowClient

    from ..approval import ApprovalRecord, record_decision

    from ..jobs.errors import JobIncomplete

    record = ApprovalRecord(**request.record)
    run = MlflowClient().get_run(record.run_id)
    recording = record_decision(ctx.profile, ctx.logger, record, run)
    statuses = {name: (part or {}).get("status") for name, part in recording.items()}
    log = {
        "prompt_name": record.prompt_name,
        "prompt_version": record.prompt_version,
        "run_id": record.run_id,
        "job_id": ctx.job.job_id,
        "recording": statuses,
    }
    failed = sorted(name for name, status in statuses.items() if status == "failed")
    if failed:  # a part not written (the release_decision insert failed): the job must not show as succeeded
        ctx.logger.error("release_decision_recording_incomplete", extra={**log, "failed": failed})
        raise JobIncomplete(f"approval evidence not recorded: {', '.join(failed)}")
    ctx.logger.info("release_decision_recorded", extra=log)  # as the inline path logs it
    return statuses


DOCTOR = REGISTRY.register(
    JobKind(
        "platform.doctor",
        NoInput,
        label="Setup check",
        permission="doctor.run",
        result_permission="doctor.run",  # the findings and what the app runs as: not for every job.view.all
        handler=run_doctor,
        timeout_seconds=600,
        result_kind="small",
    )
)
GATEWAY_CHECK_JOB = REGISTRY.register(
    JobKind(
        "platform.gateway_check",
        NoInput,
        label="AI gateway check",
        permission="org.settings.manage",
        result_permission="org.settings.manage",
        handler=run_gateway_check,
        result_kind="small",
        timeout_seconds=300,
        concurrency_limit=1,
        dedupe=lambda _: "check",  # "Check now" twice while one waits or runs: the same check (Q6)
        dedupe_while_open=True,
        resource_type="gateway",
        resource_id=lambda _: "agents",  # the AI Gateway page reads its newest check (Q6)
    )
)
PROMPT_INDEX_CHECK_JOB = REGISTRY.register(
    JobKind(
        "prompts.index_check",
        NoInput,
        label="Prompt index check",
        permission="registry.view",  # for a person who asks by hand; the automatic check is a job of the system
        system=True,  # nobody's in Activity, no finish notice: opening a list must not start a job in someone's name
        result_permission="registry.view",
        handler=run_prompt_index_check,
        result_kind="small",
        timeout_seconds=600,
        concurrency_limit=1,
        dedupe=lambda _: "check",  # asked while one waits or runs: the same check
        dedupe_while_open=True,
        resource_type="prompt_index",
        resource_id=lambda _: "all",
    )
)
RELEASE_RECORD = REGISTRY.register(
    JobKind(
        "release.record",
        ReleaseEvidence,
        label="Approval evidence",
        permission="prompt.version.approve",
        handler=record_release,
        result_kind="small",
        dedupe=lambda r: str(r.record.get("record_id") or ""),  # one recording per approval, also when asked twice
        resource_type="prompt",
        resource_id=lambda r: str(r.record.get("prompt_name") or ""),
        timeout_seconds=900,  # trace search on Unity Catalog storage takes tens of seconds
        # The approval is written and was checked when it was made: the worker records its evidence as the system,
        # so a reviewer suspended or moved before the worker starts does not lose it (QD-5 exception, Q10 review).
        recheck=False,
        # A failure before anything is written (the MLflow run not found for a moment) is tried again;
        # record_decision itself never raises, so a retry never writes the evidence twice.
        retries=2,
    )
)


# ------------------------------------------------------------------ worker check (Q14)
PROBE_MAX_MS = 10_000


class ProbeInput(BaseModel):
    """How long the check waits, in milliseconds."""

    ms: int = Field(default=500, ge=0, le=PROBE_MAX_MS)


def run_probe(ctx, request: ProbeInput) -> dict[str, Any]:
    """Wait ``ms`` and say which worker did it: work of a known length, independent of any model or store, to measure
    the workers themselves (throughput, fairness, a lost worker; Q14 and the client benchmark PF9). Checks for a cancel
    and for its worker stopping while it waits, like any long job."""
    import os
    import socket
    import time

    from ..jobs.context import WorkerStopping

    end = time.monotonic() + request.ms / 1000
    while (left := end - time.monotonic()) > 0:
        time.sleep(min(0.05, left))
        ctx.raise_if_cancelled()
        if ctx.stopping:
            raise WorkerStopping(f"job {ctx.job.job_id} handed on: the worker is stopping")
    return {"waited_ms": request.ms, "worker": f"{socket.gethostname()}:{os.getpid()}"}


PROBE = REGISTRY.register(
    JobKind(
        "platform.probe",
        ProbeInput,
        label="Worker check",
        permission="doctor.run",
        result_permission="doctor.run",
        handler=run_probe,
        result_kind="small",
        timeout_seconds=60,
        # many at once from one person: the check measures the workers, not fair use (Q14's fairness compares people)
        per_person=100,
        per_org=200,
    )
)
