"""Datasets and imports as background jobs (spec-async-jobs Q9).

- ``dataset.preview``: a large upload read and reviewed against the use case (nothing written);
- ``dataset.create`` and ``dataset.add``: a large upload saved as a new dataset or added to one;
- ``golden.adopt``: the use case's reviewed seed file becomes version 1 of its golden set;
- ``people.import``: a large people file applied to an organization (UM3);
- ``seed.import``: a seed pack written into this environment (``lighthouse platform seed import --background``).

The API decides at once what a request needs (the use case's shape, the records of the dataset they go into, the
seed file, the people rows, the experiment and organization) and puts it in the payload, which travels in the queue
entry only (ops_0001: the job table holds no payload). Small uploads and files stay inside the request
(``jobs.inline``). A job runs only where the worker reaches the same platform tables as the API
(``reaches_platform``); elsewhere the request is answered inside it as before.

No record text, prompt or person's e-mail is kept in the job store (ADR-052): a preview's reviewed records are kept one
day for the person who asked and lists show counts; dataset writes keep their summary (name, version, counts); a
people import keeps counts, and each row's outcome goes to the access audit under the job's ID. Writes are never
retried (a retry could write twice); the same upload clicked twice returns the open job (QD-4, per person).
"""

from __future__ import annotations

import hashlib
import json
import logging
from typing import Any, Literal

from pydantic import BaseModel, Field

from .jobs.context import JobContext, WorkerStopping
from .jobs.kinds import REGISTRY, JobKind
from .prompt_index.changes import changing_experiment
from .logging_config import get_logger

DATASET_PREVIEW = "dataset.preview"
DATASET_CREATE = "dataset.create"
DATASET_ADD = "dataset.add"
GOLDEN_ADOPT = "golden.adopt"
PEOPLE_IMPORT = "people.import"
SEED_IMPORT = "seed.import"
DATASET_KINDS = (DATASET_PREVIEW, DATASET_CREATE, DATASET_ADD, GOLDEN_ADOPT)
PREVIEW_KEEP_DAYS = 1  # a preview holds record text: kept only until the person has looked at it
KEEP_DAYS = 30  # summaries without text

LOG = get_logger("lighthouse_poc.dataset_jobs")


def reaches_platform(profile: Any) -> bool:
    """Whether a worker reaches the platform tables the API writes (a profile with a ``platform`` section). Without
    them (the plain local profile keeps access and datasets in this process's memory) everything stays inline."""
    return getattr(profile, "platform", None) is not None


def digest(value: Any) -> str:
    """A short fingerprint of an upload: the same upload clicked twice is one job (QD-4)."""
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()[:16]


# ------------------------------------------------------------------ payloads
class PreviewJob(BaseModel):
    use_case: str
    shape: dict[str, Any]  # input_variables, output_fields, decision_field
    text: str | None = None
    records: list[dict[str, Any]] | None = None
    roles: dict[str, str] | None = None
    existing: list[dict[str, Any]] = Field(default_factory=list)  # the records of the dataset they go into


class SaveJob(BaseModel):
    mode: Literal["create", "add"]
    use_case: str
    name: str  # create: the suffix; add: the dataset's name
    records: list[dict[str, Any]]
    variables: list[str]
    user: str | None = None
    note: str | None = None
    base_version: str | None = None
    experiment_id: str | None = None
    org_id: str


class AdoptJob(BaseModel):
    use_case: str
    records: list[dict[str, Any]]
    source: str
    variables: list[str]
    user: str | None = None
    experiment_id: str | None = None
    org_id: str


class PeopleJob(BaseModel):
    org_id: str
    rows: list[dict[str, Any]]  # FileRow fields: number, email, display_name, roles


class SeedJob(BaseModel):
    directory: str
    app_name: str
    prompt_schema: str | None = None
    experiment: str | None = None
    include_usage: bool = False


# ------------------------------------------------------------------ what the worker builds (test seams)
def platform_sql(profile: Any, logger: logging.Logger):
    """(query, execute) on the platform tables, one engine per profile (as the platform operations', Q10)."""
    from .platform.ops_jobs import once_per_profile

    def build():
        from sqlalchemy import text

        from .platform.runtime import platform_names, warehouse_engine

        engine = warehouse_engine(profile, platform_names(profile), logger)

        def query(sql: str) -> list[dict]:
            with engine.connect() as connection:
                return [dict(r._mapping) for r in connection.execute(text(sql))]

        def execute(sql: str) -> None:
            with engine.begin() as connection:
                connection.execute(text(sql.replace(":", "\\:")))

        return query, execute

    return once_per_profile(profile, "platform_sql", build)


