"""Use case studio (US7, ADR-030): scorer drafts a developer reviews; nothing is saved here.

    GET  /api/usecases/{name}/studio            the two starters, explained, and whether the studio can draft
    POST /api/usecases/{name}/studio/scorers    {request, kind, current?}: a draft from the developer's words

A draft is saved with POST /api/usecases/{name}/scorers (``ai_drafted``), then checked and approved by a
person like any scorer. When the model cannot write a valid one, the answer says so and offers the starter
(for a new scorer) or leaves the current scorer as it is.
"""
from __future__ import annotations

from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from ..access.model import DEFAULT_ORG_ID
from ..access.runtime import AccessRuntime
from ..agents.use_case_studio.scorer_drafter import CANNOT, DRAFT, KINDS
from ..agents.use_case_studio.starters import starter
from ..exceptions import StudioNotPublished
from ..scorer_format import parse
from .auth import _notice
from .errors import CATALOG
from .org_scope import locate


class DraftBody(BaseModel):
    request: str = Field(min_length=5, max_length=2000)
    kind: Literal["rubric", "judge", "either"] = "either"
    current: str = Field(default="", max_length=16_000)      # the scorer file to change


def install_studio(app: FastAPI, services, runtime: AccessRuntime) -> None:
    app.add_exception_handler(StudioNotPublished, lambda request, exc: _notice(exc, services.logger))

    def shape_of(use_case: str) -> dict:
        if services.scorer_review is None or services.eval_configs is None:
            raise HTTPException(404, "the studio needs a profile with platform tables")
        services.experiments.require_use_case(use_case)
        return next((s for s in services.use_case_shapes() if s["name"] == use_case), {})

    def starter_of(kind: str, shape: dict) -> dict:
        found = starter(kind, list(shape.get("output_fields") or []), shape.get("decision_field"))
        return {"kind": kind, "content": found.content, "explanation": found.explanation}

    @app.get("/api/usecases/{name}/studio")
    def studio(name: str):
        shape, notice, version = shape_of(name), None, None
        try:
            version = services.studio_prompt().label
        except StudioNotPublished as exc:
            notice = CATALOG.classify(exc).body()["detail"]
        return {"starters": [starter_of(kind, shape) for kind in KINDS], "can_draft": notice is None, "notice": notice,
                "prompt_version": version, "model": services.profile.default_app_model}

    @app.post("/api/usecases/{name}/studio/scorers")
    def draft(name: str, body: DraftBody, request: Request):
        if not body.request.strip():
            raise HTTPException(400, "say what the scorer should check")
        shape = shape_of(name)
        org_id = locate(runtime.store, "usecase", name)[0] if runtime.store is not None else DEFAULT_ORG_ID
        found = services.draft_scorer(name, org_id, body.request, body.kind, body.current)
        answer = {"status": found.status, "explanation": found.explanation, "errors": list(found.errors),
                  "attempts": found.attempts, "content": found.content, "name": None, "kind": None}
        if found.status == DRAFT:
            scorer = parse(found.content)
            return {**answer, "name": scorer.name, "kind": scorer.kind}
        if found.status == CANNOT or body.current.strip():
            return answer                                     # nothing to offer; a current scorer stays as it is
        fallback = starter_of(body.kind if body.kind in KINDS else "rubric", shape)
        return {**answer, "kind": fallback["kind"], "content": fallback["content"], "explanation": fallback["explanation"]}
