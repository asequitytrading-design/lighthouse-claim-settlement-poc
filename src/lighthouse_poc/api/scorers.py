"""Scorers of a use case, and use cases made in the app (US4, ADR-030).

    GET  /api/scorers/format                                        starters, JSON Schema, built-in rules
    POST /api/scorers/validate                                      {content} -> what is wrong with it
    GET  /api/usecases/{name}/scorers                               built-in gates and custom scorers
    POST /api/usecases/{name}/scorers                               {content, change_note}: next draft version
    GET  /api/usecases/{name}/scorers/{scorer}                      its versions
    GET  /api/usecases/{name}/scorers/{scorer}/versions/{version}   the file
    POST /api/usecases/{name}/scorers/trial                         {content}: run it on the correct answers of the dataset
    POST .../versions/{version}/check                               run it on its own examples
    POST .../versions/{version}/decision                            {decision, note}: approved | rejected | retired
    POST /api/usecases                                              a new use case (and its MLflow experiment)
    POST /api/usecases/{name}/settings                              output fields and decision field (gate settings)

The organization is the use case's (the route guard checked the permission there). A new version of an
existing scorer also needs ``scorer.edit`` on that scorer; approving applies separation of duties.
"""

from __future__ import annotations

from typing import Annotated, Literal

import yaml
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ..access.model import DEFAULT_ORG_ID, Resource
from ..access.runtime import AccessRuntime
from ..access.sod import org_policy
from ..builtin_gates import BUILTIN_JUDGES, DECISION_FIELD, DESCRIPTIONS, GateSettings, builtin_gates
from ..impact import Impact, named
from ..lifecycle import load_lifecycle
from .. import studio_jobs
from ..platform.scorer_repository import DRAFT, ScorerNotFound, version_dict
from ..platform.scorer_review import APPROVED, REJECTED, RETIRED, ScorerAlreadyDecided, ScorerCheckNeeded
from ..platform.use_cases import UseCaseNameTaken, UseCaseNotFound
from ..scorer_format import STARTERS, ScorerFormatError, json_schema
from .auth import _notice
from .errors import CATALOG
from .job_routes import job_started, requester_of
from .org_scope import dataset_owner, locate

_FIELDS = Field(default_factory=list, max_length=50)


class ContentRequest(BaseModel):
    content: str = Field(max_length=64 * 1024)


class SaveRequest(ContentRequest):
    change_note: str = Field(default="", max_length=500)
    ai_drafted: bool = False  # the studio wrote it and nobody changed it


class ScorerDecision(BaseModel):
    decision: Literal["approved", "rejected", "retired"]
    note: str = Field(min_length=5, max_length=1000)


class SettingsRequest(BaseModel):
    variables: list[str] = _FIELDS
    output_fields: list[str] = _FIELDS
    decision_field: str | None = Field(default=None, max_length=100)
    field_meanings: dict[str, Annotated[str, Field(max_length=300)]] = Field(
        default_factory=dict, max_length=50
    )  # output field -> what belongs in it


class UseCaseRequest(SettingsRequest):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{2,59}$")
    label: str = Field(default="", max_length=100)


_version = version_dict  # moved to core for the scorer.check job (Q8)


def as_parts(content: str) -> dict:
    """A valid file as fields the studio page edits one by one, and written out again (it sends them as JSON)."""
    fields = yaml.safe_load(content)
    written = (
        content
        if not content.lstrip().startswith("{")
        else yaml.safe_dump(fields, sort_keys=False, allow_unicode=True, width=100)
    )
    return {"fields": fields, "content": written}