def dataset_store(profile: Any, logger: logging.Logger, experiment_id: str | None, org_id: str):
    """The profile's dataset store for one job: the use case's experiment and organization were read by the API."""
    from .dataset_service import build_dataset_store

    query, execute = platform_sql(profile, logger)

    def default_experiment() -> str:
        import mlflow

        found = mlflow.get_experiment_by_name(profile.experiment)
        if found:
            return found.experiment_id
        with changing_experiment():
            return mlflow.create_experiment(profile.experiment)

    return build_dataset_store(
        profile, logger, query, execute, lambda _: experiment_id, lambda _: org_id, default_experiment
    )


def access_admin(profile: Any, logger: logging.Logger):
    """The access runtime on the platform tables, for people imports (its checks are the API's)."""
    from .access.runtime import AccessRuntime
    from .platform.ops_jobs import once_per_profile

    sql = platform_sql(
        profile, logger
    )  # built first: ``once_per_profile`` holds one lock, so it is never called inside a build
    return once_per_profile(profile, "access_runtime", lambda: AccessRuntime.build(profile, lambda: sql, logger))


def _go(ctx: JobContext) -> None:
    ctx.raise_if_cancelled()
    if ctx.stopping:  # nothing written yet: the next worker starts it again
        raise WorkerStopping(f"job {ctx.job.job_id} handed on: the worker is stopping")


# ------------------------------------------------------------------ handlers
def preview(ctx: JobContext, request: PreviewJob) -> dict[str, Any]:
    from .dataset_import import build_records, parse_records, read_sample, review, suggest_roles
    from .guidance import sample_advice

    _go(ctx)
    shape = request.shape
    ctx.progress(0.2, "reading the upload")
    if request.records is not None:
        found, columns, roles = parse_records(json.dumps(request.records)), (), None
    else:
        sample = read_sample(request.text or "")
        if sample.records is not None:
            found, columns, roles = sample.records, sample.columns, None
        else:
            roles = (
                suggest_roles(sample.columns, shape["input_variables"], shape["output_fields"])
                if request.roles is None
                else {c: request.roles.get(c, "ignore") for c in sample.columns}
            )
            found, columns = build_records(sample, roles), sample.columns
    _go(ctx)
    ctx.progress(0.6, f"checking {len(found)} records")
    decision = shape.get("decision_field")
    return {
        "columns": list(columns),
        "roles": roles,
        "advice": sample_advice(found, shape["output_fields"], decision),
        "records": review(found, shape["input_variables"], shape["output_fields"], request.existing, decision),
    }


def save(ctx: JobContext, request: SaveJob) -> dict[str, Any]:
    _go(ctx)
    ctx.progress(0.1, f"saving {len(request.records)} records")
    store = dataset_store(ctx.profile, ctx.logger, request.experiment_id, request.org_id)
    if request.mode == "create":
        saved = store.create(
            request.use_case, request.name, request.records, request.variables, request.user, note=request.note
        )
    else:
        saved = store.add(
            request.name, request.records, request.variables, request.user, request.note, request.base_version
        )
    return _plain(saved)


def adopt(ctx: JobContext, request: AdoptJob) -> dict[str, Any]:
    _go(ctx)
    ctx.progress(0.1, f"adopting {len(request.records)} records as the golden set")
    store = dataset_store(ctx.profile, ctx.logger, request.experiment_id, request.org_id)
    return _plain(
        store.adopt_golden(request.use_case, request.records, request.source, request.variables, request.user)
    )


def import_people(ctx: JobContext, request: PeopleJob) -> dict[str, Any]:
    from .access.onboarding import FileRow, OnboardingPlan, summarize

    _go(ctx)
    runtime = access_admin(ctx.profile, ctx.logger)
    actor = runtime.store.get_principal(ctx.job.principal_id) if ctx.job.principal_id else None
    org = runtime.admin.visible_org(actor, request.org_id)  # refused as in the request if access changed since
    rows = [FileRow(**{**r, "roles": tuple(r.get("roles") or ())}) for r in request.rows]
    ctx.progress(0.1, f"adding {len(rows)} people")
    results = OnboardingPlan(runtime.admin).apply(actor, org, rows, request_id=ctx.job.job_id)
    return {"summary": summarize(results).as_dict()}  # counts only; each row's outcome is in the audit (ADR-052)


