"""Model Management, Assessment: parameters, assessments and their scorecards (MM10, docs/spec-model-management.md).

  GET  /api/platform/model-parameters                         the parameters and their limits (registry.view)
  POST /api/platform/model-parameters                         add a fact to be entered by a person (model.parameter.manage)
  PUT  /api/platform/model-parameters/{key}                   change a limit or the requirement: a new version
  POST /api/platform/model-assessments/estimate               calls and cost, shown before anything starts (model.assess)
  POST /api/platform/model-assessments                        start one (model.assess): 202 with the job
  GET  /api/platform/model-assessments                        the assessments, paged on the server
  GET  /api/platform/model-assessments/{id}                   one scorecard, with its job
  POST /api/platform/model-assessments/{id}/cancel            stop it
  PUT  /api/platform/model-assessments/{id}/facts             enter the facts of a model with their source

An assessment gives the council facts; it never approves a model. Every route answers for the Platform Team as a whole
(``require_for_all``). The rules are in :mod:`lighthouse_poc.platform.model_assessment`; the work is the ``model.assess`` job.
"""

from __future__ import annotations

import logging
import re
import threading
import uuid
from datetime import datetime, timezone

from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi import Path as PathParam
from fastapi.responses import JSONResponse

from ..assessment_jobs import MODEL_ASSESS, GoldenSet, ModelAssess, judge_problem, plan
from ..jobs.errors import JobError
from ..platform.model_assessment.grant import hash_of, new_grant
from ..platform.model_assessment.parameters import ParameterInvalid, checked
from ..platform.model_assessment.scorecard import MISSING, state_of, verdict
from ..platform.model_assessment.store import OPEN, AssessmentStore, NewAssessment
from ..platform.model_register.policy import ModelPolicy
from .job_routes import job_started, requester_of
from .person import person_name
from .platform_scope import allowed_for_all, record_for_all, require_for_all

ASSESS, MANAGE = "model.assess", "model.parameter.manage"


def _id():
    """A path parameter of its own for each route: one shared object keeps the name of the first route that used it."""
    return PathParam(max_length=40, pattern=r"^[A-Za-z0-9_\-]+$")


UNREADABLE = "The model parameters could not be read, so nothing was started or changed. Please try again in a minute."
KEY = re.compile(r"^[a-z][a-z0-9_]{2,40}$")


