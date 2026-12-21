"""Experiments of the workspace and the use cases they are (ADR-030, US2).

    GET  /api/experiments?q&limit&offset              every experiment the administrator may see
    POST /api/experiments/{experiment_id}/label       {label}: a display label (empty removes it)
    POST /api/experiments/{experiment_id}/assign      {org_id}: becomes a use case of that organization
    POST /api/experiments/{experiment_id}/unassign    back to unassigned (Platform Team administrators)

Needs ``usecase.experiment.assign`` **in Platform Team**, whatever organization is active: superadmins
and Platform Team org admins (US-D2). An org admin sees the experiments of Platform Team and the
unassigned ones; once assigned elsewhere, only a platform administrator sees or moves them. Changes are audited.
"""

from __future__ import annotations

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from ..access.model import DEFAULT_ORG_ID, AccessMode, Resource
from ..access.runtime import AccessRuntime
from ..platform.use_cases import ExperimentNotAssignable, ExperimentNotFound, UseCaseHasScorers
from .auth import _notice
from .errors import CATALOG
from .org_scope import locate
from .traces import experiment_link

PERMISSION = "usecase.experiment.assign"


class LabelRequest(BaseModel):
    label: str = Field(default="", max_length=100)


class AssignRequest(BaseModel):
    org_id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,62}$")


def _resource(runtime: AccessRuntime) -> Resource:
    org = runtime.store.get_org(DEFAULT_ORG_ID) if runtime.store is not None else None
    return Resource.org(DEFAULT_ORG_ID, org.active if org else True)


def _may_assign(services, runtime: AccessRuntime, request: Request) -> bool:
    """Whether to offer the list. As everywhere, audit mode hides nothing."""
    if services.experiments is None:
        return False
    if runtime.mode is not AccessMode.ENFORCE:
        return True
    ctx = getattr(request.state, "access", None)
    return ctx is not None and runtime.authorizer.allows(ctx.principal, PERMISSION, _resource(runtime))


def _link(services):
    on_databricks = str(services.profile.tracking_uri or "").startswith("databricks")
    return experiment_link(services.host if on_databricks else None, services.profile.tracking_uri)


def experiments_of_use_cases(services, runtime: AccessRuntime, request: Request, scope) -> dict:
    """What the Use cases page adds to the evaluation specs: the experiment of each, the experiments
    assigned to the organization, and a notice when they could not be read."""
    body: dict = {
        "managed": [],
        "spec_experiments": {},
        "can_assign": _may_assign(services, runtime, request),
        "notice": None,
    }
    if services.experiments is None:
        return body
    link = _link(services)
    try:
        managed = [{**e.as_dict(), "url": link(e.experiment_id)} for e in services.experiments.managed()]
        specs = {name: {"experiment_id": i, "url": link(i)} for name, i in services.experiments.spec_ids().items()}
    except Exception as exc:  # MLflow or the platform tables: the specs still list, and the page says so
        notice = CATALOG.classify(exc)
        services.logger.warning("use_case_experiments_unavailable", extra={"error_type": type(exc).__name__})
        return {**body, "notice": notice.body()["detail"]}
    body["managed"] = scope.keep("usecase", managed, key="use_case_id") if scope else managed
    body["spec_experiments"] = {n: e for n, e in specs.items() if scope is None or scope.owns("usecase", n)}
    return body


def install_experiments(app: FastAPI, services, runtime: AccessRuntime) -> None:
    @app.exception_handler(ExperimentNotFound)
    @app.exception_handler(ExperimentNotAssignable)
    @app.exception_handler(UseCaseHasScorers)
    async def refused(request: Request, exc: Exception):
        return _notice(exc, services.logger)  # an expected answer, not a failure of the app

    def administer(request: Request):
        """(context, sees every organization). Raises unless the person may assign experiments."""
        if services.experiments is None:
            raise HTTPException(404, "experiments cannot be managed on this profile")
        ctx = getattr(request.state, "access", None)
        if ctx is not None or runtime.mode is AccessMode.ENFORCE:
            runtime.authorizer.require(ctx.principal if ctx else None, PERMISSION, _resource(runtime))
        return ctx, runtime.mode is not AccessMode.ENFORCE or bool(ctx.platform_roles)

    def org_of(experiment) -> str:
        if experiment.kind == "spec" and runtime.store is not None:
            return locate(runtime.store, "usecase", experiment.use_case_id)[0]
        return experiment.org_id

    def visible(experiment, everything: bool) -> bool:
        return everything or org_of(experiment) == DEFAULT_ORG_ID

    def target(request: Request, experiment_id: str):
        ctx, everything = administer(request)
        if not visible(services.experiments.get(experiment_id), everything):
            raise ExperimentNotFound(f"experiment {experiment_id}")
        return ctx

    def move(use_case_id: str, org_id: str) -> None:
        if runtime.store is not None:
            runtime.store.move_resource("usecase", use_case_id, org_id)

    def audited(ctx, experiment, change: str) -> dict:
        if runtime.store is not None and runtime.mode is not AccessMode.OFF:
            runtime.store.record_event(
                PERMISSION,
                ctx.principal.principal_id if ctx else None,
                experiment.org_id,
                "experiment",
                experiment.experiment_id,
                "allow",
                change,
            )
        return experiment.as_dict()

    @app.get("/api/experiments")
    def experiments(request: Request, q: str = "", limit: int = 10, offset: int = 0):
        _, everything = administer(request)
        limit, offset = max(1, min(int(limit), 100)), max(0, int(offset))
        needle = q.strip().lower()
        found = [
            e
            for e in services.experiments.all()
            if visible(e, everything) and (not needle or needle in e.name.lower() or needle in (e.label or "").lower())
        ]
        link = _link(services)
        orgs = runtime.store.list_orgs(500, 0)[0] if runtime.store is not None else []
        return {
            "experiments": [
                {**e.as_dict(), "org_id": org_of(e), "url": link(e.experiment_id)}
                for e in found[offset : offset + limit]
            ],
            "total": len(found),
            "truncated": services.experiments.truncated,
            "orgs": [{"org_id": o.org_id, "name": o.name} for o in orgs if o.active],
        }

    @app.post("/api/experiments/{experiment_id}/label")
    def label(experiment_id: str, body: LabelRequest, request: Request):
        ctx = target(request, experiment_id)
        return audited(ctx, services.experiments.set_label(experiment_id, body.label), "label")

    @app.post("/api/experiments/{experiment_id}/assign")
    def assign(experiment_id: str, body: AssignRequest, request: Request):
        ctx = target(request, experiment_id)
        if runtime.store is not None and not runtime.store.require_org(body.org_id).active:
            raise HTTPException(400, "this organization is suspended; choose an active one")
        return audited(ctx, services.experiments.assign(experiment_id, body.org_id, move), f"assign={body.org_id}")

    @app.post("/api/experiments/{experiment_id}/unassign")
    def unassign(experiment_id: str, request: Request):
        ctx = target(request, experiment_id)
        return audited(ctx, services.experiments.unassign(experiment_id, move), "unassign")
