"""Evaluation datasets: upload a sample, review and pick, save versions (US6, ADR-030).

    GET  /api/datasets                       seed files and saved datasets, with the use cases they can be made for
    GET  /api/datasets/{name}                records of the current version
    GET  /api/usecases/{name}/dataset-template   a file with example records in the format the upload reads (?format=)
    POST /api/datasets/preview               a sample as records with what is wrong or worth a look; stores nothing
    POST /api/datasets                       the picked records become version 1
    POST /api/datasets/{name}/records        more records -> the next version
    POST /api/datasets/{name}/changes        add, update and delete records with a note -> the next version
    GET  /api/datasets/{name}/versions       and /diff?from=&to=
    POST /api/usecases/{name}/golden/adopt   the reviewed seed file becomes version 1 of the golden set

``api/permissions.py`` checks the dataset named in the path. A use case or dataset named in the body is
checked here; one of another organization does not exist.
"""

from __future__ import annotations

import json
from typing import Any, Callable, Literal

from fastapi import FastAPI, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ..dataset_import import build_records, check_unique, parse_records, read_sample, review, suggest_roles
from ..dataset_template import template_file
from ..guidance import sample_advice
from .. import dataset_jobs
from ..platform.saved_datasets import DatasetChanged
from .auth import _notice
from .job_routes import job_started, requester_of
from .org_scope import claim, dataset_owner, scope_of

MAX_TEXT = 2_000_000
VERSION = r"^(v\d+|unversioned)$"


class PreviewRequest(BaseModel):
    """``text`` as uploaded or pasted, or ``records`` that were edited in the review."""

    use_case: str = Field(min_length=1, max_length=100)
    text: str | None = Field(default=None, max_length=MAX_TEXT)
    records: list[dict] | None = Field(default=None, max_length=500)
    roles: dict[str, str] | None = None  # column -> use; None: suggested from the names
    dataset: str | None = Field(default=None, max_length=300)  # the dataset the records go into


class DatasetRequest(BaseModel):
    use_case: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=41)  # suffix: <use_case>_<name>
    records: str | list[dict] = Field(min_length=1, max_length=MAX_TEXT)
    note: str | None = Field(default=None, max_length=1000)


class RecordsRequest(BaseModel):
    records: str | list[dict] = Field(min_length=1, max_length=MAX_TEXT)
    note: str | None = Field(default=None, max_length=1000)
    base_version: str | None = Field(default=None, pattern=VERSION)


class DatasetChangeRequest(BaseModel):
    note: str = Field(min_length=1, max_length=1000)
    add: list[dict] = Field(default_factory=list, max_length=500)
    update: list[dict] = Field(default_factory=list, max_length=500)
    delete: list[str] = Field(default_factory=list, max_length=500)
    base_version: str | None = Field(default=None, pattern=VERSION)


def read_upload(
    text: str | None, records: list[dict] | None, roles: dict[str, str] | None, shape: dict
) -> tuple[list[dict], tuple[str, ...], dict[str, str] | None]:
    """(records, columns, roles) of a file, or of records that were edited in the review."""
    if records is not None:
        return _parsed(records), (), None
    sample = read_sample(text or "")
    if sample.records is not None:
        return sample.records, sample.columns, None
    roles = (
        suggest_roles(sample.columns, shape["input_variables"], shape["output_fields"])
        if roles is None
        else {c: roles.get(c, "ignore") for c in sample.columns}
    )
    return build_records(sample, roles), sample.columns, roles


def is_dataset_of(services, use_case: str, dataset: str, request: Request) -> bool:
    """A saved dataset of this use case that belongs to the active organization (unassigned: Platform Team's)."""
    if (services.catalog.dataset_use_case(dataset) or {}).get("name") != use_case:
        return False
    scope = scope_of(request)
    return scope is None or scope.owns("dataset", dataset)


def dataset_of(services, use_case: str, dataset: str, request: Request) -> list[dict]:
    """Records of a saved dataset of this use case and organization; any other does not exist."""
    if not is_dataset_of(services, use_case, dataset, request):
        raise ValueError("unknown golden dataset")
    return services.catalog.datasets_service.records(dataset)


def _parsed(records: str | list[dict]) -> list[dict]:
    return parse_records(records if isinstance(records, str) else json.dumps(records))


def dataset_name(store, use_case: str, suffix: str) -> str:
    """The name a new dataset will have in this store (both stores name it after its use case)."""
    full = getattr(store, "full_name", None)
    return full(use_case, suffix) if full else f"{use_case}_{suffix}"


def _base(version: str | None) -> str | None:
    return None if version == "unversioned" else version


