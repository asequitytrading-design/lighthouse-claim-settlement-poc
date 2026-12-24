"""Use case studio (US7, US8, ADR-030): drafts a developer reviews; nothing is saved here.

    GET  /api/usecases/{name}/studio                the two starters, explained, and whether the studio can draft
    POST /api/usecases/{name}/studio/scorers        {request, kind, current?}: starts a draft from the developer's words
    POST /api/usecases/{name}/studio/records        starts golden records for one scenario, from a sample
    GET  /api/usecases/{name}/studio/jobs/{job_id}  one of the person's own drafts: status and, once ended, the draft

The two drafts run as background jobs (Q8, ``lighthouse_poc.studio_jobs``): the route checks the request at once (the
studio prompt published, its agent not stopped, the sample free of identifiers) and answers ``202`` with the job.
A draft is saved with POST /api/usecases/{name}/scorers (``ai_drafted``), then checked and approved by a person like
any scorer. When the model cannot write a valid one, the answer says so and offers the starter (for a new scorer)
or leaves the current scorer as it is.

Drafted records come back like a reviewed upload: errors, warnings and whether they are picked. The picked
ones are saved with POST /api/datasets or /api/datasets/{name}/records. Records that fail the studio's checks
after its repairs are missing from the answer, and ``errors`` says why.
"""

from __future__ import annotations

from typing import Any, Callable, Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ..access.model import DEFAULT_ORG_ID
from ..access.runtime import AccessRuntime
from ..agents.use_case_studio.dataset_drafter import MAX_COUNT, SCENARIOS
from ..agents.use_case_studio.scorer_drafter import KINDS
from ..agents.use_case_studio.starters import starter
from ..exceptions import AgentStopped, StudioNotPublished
from ..studio_jobs import RECORDS_DRAFT, SCORER_DRAFT
from .auth import _notice
from .dataset_routes import MAX_TEXT, dataset_of, read_upload
from .errors import CATALOG
from .job_routes import job_started, requester_of
from .org_scope import dataset_owner, locate
from .studio_service import STUDIO_DATASET_PROMPT, STUDIO_SCORER_PROMPT


class DraftBody(BaseModel):
    request: str = Field(min_length=5, max_length=2000)
    kind: Literal["rubric", "judge", "either"] = "either"
    current: str = Field(default="", max_length=16_000)  # the scorer file to change


class RecordsBody(BaseModel):
    """``scenario`` names one of ``SCENARIOS``. The sample: ``text`` as uploaded (with the ``roles`` of a table),
    or ``records`` as edited in the review, and/or the saved ``dataset`` the records go into."""

    scenario: str = Field(max_length=40)
    count: int = Field(default=2, ge=1, le=MAX_COUNT)
    text: str | None = Field(default=None, max_length=MAX_TEXT)
    records: list[dict] | None = Field(default=None, max_length=500)
    roles: dict[str, str] | None = None
    dataset: str | None = Field(default=None, max_length=300)
    drafted: list[dict] = Field(default_factory=list, max_length=100)  # proposals not saved yet: no copies of them
    request: str = Field(default="", max_length=2000)  # what the records should be about


def install_studio(app: FastAPI, services, runtime: AccessRuntime, call: Callable[[Callable[[], Any]], Any]) -> None:
    for refused in (StudioNotPublished, AgentStopped):
        app.add_exception_handler(refused, lambda request, exc: _notice(exc, services.logger))

    def shape_of(use_case: str) -> dict:
        if services.scorer_review is None or services.eval_configs is None:
            raise HTTPException(404, "the studio needs a profile with platform tables")
        services.experiments.require_use_case(use_case)
        return next((s for s in services.catalog.use_case_shapes() if s["name"] == use_case), {})

    def starter_of(kind: str, shape: dict) -> dict:
        found = starter(kind, list(shape.get("output_fields") or []), shape.get("decision_field"))
        return {"kind": kind, "content": found.content, "explanation": found.explanation}

    def ready(prompt_name: str) -> dict:
        try:
            services.studio.refuse_stopped(prompt_name)
            return {
                "can_draft": True,
                "notice": None,
                "prompt_version": services.studio.studio_prompt(prompt_name).label,
            }
        except (StudioNotPublished, AgentStopped) as exc:
            return {"can_draft": False, "notice": CATALOG.classify(exc).body()["detail"], "prompt_version": None}

    @app.get("/api/usecases/{name}/studio")
    def studio(name: str, request: Request):
        shape = shape_of(name)
        return {
            "starters": [starter_of(kind, shape) for kind in KINDS],
            "suggestion": services.studio.scorer_suggestion(name, shape, owns=dataset_owner(request)),
            **ready(STUDIO_SCORER_PROMPT),
            "records": {
                **ready(STUDIO_DATASET_PROMPT),
                "max_count": MAX_COUNT,
                "scenarios": [
                    {"name": key, "label": label, "explanation": text} for key, (label, text) in SCENARIOS.items()
                ],
            },
            "model": services.profile.default_app_model,
        }

    @app.post("/api/usecases/{name}/studio/scorers")
    def draft(name: str, body: DraftBody, request: Request):
        """A ``studio.scorer_draft`` job (Q8): ``202`` with its ID; the draft is read with ``.../studio/jobs/{id}``."""
        if not body.request.strip():
            raise HTTPException(400, "say what the prompt scorer should check")
        shape_of(name)
        org_id = locate(runtime.store, "usecase", name)[0] if runtime.store is not None else DEFAULT_ORG_ID
        started = services.studio.start_scorer_draft(
            requester_of(request), name, org_id, body.request, body.kind, body.current, owns=dataset_owner(request)
        )
        return JSONResponse(job_started(services, started), status_code=202)

    @app.post("/api/usecases/{name}/studio/records")
    def draft_records(name: str, body: RecordsBody, request: Request):
        """A ``studio.records_draft`` job (Q8). The sample is read and checked here, so a wrong one is refused at once."""
        shape = shape_of(name)
        org_id = locate(runtime.store, "usecase", name)[0] if runtime.store is not None else DEFAULT_ORG_ID

        def build():
            if body.scenario not in SCENARIOS:
                raise ValueError(f"unknown scenario; choose one of {', '.join(SCENARIOS)}")
            if not shape.get("input_variables"):
                raise ValueError("the use case declares no inputs, so there is nothing to write records for")
            sample = []
            if body.records or (body.text or "").strip():
                sample = read_upload(body.text, body.records or None, body.roles, shape)[0]
            if body.dataset:
                sample = [*dataset_of(services, name, body.dataset, request), *sample]
            if not sample:
                raise ValueError("upload a sample or choose a golden dataset: the studio learns from its records")
            drafted = read_upload(None, body.drafted, None, shape)[0] if body.drafted else []
            started = services.studio.start_records_draft(
                requester_of(request), name, org_id, sample, drafted, body.scenario, body.count, body.request
            )
            return JSONResponse(job_started(services, started), status_code=202)

        return call(build)

    @app.get("/api/usecases/{name}/studio/jobs/{job_id}")
    def studio_job(name: str, job_id: str, request: Request):
        """One of the person's own drafts (Q8): status, progress and, once it ended, the draft. Kept KEEP_DAYS days."""
        return services.studio.studio_job(requester_of(request), (SCORER_DRAFT, RECORDS_DRAFT), job_id, name)