def install_scorers(app: FastAPI, services, runtime: AccessRuntime) -> None:
    # expected answers; a storage or model failure goes to the general handler (details for administrators)
    for expected in (ScorerNotFound, ScorerCheckNeeded, ScorerAlreadyDecided, UseCaseNotFound, UseCaseNameTaken):
        app.add_exception_handler(expected, lambda request, exc: _notice(exc, services.logger))

    @app.exception_handler(ScorerFormatError)
    def format_error(request: Request, exc: ScorerFormatError):
        body = CATALOG.classify(exc).body()
        body["detail"]["errors"] = exc.errors
        return JSONResponse(body, status_code=422)

    def principal(request: Request):
        ctx = getattr(request.state, "access", None)
        return ctx.principal if ctx is not None else None

    def review():
        if services.scorer_review is None or services.experiments is None:
            raise HTTPException(404, "scorers need a profile with platform tables")
        return services.scorer_review

    def org_of(use_case: str) -> str:
        services.experiments.require_use_case(use_case)
        return locate(runtime.store, "usecase", use_case)[0] if runtime.store is not None else DEFAULT_ORG_ID

    def scorer_resource(org_id: str, use_case: str, row: dict, authors=()) -> Resource:
        active, self_approval = org_policy(runtime.store, org_id)
        return Resource(
            "scorer",
            f"{use_case}/{row['name']}",
            org_id=org_id,
            owner_id=row.get("owner_principal_id"),
            author_ids=frozenset(a for a in authors if a),
            org_active=active,
            self_approval=self_approval,
        )

    def scorer_row(org_id: str, use_case: str, scorer: str) -> dict | None:
        return next((r for r in review().repository.list(org_id, use_case) if r["name"] == scorer), None)

    def allowed(request: Request, permission: str, resource: Resource) -> bool:
        """What the page offers; audit and off hide nothing."""
        return not runtime.enforced or runtime.authorizer.allows(principal(request), permission, resource)

    @app.get("/api/scorers/format")
    def scorer_format():
        return {
            "starters": STARTERS,
            "schema": json_schema(),
            "builtin": DESCRIPTIONS,
            "decision_field": DECISION_FIELD,
        }

    @app.post("/api/scorers/validate")
    def validate(body: ContentRequest):
        try:
            found = review().validate(body.content)
        except ScorerFormatError as exc:
            return {"valid": False, "errors": exc.errors}
        return {
            "valid": True,
            "errors": [],
            "name": found.name,
            "kind": found.kind,
            "examples": len(found.examples),
            **as_parts(body.content),
        }

    @app.get("/api/usecases/{name}/scorers")
    def scorers(name: str, request: Request):
        found = review()
        org_id = org_of(name)
        row = services.experiments.use_case_row(name)
        rows = found.repository.list(org_id, name)
        return {
            "custom": [
                {**r, "can_edit": allowed(request, "scorer.edit", scorer_resource(org_id, name, r))} for r in rows
            ],
            "builtin": []
            if row is None
            else [
                {"name": g.name, "description": DESCRIPTIONS[g.name], **g.options}
                for g in builtin_gates(GateSettings(tuple(row["output_fields"]), row["decision_field"]))
            ]
            + [{"name": j, "description": DESCRIPTIONS[j]} for j in BUILTIN_JUDGES],
            "settings": row,
        }  # None: gates come from the evaluation spec

    @app.post("/api/usecases/{name}/scorers")
    def save(name: str, body: SaveRequest, request: Request):
        found = review()
        org_id = org_of(name)
        scorer = found.validate(body.content)
        existing = scorer_row(org_id, name, scorer.name)
        who = principal(request)
        if existing is not None and (who is not None or runtime.enforced):
            runtime.authorizer.require(who, "scorer.edit", scorer_resource(org_id, name, existing))
        try:
            saved = found.save(
                org_id,
                name,
                body.content,
                change_note=body.change_note.strip() or None,
                author_principal_id=who.principal_id if who else None,
                ai_drafted=body.ai_drafted,
            )
        except ValueError as exc:  # the name exists with the other kind
            raise HTTPException(400, str(exc)) from exc
        return {"name": scorer.name, **_version(saved)}

    @app.post("/api/usecases/{name}/scorers/trial")
    def trial(name: str, body: ContentRequest, request: Request):
        """A ``scorer.trial`` job (Q8): whether the scorer accepts the correct answers of the use case's own records.
        The file is checked here, so a broken one is refused at once; nothing is stored."""
        org_id = org_of(name)
        review().validate(body.content)
        wanted = studio_jobs.TrialRequest(
            use_case=name,
            org_id=org_id,
            content=body.content,
            records=services.playgrounds.known_records(name, owns=dataset_owner(request)),
        )
        started = services.job_service.enqueue(requester_of(request), studio_jobs.SCORER_TRIAL, wanted)
        return JSONResponse(job_started(services, started), status_code=202)

    @app.get("/api/usecases/{name}/scorers/jobs/{job_id}")
    def scorer_job(name: str, job_id: str, request: Request):
        """One of the person's own trials or checks (Q8): status, progress and, once it ended, the results."""
        org_of(name)
        kinds = (studio_jobs.SCORER_TRIAL, studio_jobs.SCORER_CHECK)
        return services.studio.studio_job(requester_of(request), kinds, job_id, name)

    @app.get("/api/usecases/{name}/scorers/{scorer}")
    def versions(name: str, scorer: str, request: Request):
        org_id = org_of(name)
        row = scorer_row(org_id, name, scorer)
        if row is None:
            raise ScorerNotFound(scorer)
        listed = []
        for v in review().repository.versions(org_id, name, scorer):
            resource = scorer_resource(org_id, name, row, [v.author_principal_id])
            listed.append(
                {
                    **_version(v),
                    "can_approve": allowed(request, "scorer.version.approve", resource),
                    "can_reject": allowed(request, "scorer.version.reject", resource),
                    "own": principal(request) is not None
                    and resource.self_approved_by(principal(request).principal_id),
                }
            )
        return {"name": scorer, "kind": row["kind"], "versions": listed}

    @app.get("/api/usecases/{name}/scorers/{scorer}/versions/{version}")
    def content(name: str, scorer: str, version: int):
        return {"content": review().repository.load(org_of(name), name, scorer, version)}

    @app.post("/api/usecases/{name}/scorers/{scorer}/versions/{version}/check")
    def check(name: str, scorer: str, version: int, request: Request):
        """A ``scorer.check`` job (Q8): the version on its examples, the outcome written on the version. A version that
        is not a draft any more, or does not exist, is refused at once; clicked twice, the open check is returned."""
        org_id = org_of(name)
        if review().version(org_id, name, scorer, version).status != DRAFT:
            raise ScorerAlreadyDecided(f"{scorer} v{version}")
        wanted = studio_jobs.CheckRequest(use_case=name, org_id=org_id, name=scorer, version=version)
        started = services.job_service.enqueue(requester_of(request), studio_jobs.SCORER_CHECK, wanted)
        return JSONResponse(job_started(services, started), status_code=202)

    def retire_impact(org_id: str, name: str, scorer: str, version: int) -> Impact:
        """A configuration pins its scorer versions and cannot run without them (``EvalConfigOutdated``)."""
        found = Impact()
        configs = services.eval_configs
        if configs is not None and load_lifecycle().checks("scorer", "saved_configuration"):
            used = configs.using_scorer(org_id, name, scorer, version)
            if used:
                found.block(
                    f"saved configurations use version {version} ({named(used)})",
                    "archive those configurations first, or save them again with another version",
                )
        return found

    @app.get("/api/usecases/{name}/scorers/{scorer}/versions/{version}/impact")
    def impact(name: str, scorer: str, version: int):
        return retire_impact(org_of(name), name, scorer, version).as_dict()

    @app.post("/api/usecases/{name}/scorers/{scorer}/versions/{version}/decision")
    def decision(name: str, scorer: str, version: int, body: ScorerDecision, request: Request):
        org_id = org_of(name)
        row = scorer_row(org_id, name, scorer)
        if row is None:
            raise ScorerNotFound(scorer)
        resource = scorer_resource(
            org_id, name, row, [review().version(org_id, name, scorer, version).author_principal_id]
        )
        who = principal(request)
        if who is not None or runtime.enforced:
            runtime.authorizer.require(
                who, "scorer.version.approve" if body.decision == APPROVED else "scorer.version.reject", resource
            )
        if body.decision == RETIRED:
            found = retire_impact(org_id, name, scorer, version)
            if found.blockers:
                services.logger.info(
                    "scorer_retire_refused", extra={"use_case_id": name, "scorer": scorer, "version": version}
                )
                raise HTTPException(
                    409,
                    f"{scorer} version {version} was not retired because {'; '.join(found.blockers)}. "
                    f"Nothing was changed. Please {', and '.join(found.next)}.",
                )
        done = review().decide(
            org_id,
            name,
            scorer,
            version,
            body.decision,
            note=body.note.strip(),
            reviewer=who.principal_id if who else None,
            self_approved=body.decision == APPROVED and resource.self_approved_by(who.principal_id if who else None),
            experiment_id=services.experiments.experiment_id_of(name) if body.decision == APPROVED else None,
        )
        if body.decision != REJECTED:  # the list of checks in MLflow changed
            services.experiment_view.checks_changed(name)
        return {"version": _version(done["version"]), "mlflow": done["mlflow"]}

    @app.post("/api/usecases")
    def create(body: UseCaseRequest, request: Request):
        review()
        ctx = getattr(request.state, "access", None)
        org_id = (ctx.org_id if ctx else None) or DEFAULT_ORG_ID
        who = principal(request)

        def claim(use_case_id: str) -> None:
            if runtime.store is not None:
                runtime.store.assign_resource("usecase", use_case_id, org_id, who.principal_id if who else None)

        made = services.experiments.create(body.name, body.label, org_id, claim, settings=_settings(body))
        services.experiment_view.checks_changed(body.name)
        return made.as_dict()

    @app.post("/api/usecases/{name}/settings")
    def settings(name: str, body: SettingsRequest):
        review()
        saved = services.experiments.set_settings(name, _settings(body))
        services.experiment_view.checks_changed(name)
        return {"settings": saved}


def _settings(body: SettingsRequest) -> dict:
    clean = lambda items: list(dict.fromkeys(i.strip() for i in items if i.strip()))
    decision = (body.decision_field or "").strip() or None
    outputs = clean(body.output_fields)
    if decision and decision not in outputs:
        outputs.append(decision)  # a decision field is always a required field
    return {
        "variables": clean(body.variables),
        "output_fields": outputs,
        "decision_field": decision,
        "field_meanings": {f: m.strip() for f, m in body.field_meanings.items() if f in outputs and m.strip()},
    }