def import_seed(ctx: JobContext, request: SeedJob) -> dict[str, Any]:
    from pathlib import Path

    from .platform.dialect import dialect_for
    from .platform.runtime import platform_names
    from .platform.seed_pack import MlflowWorkspace, SeedImporter, SeedPack, access_home

    _go(ctx)
    names = platform_names(ctx.profile)
    query, execute = platform_sql(ctx.profile, ctx.logger)
    pack = SeedPack.read(Path(request.directory))
    report = SeedImporter(
        names,
        request.prompt_schema or f"{names.prefix}lighthouse",
        query,
        execute,
        MlflowWorkspace(ctx.logger),
        ctx.logger,
        experiment=request.experiment or ctx.profile.experiment,
        app_name=request.app_name,
        dialect=dialect_for(ctx.profile),
        access_home=access_home(ctx.profile, ctx.logger),
    ).run(pack, include_usage=request.include_usage)
    return {
        "passed": report.passed,
        "steps": [{"step": step, "status": status, "detail": detail} for step, status, detail in report.rows],
    }


def _plain(value: Any) -> Any:
    return json.loads(json.dumps(value, default=str))  # a job's result is JSON (times and digests as text)


# ------------------------------------------------------------------ what lists show
def preview_view(result: dict) -> dict:
    """A preview in lists and the feed: how many records and how many need a look, never their text."""
    records = result.get("records") or []
    return {
        "records": len(records),
        "with_errors": sum(bool(r.get("errors")) for r in records if isinstance(r, dict)),
        "columns": len(result.get("columns") or []),
    }


def _kind(name, payload, label, permission, handler, **extra) -> JobKind:
    return REGISTRY.register(
        JobKind(name, payload, label=label, permission=permission, handler=handler, result_kind="small", **extra)
    )


PREVIEW_KIND = _kind(
    DATASET_PREVIEW,
    PreviewJob,
    "Upload check",
    "dataset.create",
    preview,
    result_permission="dataset.create",
    result_view=preview_view,
    keep_result_days=PREVIEW_KEEP_DAYS,
    resource_type="usecase",
    resource_id=lambda r: r.use_case,
    retries=1,  # reads only
    dedupe=lambda r: digest([r.use_case, r.text, r.records, r.roles, len(r.existing)]),
    dedupe_while_open=True,
    dedupe_per_person=True,
)
_SAVE = dict(
    keep_result_days=KEEP_DAYS,
    resource_type="dataset",
    retries=0,
    dedupe=lambda r: digest([r.mode, r.use_case, r.name, r.records, r.base_version]),
    dedupe_while_open=True,
    dedupe_per_person=True,
)
CREATE_KIND = _kind(
    DATASET_CREATE,
    SaveJob,
    "Dataset upload",
    "dataset.create",
    save,
    resource_id=lambda r: f"{r.use_case}_{r.name}",
    **_SAVE,
)
ADD_KIND = _kind(
    DATASET_ADD, SaveJob, "Records upload", "dataset.record.edit", save, resource_id=lambda r: r.name, **_SAVE
)
ADOPT_KIND = _kind(
    GOLDEN_ADOPT,
    AdoptJob,
    "Golden set adoption",
    "usecase.edit",
    adopt,
    keep_result_days=KEEP_DAYS,
    resource_type="usecase",
    resource_id=lambda r: r.use_case,
    retries=0,
    dedupe=lambda r: r.use_case,
    dedupe_while_open=True,
    dedupe_per_person=True,
)
PEOPLE_KIND = _kind(
    PEOPLE_IMPORT,
    PeopleJob,
    "People file import",
    "org.member.manage",
    import_people,
    keep_result_days=KEEP_DAYS,
    resource_type="org",
    resource_id=lambda r: r.org_id,
    retries=0,
    dedupe=lambda r: digest([r.org_id, r.rows]),
    dedupe_while_open=True,
    dedupe_per_person=True,
)
SEED_KIND = _kind(
    SEED_IMPORT,
    SeedJob,
    "Seed pack import",
    "org.settings.manage",
    import_seed,
    keep_result_days=KEEP_DAYS,
    retries=0,
    timeout_seconds=3600,
    dedupe=lambda r: r.directory,
    dedupe_while_open=True,
)