def install_datasets(app: FastAPI, services, call: Callable[[Callable[[], Any]], Any], user) -> None:
    app.add_exception_handler(DatasetChanged, lambda request, exc: _notice(exc, services.logger))

    def who(request: Request) -> str | None:
        name = user(request)
        return name() if name else None

    def use_case(name: str, request: Request) -> dict:
        scope = scope_of(request)
        found = next((s for s in services.catalog.use_case_shapes() if s["name"] == name), None)
        if found is None or (scope and not scope.owns("usecase", name)):
            raise ValueError(f"unknown use case {name}")
        return found

    def use_case_of(dataset: str) -> dict:
        found = services.catalog.dataset_use_case(dataset)
        if found is None:
            raise ValueError("only a use case's saved golden datasets can be edited")
        golden = dataset == services.catalog.datasets_service.golden_name(found["name"])
        if golden and not services.catalog.datasets_service.golden_status(found["name"])["adopted"]:
            raise ValueError("adopt the golden set first (it becomes v1 and owned in the app), then edit it")
        return found

    @app.get("/api/datasets")
    def listed(request: Request):
        listing = call(services.catalog.datasets_listing)
        scope = scope_of(request)
        if scope is None:
            return listing
        return {
            **listing,
            "use_cases": scope.keep("usecase", listing["use_cases"]),
            "datasets": [
                d
                for d in listing["datasets"]
                if (
                    scope.owns("usecase", d.get("use_case"))
                    if d.get("source") == "golden_set"
                    else scope.owns("dataset", d.get("name"))
                )
            ],
        }

    @app.get("/api/datasets/{name}")
    def records(name: str):
        return call(lambda: services.catalog.dataset_records(name))

    @app.get("/api/usecases/{name}/dataset-template")
    def template(
        name: str, request: Request, kind: Literal["csv", "json", "jsonl"] = Query(default="csv", alias="format")
    ):
        def build() -> dict:
            shape = use_case(name, request)
            return {
                "filename": f"{name}_template.{kind}",
                "content": template_file(
                    shape, kind, services.studio.example_records(name, owns=dataset_owner(request))
                ),
            }

        made = call(build)
        services.logger.info(
            "dataset_template_downloaded",
            extra={"kpi_name": "dataset_templates_downloaded", "use_case": name, "format": kind},
        )
        return made

    def as_job(records: int, size: int = 0) -> bool:
        """Q9: above ``jobs.inline`` a request becomes a job, where the worker reaches the same tables."""
        return dataset_jobs.reaches_platform(services.profile) and not services.profile.jobs.inline(records, size)

    def queued(kind: str, payload, request: Request) -> JSONResponse:
        started = services.job_service.enqueue(requester_of(request), kind, payload)
        return JSONResponse(job_started(services, started), status_code=202)

    def experiment_of(use_case_name: str) -> str | None:
        """The use case's MLflow experiment, read here so the worker writes the copy where the app would."""
        experiments = services.experiments
        return experiments.experiment_id_of(use_case_name) if experiments is not None else None

    def size_of(records: str | list[dict]) -> int:
        return len(records.encode() if isinstance(records, str) else json.dumps(records).encode())

    @app.post("/api/datasets/preview")
    def preview(body: PreviewRequest, request: Request):
        """A large upload (``jobs.inline``) is checked in a ``dataset.preview`` job (Q9): ``202``."""

        def build():
            shape = use_case(body.use_case, request)
            existing = []
            if body.dataset:
                use_case_of(body.dataset)  # a golden set that is not adopted cannot be added to
                existing = dataset_of(services, shape["name"], body.dataset, request)
            if as_job(len(body.records or []), len((body.text or "").encode())):
                wanted = dataset_jobs.PreviewJob(
                    use_case=shape["name"],
                    shape={k: shape.get(k) for k in ("input_variables", "output_fields", "decision_field")},
                    text=body.text,
                    records=body.records,
                    roles=body.roles,
                    existing=existing,
                )
                return queued(dataset_jobs.DATASET_PREVIEW, wanted, request)
            found, columns, roles = read_upload(body.text, body.records, body.roles, shape)
            decision = shape.get("decision_field")
            return {
                "columns": list(columns),
                "roles": roles,
                "advice": sample_advice(found, shape["output_fields"], decision),
                "records": review(found, shape["input_variables"], shape["output_fields"], existing, decision),
            }

        return call(build)

    @app.post("/api/datasets")
    def create(body: DatasetRequest, request: Request):
        def save():
            shape = use_case(body.use_case, request)
            if body.name == "golden" and shape["seed"]:
                raise ValueError(
                    f"{body.use_case} has a reviewed seed file: adopt it as the golden set, then add to it"
                )
            others = [
                s["name"] for s in services.catalog.use_case_shapes() if s["name"].startswith(f"{body.use_case}_")
            ]
            if any(f"{body.use_case}_{body.name}".startswith(f"{o}_") for o in others):
                raise ValueError("this name would read as a golden dataset of another use case; choose another one")
            picked = _parsed(body.records)
            check_unique(picked)
            if as_job(len(picked), size_of(body.records)):  # Q9: saved by a ``dataset.create`` job
                store = services.catalog.datasets_service
                if store.exists(dataset_name(store, body.use_case, body.name), body.use_case):  # refused at once
                    raise ValueError(
                        f"A golden dataset named {body.name!r} already exists for {body.use_case}; choose another name "
                        "or add records to the existing one"
                    )
                wanted = dataset_jobs.SaveJob(
                    mode="create",
                    use_case=body.use_case,
                    name=body.name,
                    records=picked,
                    variables=shape["input_variables"],
                    user=who(request),
                    note=body.note,
                    experiment_id=experiment_of(body.use_case),
                    org_id=services.catalog._org_of_use_case(body.use_case),
                )
                return queued(dataset_jobs.DATASET_CREATE, wanted, request)
            return services.catalog.datasets_service.create(
                body.use_case, body.name, picked, shape["input_variables"], who(request), note=body.note
            )

        created = call(save)
        if isinstance(created, JSONResponse):  # the name is the person's from the moment they asked (Q9)
            claim(request, "dataset", dataset_name(services.catalog.datasets_service, body.use_case, body.name))
            return created
        claim(request, "dataset", created["name"])
        return created

    @app.post("/api/datasets/{name}/records")
    def add(name: str, body: RecordsRequest, request: Request):
        """A large upload (``jobs.inline``) is added by a ``dataset.add`` job (Q9): ``202``."""

        def save():
            found = use_case_of(name)
            picked = _parsed(body.records)
            if as_job(len(picked), size_of(body.records)):
                wanted = dataset_jobs.SaveJob(
                    mode="add",
                    use_case=found["name"],
                    name=name,
                    records=picked,
                    variables=found["input_variables"],
                    user=who(request),
                    note=body.note,
                    base_version=_base(body.base_version),
                    experiment_id=experiment_of(found["name"]),
                    org_id=services.catalog._org_of_use_case(found["name"]),
                )
                return queued(dataset_jobs.DATASET_ADD, wanted, request)
            return services.catalog.datasets_service.add(
                name, picked, found["input_variables"], who(request), body.note, _base(body.base_version)
            )

        return call(save)

    @app.post("/api/datasets/{name}/changes")
    def change(name: str, body: DatasetChangeRequest, request: Request):
        def save():
            variables = use_case_of(name)["input_variables"]
            added = _parsed(body.add) if body.add else []
            updated = [
                {**_parsed([item])[0], "dataset_record_id": item.get("dataset_record_id")} for item in body.update
            ]
            return services.catalog.datasets_service.edit(
                name, added, updated, body.delete, body.note, variables, who(request), _base(body.base_version)
            )

        return call(save)

    @app.get("/api/datasets/{name}/versions")
    def versions(name: str):
        return {"versions": call(lambda: services.catalog.datasets_service.versions(name))}

    @app.get("/api/datasets/{name}/diff")
    def diff(name: str, from_version: str = Query(alias="from"), to_version: str = Query(alias="to")):
        """from/to: version refs from /versions (v<n> own snapshot, d<n> or a bare integer = Delta version)."""
        return call(lambda: services.catalog.datasets_service.diff(name, from_version, to_version))

    @app.post("/api/usecases/{name}/golden/adopt")
    def adopt(name: str, request: Request):
        """Q9: a ``golden.adopt`` job (``202``) where the worker reaches the platform tables; else as before."""
        if not dataset_jobs.reaches_platform(services.profile):
            adopted = call(lambda: services.catalog.adopt_golden(name, who(request)))
            claim(request, "dataset", adopted["name"])
            return adopted

        def start():
            if services.catalog.datasets_service.golden_status(name)[
                "adopted"
            ]:  # refused at once, as before (once only)
                raise ValueError(f"the golden set of {name} is already adopted; add records to it instead")
            found = services.catalog.golden_source(name)
            wanted = dataset_jobs.AdoptJob(
                use_case=name,
                records=found["records"],
                source=found["source"],
                variables=found["input_variables"],
                user=who(request),
                experiment_id=experiment_of(name),
                org_id=services.catalog._org_of_use_case(name),
            )
            return queued(dataset_jobs.GOLDEN_ADOPT, wanted, request)

        started = call(start)
        claim(request, "dataset", services.catalog.datasets_service.golden_name(name))
        return started

    @app.get("/api/datasets/jobs/{job_id}")
    def dataset_job(job_id: str, request: Request):
        """One of the person's own dataset jobs (Q9): status and, once ended, the preview or the saved summary."""
        found = services.own_job(requester_of(request), dataset_jobs.DATASET_KINDS, job_id)
        if found["status"] == "succeeded" and found["kind"] != dataset_jobs.DATASET_PREVIEW:
            services.dataset_job_done(found.get("result"))  # written by a worker, maybe in another process
        return found
