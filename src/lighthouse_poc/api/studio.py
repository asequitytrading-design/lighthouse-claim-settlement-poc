"""Use case studio (US7, US8, ADR-030): drafts a developer reviews; nothing is saved here.

    GET  /api/usecases/{name}/studio            the two starters, explained, and whether the studio can draft
    POST /api/usecases/{name}/studio/scorers    {request, kind, current?}: a draft from the developer's words
    POST /api/usecases/{name}/studio/records    golden records for one scenario, from a sample

A draft is saved with POST /api/usecases/{name}/scorers (``ai_drafted``), then checked and approved by a
person like any scorer. When the model cannot write a valid one, the answer says so and offers the starter
(for a new scorer) or leaves the current scorer as it is.

Drafted records come back like a reviewed upload: errors, warnings and whether they are picked. The picked
ones are saved with POST /api/datasets or /api/datasets/{name}/records. Records that fail the studio's checks
after its repairs are missing from the answer, and ``errors`` says why.
"""

from __future__ import annotations

from typing import Any, Callable, Literal

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from ..access.model import DEFAULT_ORG_ID
from ..access.runtime import AccessRuntime
from ..agents.use_case_studio.dataset_drafter import MAX_COUNT, SCENARIOS
from ..agents.use_case_studio.scorer_drafter import CANNOT, DRAFT, KINDS
from ..agents.use_case_studio.starters import starter
from ..exceptions import AgentStopped, StudioNotPublished
from ..scorer_format import parse
from .auth import _notice
from .dataset_routes import MAX_TEXT, dataset_of, read_upload
from .errors import CATALOG
from .org_scope import locate
from .services import STUDIO_DATASET_PROMPT, STUDIO_SCORER_PROMPT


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
        return next((s for s in services.use_case_shapes() if s["name"] == use_case), {})

    def starter_of(kind: str, shape: dict) -> dict:
        found = starter(kind, list(shape.get("output_fields") or []), shape.get("decision_field"))
        return {"kind": kind, "content": found.content, "explanation": found.explanation}

    def ready(prompt_name: str) -> dict:
        try:
            services.refuse_stopped(prompt_name)
            return {"can_draft": True, "notice": None, "prompt_version": services.studio_prompt(prompt_name).label}
        except (StudioNotPublished, AgentStopped) as exc:
            return {"can_draft": False, "notice": CATALOG.classify(exc).body()["detail"], "prompt_version": None}

    @app.get("/api/usecases/{name}/studio")
    def studio(name: str):
        shape = shape_of(name)
        return {
            "starters": [starter_of(kind, shape) for kind in KINDS],
            "suggestion": services.scorer_suggestion(name, shape),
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
        if not body.request.strip():
            raise HTTPException(400, "say what the prompt scorer should check")
        shape = shape_of(name)
        org_id = locate(runtime.store, "usecase", name)[0] if runtime.store is not None else DEFAULT_ORG_ID
        found = services.draft_scorer(name, org_id, body.request, body.kind, body.current)
        answer = {
            "status": found.status,
            "explanation": found.explanation,
            "errors": list(found.errors),
            "attempts": found.attempts,
            "content": found.content,
            "name": None,
            "kind": None,
        }
        if found.status == DRAFT:
            scorer = parse(found.content)
            return {**answer, "name": scorer.name, "kind": scorer.kind}
        if found.status == CANNOT or body.current.strip():
            return answer  # nothing to offer; a current scorer stays as it is
        fallback = starter_of(body.kind if body.kind in KINDS else "rubric", shape)
        return {
            **answer,
            "kind": fallback["kind"],
            "content": fallback["content"],
            "explanation": fallback["explanation"],
        }

    @app.post("/api/usecases/{name}/studio/records")
    def draft_records(name: str, body: RecordsBody, request: Request):
        shape = shape_of(name)

        def build() -> dict:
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
            return services.draft_records(name, sample, drafted, body.scenario, body.count, body.request)

        return call(build)