def install_model_assessments(app: FastAPI, services, log: logging.Logger) -> None:
    starting = threading.Lock()  # the check for a running assessment and the new one are one step

    def store() -> AssessmentStore:
        return AssessmentStore(
            services.sql.read,
            lambda sql: services.execute_all([sql]),
            lambda name: f"{services._mkt()}.{name}",
            services.queries.dialect,
        )

    def parameters():
        found = getattr(services.profile, "parameters", None)
        if found is None:
            raise HTTPException(
                409, "The model parameters are kept in the platform tables, which this environment does not have."
            )
        return found

    def current(strict: bool = False) -> dict:
        live = parameters()
        try:
            found = live.refresh(strict=True) if strict else (live.get() or live.refresh(strict=True))
        except Exception as exc:  # the cause stays in the log; the person gets one next step
            log.warning("model_parameters_not_read", extra={"error_type": type(exc).__name__})
            raise HTTPException(503, UNREADABLE) from exc
        if found is None:
            raise HTTPException(503, UNREADABLE)
        return found

    def entries() -> dict:
        reg = getattr(services.profile, "register", None)
        found = reg.refresh(strict=True) if reg is not None else None
        if found is None:
            raise HTTPException(503, "The model register could not be read. Please try again in a minute.")
        return found

    # ------------------------------------------------------------ parameters
    @app.get("/api/platform/model-parameters")
    def listed_parameters(request: Request):
        require_for_all(request, "registry.view")
        current()
        return {
            "parameters": [p.as_dict() for p in parameters().parameters()],
            "can_edit": allowed_for_all(request, MANAGE),
        }

    @app.post("/api/platform/model-parameters", status_code=201)
    def add_fact(request: Request, body: dict = Body(...)):
        require_for_all(request, MANAGE)
        current(strict=True)
        try:
            parameter, statements = parameters().new_fact(body, person_name(request, services.profile) or "app")
        except ParameterInvalid as exc:
            raise HTTPException(
                422, {"message": "Some fields need attention. Nothing was saved.", "fields": exc.fields}
            ) from None
        services.execute_all(statements)
        parameters().refresh()
        record_for_all(request, MANAGE, "model_parameter", parameter.key, "added")
        return {"key": parameter.key, "version": 1}

    @app.put("/api/platform/model-parameters/{key}")
    def change_parameter(request: Request, key: str = _id(), body: dict = Body(...)):
        require_for_all(request, MANAGE)
        found = current(strict=True)
        parameter = found.get(key)
        if parameter is None:
            raise HTTPException(404, f"There is no parameter {key}.")
        try:
            limit, requirement = checked(parameter, body)
        except ParameterInvalid as exc:
            raise HTTPException(
                422, {"message": "Some fields need attention. Nothing was saved.", "fields": exc.fields}
            ) from None
        if limit == parameter.limit and requirement == parameter.requirement:
            return {"key": key, "version": parameter.version, "changed": False}
        services.execute_all(parameters().statements(parameter, body, person_name(request, services.profile) or "app"))
        parameters().refresh()
        record_for_all(request, MANAGE, "model_parameter", key, f"version {parameter.version + 1}")
        log.info(
            "model_parameter_changed",
            extra={"reason": key, "kpi_name": "model_parameter_changes", "kpi_value": 1},
        )
        return {"key": key, "version": parameter.version + 1, "changed": True}

    # ------------------------------------------------------------ assessments
    def asked(body: dict) -> tuple[str, str, str | None, str | None, list[GoldenSet]]:
        reg_id, model = str(body.get("register_id") or ""), str(body.get("model_key") or "")
        compare, judge = body.get("compare_key") or None, body.get("judge") or body.get("judge_key") or None
        errors: dict[str, str] = {}
        if not reg_id:
            errors["register_id"] = "Choose the register entry."
        if not model:
            errors["model_key"] = "Choose the model to assess."
        try:
            sets = [GoldenSet(**d) for d in body.get("datasets") or []]
        except Exception:
            sets = []
            errors["datasets"] = "Each golden set needs a prompt name and a version number."
        sets = list({(g.prompt_name, g.version, g.dataset): g for g in sets}.values())  # a golden set twice counts once
        if len(sets) > 6:
            errors["datasets"] = "Choose at most six golden sets."
        if errors:
            raise HTTPException(422, {"message": "Some fields need attention. Nothing was started.", "fields": errors})
        return reg_id, model, compare, judge, sets

    def checked_models(reg_id: str, model: str, compare: str | None) -> list[str]:
        from ..platform.model_admin import catalog_entries

        register = entries()
        if reg_id not in register:
            raise HTTPException(404, f"There is no register entry {reg_id}.")
        catalog = {e.key: e for e in catalog_entries(services.profile)}
        errors: dict[str, str] = {}
        if model not in catalog:
            errors["model_key"] = f"{model} is not in the catalog."
        elif catalog[model].register_id != reg_id:
            errors["model_key"] = "Save the catalog entry with this register entry first."
        if compare:
            if compare not in catalog:
                errors["compare_key"] = f"{compare} is not in the catalog."
            elif compare == model:
                errors["compare_key"] = "Compare with another model."
            elif not ModelPolicy(services.profile).verdict(compare, "app").allowed:
                errors["compare_key"] = "Compare only with a model the register allows."
        if errors:
            raise HTTPException(422, {"message": "Some fields need attention. Nothing was started.", "fields": errors})
        return [k for k in (model, compare) if k]

    def golden_sets(request: Request, sets: list[GoldenSet]) -> tuple[list[GoldenSet], int]:
        """The chosen golden sets, through the same checks as Run evaluation (the prompt is the person's to work on, not
        retired, with a spec and a dataset of the use case and the organization that fits it). Returns them with the dataset
        each settles on (the one the evaluation runs) and the number of cases of all of them."""
        check = getattr(app.state, "checked_golden_set", None)
        if check is None:
            raise HTTPException(409, "Evaluations are not available here, so no golden set can be chosen.")
        checked, cases = [], 0
        for g in sets:
            dataset, count = check(g.prompt_name, g.version, g.dataset, request)
            checked.append(g.model_copy(update={"dataset": dataset}))
            cases += count
        return checked, cases

    @app.post("/api/platform/model-assessments/estimate")
    def estimate(request: Request, body: dict = Body(...)):
        require_for_all(request, ASSESS)
        reg_id, model, compare, judge, sets = asked(body)
        models = checked_models(reg_id, model, compare)
        sets, cases = golden_sets(request, sets)
        shown = plan(services.profile, models, sets, golden_cases=cases)
        problem = judge_problem(services.profile, models, judge)
        return {**shown, "models": models, "quality_note": problem or None}

    @app.post("/api/platform/model-assessments", status_code=202)
    def start(request: Request, body: dict = Body(...)):
        require_for_all(request, ASSESS)
        reg_id, model, compare, judge, sets = asked(body)
        current()
        models = checked_models(reg_id, model, compare)
        sets, cases = golden_sets(request, sets)
        db = store()
        who = requester_of(request)
        shown = plan(services.profile, models, sets, golden_cases=cases)
        assessment_id = "asm_" + uuid.uuid4().hex[:12]
        grant = new_grant(assessment_id)
        slots = services.job_service.fair_use.max_concurrent(getattr(services.profile.worker, "max_concurrent", 8))
        if slots < 2:  # the assessment waits for its evaluations: with one slot they could never start
            raise HTTPException(
                409,
                "An assessment needs a worker that runs at least two jobs at once, because it waits for the evaluations "
                "it starts. Raise 'jobs at once' for the worker (Job limits) and start it again.",
            )
        with starting:
            around = db.listed(register_id=reg_id, limit=50)[0]
            reconcile(around)  # one whose job ended no longer stands in the way
            if any(a["status"] in OPEN and a["model_key"] in models for a in around):
                raise HTTPException(409, "An assessment of this model is already running. Wait for it or cancel it.")
            _create(db, assessment_id, reg_id, model, compare, judge, sets, grant, shown, who, request)
        return _enqueue(db, assessment_id, reg_id, model, compare, judge, sets, grant, who, request)

    def _create(db, assessment_id, reg_id, model, compare, judge, sets, grant, shown, who, request):
        db.create(
            NewAssessment(
                assessment_id,
                reg_id,
                model,
                compare,
                judge,
                json_of(sets),
                hash_of(grant),
                shown["screening_calls"],
                shown["estimated_cost"],
                who.principal_id or "",
                person_name(request, services.profile),
                who.org_id,
            )
        )

    def _enqueue(db, assessment_id, reg_id, model, compare, judge, sets, grant, who, request):
        try:
            wanted = ModelAssess(
                assessment_id=assessment_id,
                register_id=reg_id,
                model_key=model,
                compare_key=compare,
                judge_key=judge,
                datasets=sets,
                grant=grant.encode(),
            )
            started = services.job_service.enqueue(who, MODEL_ASSESS, wanted)
        except Exception:
            db.move(assessment_id, "failed")  # nothing is running: the grant ends here
            raise
        db.set_job(assessment_id, started.job.job_id)
        record_for_all(request, ASSESS, "model_assessment", assessment_id, "started")
        log.info(
            "model_assessment_started",
            extra={"register_id": reg_id, "kpi_name": "model_assessments_started", "kpi_value": 1},
        )
        return JSONResponse({**job_started(services, started), "assessment_id": assessment_id}, status_code=202)

    def reconcile(rows: list[dict]) -> None:
        """An assessment still open whose job has ended (lost, timed out, cancelled while queued) ends with it, so its
        grant ends too."""
        for row in rows:
            if row["status"] not in OPEN or not row.get("job_id"):
                continue
            try:
                job = services.job_service.get(requester_of_system(row), row["job_id"])
            except Exception:  # not readable: leave it, the next read asks again
                continue
            if not job.status.open:
                row["status"] = {"succeeded": "completed", "cancelled": "cancelled"}.get(job.status.value, "failed")
                store().move(row["assessment_id"], row["status"])

    @app.get("/api/platform/model-assessments")
    def listed(
        request: Request,
        register_id: str | None = Query(None, max_length=40),
        limit: int = Query(10, ge=1, le=100),
        offset: int = Query(0, ge=0),
    ):
        require_for_all(request, "registry.view")
        rows, total = store().listed(register_id=register_id, limit=limit, offset=offset)
        reconcile(rows)
        return {"assessments": rows, "total": total, "limit": limit, "offset": offset}

    def scorecard(assessment: dict) -> dict:
        found = current()
        models = [m for m in (assessment["model_key"], assessment.get("compare_key")) if m]
        results = store().results(assessment["assessment_id"])
        by_key: dict[str, dict] = {}
        for r in results:
            by_key.setdefault(r["parameter_key"], {})[r["model_key"]] = {
                k: r.get(k)
                for k in (
                    "value",
                    "state",
                    "cases",
                    "run_id",
                    "reason",
                    "source",
                    "entered_by",
                    "parameter_version",
                    "limit_value",
                )
            } | {"entered_at": str(r["entered_at"]) if r.get("entered_at") else None}
        rows = []
        for key, cells in by_key.items():
            parameter = found.get(key)
            sample = next(iter(cells.values()))
            rows.append(
                {
                    "key": key,
                    "name": parameter.name if parameter else key,
                    "group": parameter.group if parameter else "",
                    "unit": parameter.unit if parameter else "",
                    "kind": parameter.kind if parameter else "measure",
                    "choices": list(parameter.choices) if parameter else [],
                    "requirement": _requirement(results, key),
                    "direction": _direction(results, key),
                    "limit": sample.get("limit_value"),
                    "cells": cells,
                }
            )
        order = {"quality": 0, "behaviour": 1, "reliability": 2, "safety": 3, "performance": 4, "fact": 5}
        rows.sort(key=lambda r: (order.get(r["group"], 9), r["name"]))
        verdicts = {
            m: verdict(
                [(r["requirement"], r["cells"].get(m, {"state": MISSING})["state"]) for r in rows if m in r["cells"]]
            )
            for m in models
        }
        return {"models": models, "rows": rows, "verdicts": verdicts}

    def _requirement(results: list[dict], key: str) -> str:
        return next(r["requirement"] for r in results if r["parameter_key"] == key)

    def _direction(results: list[dict], key: str) -> str:
        return next(r["direction"] for r in results if r["parameter_key"] == key)

    @app.get("/api/platform/model-assessments/{assessment_id}")
    def one(request: Request, assessment_id: str = _id()):
        require_for_all(request, "registry.view")
        assessment = store().get(assessment_id)
        if assessment is None:
            raise HTTPException(404, f"There is no assessment {assessment_id}.")
        reconcile([assessment])
        job = None
        if assessment.get("job_id"):
            try:
                found = services.job_service.get(requester_of_system(assessment), assessment["job_id"])
                job = {
                    "job_id": found.job_id,
                    "status": found.status.value,
                    "progress": found.progress,
                    "message": found.message,
                }
            except Exception:  # the job is not readable: the scorecard still is
                job = None
        return {
            "assessment": assessment,
            "job": job,
            **scorecard(assessment),
            "can_start": allowed_for_all(request, ASSESS),
        }

    @app.post("/api/platform/model-assessments/{assessment_id}/cancel")
    def cancel(request: Request, assessment_id: str = _id()):
        require_for_all(request, ASSESS)
        db = store()
        assessment = db.get(assessment_id)
        if assessment is None:
            raise HTTPException(404, f"There is no assessment {assessment_id}.")
        if assessment["status"] not in OPEN:
            raise HTTPException(409, f"This assessment has ended ({assessment['status']}).")
        if not assessment.get("job_id"):  # its job is not made yet: nothing runs, so it ends here
            db.move(assessment_id, "cancelled")
            return {"assessment_id": assessment_id, "status": "cancelled"}
        try:
            job = services.job_service.cancel(requester_of(request), assessment["job_id"])
        except JobError as exc:
            raise HTTPException(409, str(exc)) from exc
        if not job.status.open:  # cancelled while it waited: the job never ran, so nothing else will end the assessment
            db.move(assessment_id, "cancelled")
        record_for_all(request, ASSESS, "model_assessment", assessment_id, "cancel requested")
        return {"assessment_id": assessment_id, "status": "cancelled" if not job.status.open else "cancelling"}

    @app.put("/api/platform/model-assessments/{assessment_id}/facts")
    def facts(request: Request, assessment_id: str = _id(), body: dict = Body(...)):
        require_for_all(request, ASSESS)
        db = store()
        assessment = db.get(assessment_id)
        if assessment is None:
            raise HTTPException(404, f"There is no assessment {assessment_id}.")
        model = str(body.get("model_key") or "")
        if model not in (assessment["model_key"], assessment.get("compare_key")):
            raise HTTPException(
                422, {"message": "Choose one of the models assessed.", "fields": {"model_key": "Unknown."}}
            )
        found, errors, saved = current(strict=True), {}, []
        who, at = person_name(request, services.profile) or "app", datetime.now(timezone.utc)
        for key, entry in (body.get("facts") or {}).items():
            parameter = found.get(key)
            value, source = (
                str((entry or {}).get("value") or "").strip(),
                str((entry or {}).get("source") or "").strip(),
            )
            if parameter is None or not parameter.is_fact:
                errors[key] = "This is not a fact to enter."
            elif not value or len(value) > 300:
                errors[key] = "Enter a value of at most 300 characters."
            elif parameter.choices and value not in parameter.choices:
                errors[key] = "Choose one of: " + ", ".join(parameter.choices) + "."
            elif not source or len(source) > 300:
                errors[key] = "Say where it was found, in at most 300 characters."
            else:
                saved.append((parameter, value, source))
        if errors:
            raise HTTPException(422, {"message": "Some fields need attention. Nothing was saved.", "fields": errors})
        for parameter, value, source in saved:
            db.put_fact(
                assessment_id,
                model,
                parameter.key,
                {
                    "parameter_version": parameter.version,
                    "direction": parameter.direction,
                    "limit_value": None,
                    "requirement": parameter.requirement,
                    "value": value,
                    "state": state_of(parameter, value),
                    "source": source,
                    "entered_by": who[:200],
                    "entered_at": at,
                },
            )
        record_for_all(request, ASSESS, "model_assessment", assessment_id, f"{len(saved)} fact(s) entered")
        return {"assessment_id": assessment_id, "saved": len(saved)}


def json_of(sets: list[GoldenSet]) -> str:
    import json

    return json.dumps([s.model_dump(exclude_none=True) for s in sets], sort_keys=True)


def requester_of_system(row: dict):
    """The job of an assessment is read as the person who started it."""
    from ..jobs.model import Requester

    return Requester(row.get("started_by") or None, row.get("org_id") or None)
