"""People of an organization and the platform roles, over HTTP (item UM2, ADR-044).

    GET    /api/access/orgs/{org_id}/people?limit&offset&q&status   one row per person, search and status before paging
    POST   /api/access/orgs/{org_id}/people                         {email, display_name, roles}: add (before sign-in too)
    POST   /api/access/orgs/{org_id}/people/{principal_id}          {display_name, roles, email?}: edit
    POST   /api/access/orgs/{org_id}/people/{principal_id}/status   {status}: suspend or reactivate
    GET    /api/access/orgs/{org_id}/people/{principal_id}/impact   what suspending (?action=suspend) or removing does
    DELETE /api/access/orgs/{org_id}/people/{principal_id}          remove a person who never signed in
    GET    /api/access/people/template.csv                          the CSV template (UM3)
    POST   /api/access/orgs/{org_id}/people/import?check=1          a CSV file (multipart, 256 KB): preview, or apply (UM3)
    GET    /api/access/platform/people                              superadmins and auditors (superadmins)
    POST   /api/access/platform/people                              {email, display_name, role}: add one (superadmins)
    GET    /api/access/people/{principal_id}/move/impact?to_org_id=     what moving them changes (superadmins, UM4)
    POST   /api/access/people/{principal_id}/move                       {from_org_id, to_org_id, roles, new_owner_id?,
                                                                     reason}: move them (superadmins, UM4, UM-D12)

Every change goes through ``AccessAdmin`` (who manages whom, UM-D6; nobody changes themselves; every org keeps an
admin) and is audited. Request bodies forbid extra fields, so no body can carry an organization (UM-D1). Another
organization's person or organization answers "not found". Logs carry principal and org IDs, never e-mails or names.
"""

from __future__ import annotations

from datetime import datetime
from typing import Iterable

from fastapi import FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field

from .. import dataset_jobs
from ..access.admin import holds_platform_role
from ..access.errors import NotSignedIn, PermissionDenied
from ..access.model import Binding, Principal, Resource, Scope, ScopeType
from ..access.moves import MovePlan, prompt_names
from ..access.onboarding import (
    MAX_BYTES,
    OnboardingPlan,
    PeopleFile,
    PeopleFileInvalid,
    UploadLimiter,
    result_csv,
    rows_of_import,
    summarize,
    template_csv,
)
from ..access.people import PeopleManagedByOrgAdmin
from ..access.runtime import AccessRuntime
from ..impact import Impact, count, named
from ..jobs.errors import JobNotFound
from ..logging_config import get_logger
from .job_routes import job_started, requester_of

_NEXT = {
    "self_change": "ask another superadmin",
    "person_invited": "remove them and add them to the other organization",
    "person_suspended": "reactivate them first",
    "last_admin": "give another person the org admin role first",
    "same_org": "choose another organization",
    "org_suspended": "choose an active organization",
}

LOG = get_logger(__name__)
ROLE = r"^[a-z_]{2,40}$"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PersonRequest(_Strict):
    email: str = Field(min_length=3, max_length=320)
    display_name: str = Field(min_length=1, max_length=200)
    roles: list[str] = Field(min_length=1, max_length=10)


class EditPersonRequest(_Strict):
    display_name: str = Field(min_length=1, max_length=200)
    roles: list[str] = Field(min_length=1, max_length=10)
    email: str | None = Field(default=None, min_length=3, max_length=320)


class PersonStatusRequest(_Strict):
    status: str = Field(pattern=r"^(active|suspended)$")


class PlatformPersonRequest(_Strict):
    email: str = Field(min_length=3, max_length=320)
    display_name: str = Field(min_length=1, max_length=200)
    role: str = Field(pattern=ROLE)


class MovePersonRequest(_Strict):
    from_org_id: str = Field(min_length=1, max_length=100)  # where the superadmin saw them: a second move conflicts
    to_org_id: str = Field(min_length=1, max_length=100)
    roles: list[str] = Field(min_length=1, max_length=10)
    new_owner_id: str | None = Field(default=None, min_length=1, max_length=100)
    reason: str = Field(min_length=1, max_length=500)


def _page(limit: int, offset: int) -> tuple[int, int]:
    return max(1, min(int(limit), 100)), max(0, int(offset))


def _when(value) -> str | None:
    return None if value is None else str(value)


def person_dict(person: Principal, bindings: Iterable[Binding], scope: Scope, now: datetime) -> dict:
    """One row: the roles at ``scope`` only (org admins never see platform roles), and whether only superadmins
    manage this person (X-58, UM-D6): a yes/no, never which platform role, so the page offers no action the API
    refuses."""
    bindings = list(bindings)
    return {
        "principal_id": person.principal_id,
        "display_name": person.display_name,
        "email": person.email,
        "kind": person.kind.value,
        "status": person.status,
        "last_sign_in_at": _when(person.last_sign_in_at),
        "roles": [
            {"binding_id": b.binding_id, "role": b.role, "source": b.source}
            for b in bindings
            if b.scope == scope and b.revoked_at is None
        ],
        "managed_by_superadmins": holds_platform_role(bindings, now),
    }


def _as_job(services, rows: int, size: int) -> bool:
    """Q9: a people file above ``jobs.inline`` is applied in the background where the worker reaches the platform."""
    return dataset_jobs.reaches_platform(services.profile) and not services.profile.jobs.inline(rows, size)


def install_people_routes(
    app: FastAPI, runtime: AccessRuntime, limiter: UploadLimiter | None = None, services=None
) -> None:
    limiter = limiter or UploadLimiter()

    def ready(request: Request):
        if runtime.store is None or runtime.admin is None:
            raise HTTPException(404, "access control is not available on this profile")
        ctx = getattr(request.state, "access", None)
        if ctx is None:
            raise NotSignedIn("sign in to manage people")
        return ctx

    def manager(actor: Principal, org) -> str | None:
        """What the signed-in person may do with this org's people: org_admin | org_without_admin (all), suspend
        (a superadmin where the org has an admin) or None (read only)."""
        try:
            return runtime.admin.people_manager(actor, org)
        except PeopleManagedByOrgAdmin:
            return "suspend"
        except PermissionDenied:
            return None

    @app.get("/api/access/orgs/{org_id}/people")
    def people(
        org_id: str,
        request: Request,
        limit: int = 10,
        offset: int = 0,
        q: str | None = Query(default=None, max_length=100),
        status: str | None = Query(default=None, pattern=r"^(active|invited|suspended)$"),
    ):
        ctx = ready(request)
        org = runtime.admin.visible_org(ctx.principal, org_id)
        limit, offset = _page(limit, offset)
        # PF5: the page, its total and the counts by status in two statements (three with search text)
        rows, total, counts = runtime.store.people_page(org_id, limit, offset, (q or "").strip() or None, status)
        return {
            "people": [person_dict(p, b, Scope.org(org_id), runtime.store.clock()) for p, b in rows],
            "total": total,
            "counts": {
                "people": sum(counts.values()),
                "invited": counts.get("invited", 0),
                "suspended": counts.get("suspended", 0),
            },
            "has_org_admin": runtime.admin.has_active_org_admin(org_id),
            "manage": manager(ctx.principal, org),
        }

    @app.post("/api/access/orgs/{org_id}/people")
    def add_person(org_id: str, body: PersonRequest, request: Request):
        ctx = ready(request)
        change = runtime.admin.add_person(ctx.principal, org_id, body.email, body.display_name, body.roles)
        person = runtime.store.get_principal(change.principal.principal_id) or change.principal
        return {
            "outcome": change.outcome,
            "person": person_dict(
                person, runtime.store.bindings_for(person.principal_id), Scope.org(org_id), runtime.store.clock()
            ),
        }

    @app.get("/api/access/people/template.csv")
    def people_template(request: Request):
        ready(request)
        org_roles = [r.name for r in runtime.catalog.roles.values() if r.scope is ScopeType.ORG]
        return PlainTextResponse(
            template_csv(org_roles),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="people-template.csv"'},
        )

    # registered before ``people/{principal_id}``, which would take "import" for a person's ID
    @app.post("/api/access/orgs/{org_id}/people/import")
    def import_people(org_id: str, request: Request, file: UploadFile = File(...), check: int = Query(default=0)):
        # a plain function: it runs in a worker thread, so a large file holds nobody else up (X-86)
        ctx = ready(request)
        org = runtime.admin.visible_org(ctx.principal, org_id)
        actor = ctx.principal
        limiter.hit(actor.principal_id, "check" if check else "apply")
        try:
            declared = int(request.headers.get("content-length") or 0)
            if declared > MAX_BYTES + 16 * 1024:  # the file plus the multipart framing
                raise PeopleFileInvalid(f"The file is larger than {MAX_BYTES // 1024} KB.", "too_large")
            rows = PeopleFile.parse(file.file.read(MAX_BYTES + 1))
        except PeopleFileInvalid as exc:
            runtime.store.record_event("person.import", actor.principal_id, org_id, "file", None, "deny", exc.reason)
            LOG.info(
                "people_file_refused",
                extra={"org_id": org_id, "principal_id": actor.principal_id, "reason": exc.reason},
            )
            raise
        plan = OnboardingPlan(runtime.admin)
        if not check and services is not None and _as_job(services, len(rows), declared):
            # Q9: a large file is applied by a ``people.import`` job, after the same check of who may manage people
            runtime.admin.people_manager(actor, org)
            rows_out = [
                {"number": r.number, "email": r.email, "display_name": r.display_name, "roles": list(r.roles)}
                for r in rows
            ]
            started = services.job_service.enqueue(
                requester_of(request),
                dataset_jobs.PEOPLE_IMPORT,
                dataset_jobs.PeopleJob(org_id=org.org_id, rows=rows_out),
            )
            return JSONResponse(job_started(services, started), status_code=202)
        results = plan.check(actor, org, rows) if check else plan.apply(actor, org, rows)
        return {
            "checked": bool(check),
            "summary": summarize(results).as_dict(),
            "rows": [r.as_dict() for r in results],
            "csv": result_csv(results),
        }

    @app.get("/api/access/orgs/{org_id}/people/import/{job_id}")
    def people_import_result(org_id: str, job_id: str, request: Request):
        """The admin's own people-import job (Q9): its status and, once it ended, every row's outcome as recorded in
        the audit (ADR-052), with the result CSV; anyone else's job, or one for another organization, is not found."""
        ready(request)
        if services is None:
            raise JobNotFound(f"job {job_id} not found")
        found = services.own_job(requester_of(request), (dataset_jobs.PEOPLE_IMPORT,), job_id)
        if found.get("resource_id") != org_id:
            raise JobNotFound(f"job {job_id} not found")
        if found["status"] != "succeeded":
            return {**found, "rows": [], "csv": ""}
        rows = rows_of_import(runtime.store, job_id, org_id)
        return {
            **found,
            "checked": False,
            "summary": (found.get("result") or {}).get("summary"),
            "rows": [r.as_dict() for r in rows],
            "csv": result_csv(rows),
        }

    @app.post("/api/access/orgs/{org_id}/people/{principal_id}")
    def edit_person(org_id: str, principal_id: str, body: EditPersonRequest, request: Request):
        ctx = ready(request)
        change = runtime.admin.edit_person(
            ctx.principal, org_id, principal_id, body.display_name, body.roles, body.email
        )
        return {
            "outcome": change.outcome,
            "person": person_dict(
                change.principal, runtime.store.bindings_for(principal_id), Scope.org(org_id), runtime.store.clock()
            ),
        }

    @app.post("/api/access/orgs/{org_id}/people/{principal_id}/status")
    def person_status(org_id: str, principal_id: str, body: PersonStatusRequest, request: Request):
        ctx = ready(request)
        person = runtime.admin.set_person_status(ctx.principal, org_id, principal_id, body.status)
        return person_dict(person, runtime.store.bindings_for(principal_id), Scope.org(org_id), runtime.store.clock())

    @app.get("/api/access/orgs/{org_id}/people/{principal_id}/impact")
    def person_impact(
        org_id: str,
        principal_id: str,
        request: Request,
        action: str = Query(default="suspend", pattern=r"^(suspend|remove)$"),
    ):
        """What suspending or removing this person changes, with the checks of the action itself."""
        ctx = ready(request)
        person, blockers = runtime.admin.person_blockers(ctx.principal, org_id, principal_id, action)
        found = Impact()
        for reason in blockers:
            found.block(
                reason,
                "give another person the administrator role first"
                if "last administrator" in reason
                else "ask another administrator",
            )
        if blockers:
            return found.as_dict()
        now, store = runtime.store.clock(), runtime.store
        roles = sorted(
            {
                b.role.replace("_", " ")
                for b in store.bindings_for(principal_id)
                if b.scope == Scope.org(org_id) and b.effective(now)
            }
        )
        if action == "remove":
            found.effects.append(
                "Their invitation ends: they cannot sign in to this organization, and nothing else refers to them."
            )
            return found.as_dict()
        found.effects.append(
            f"They cannot sign in until you reactivate them. Their role{'s' if len(roles) != 1 else ''} "
            f"{named(roles) or 'here'} and their history stay."
        )
        sessions = store.open_sessions(principal_id)
        if sessions:
            found.effects.append(f"{count(sessions, 'open session')} end{'s' if sessions == 1 else ''} at once.")
        owned = sorted(
            name.rsplit(".", 1)[-1]
            for name, (org, owner) in store.resource_map("prompt").items()
            if (org, owner) == (org_id, principal_id)
        )
        if owned:
            found.effects.append(
                f"They own {count(len(owned), 'prompt')}: {named(owned)}. They stay; administrators "
                "can give them another owner."
            )
        if any(b.scope.type is ScopeType.PLATFORM for b in store.bindings_for(principal_id)):
            found.effects.append("Their platform role stops working too.")
        LOG.info("person_impact", extra={"org_id": org_id, "principal_id": person.principal_id, "action": action})
        return found.as_dict()

    @app.delete("/api/access/orgs/{org_id}/people/{principal_id}")
    def remove_person(org_id: str, principal_id: str, request: Request):
        ctx = ready(request)
        runtime.admin.remove_invited(ctx.principal, org_id, principal_id)
        return {"removed": principal_id}

    @app.get("/api/access/platform/people")
    def platform_people(
        request: Request, limit: int = 10, offset: int = 0, q: str | None = Query(default=None, max_length=100)
    ):
        ctx = ready(request)
        runtime.authorizer.require(ctx.principal, "access.grant.any", Resource.platform())
        limit, offset = _page(limit, offset)
        rows, total = runtime.store.platform_people(limit, offset, (q or "").strip() or None)
        return {"people": [person_dict(p, b, Scope.platform(), runtime.store.clock()) for p, b in rows], "total": total}

    @app.post("/api/access/platform/people")
    def add_platform_person(body: PlatformPersonRequest, request: Request):
        ctx = ready(request)
        change = runtime.admin.add_platform_person(ctx.principal, body.email, body.display_name, body.role)
        person = runtime.store.get_principal(change.principal.principal_id) or change.principal
        return {
            "outcome": change.outcome,
            "person": person_dict(
                person, runtime.store.bindings_for(person.principal_id), Scope.platform(), runtime.store.clock()
            ),
        }

    @app.get("/api/access/people/{principal_id}/move/impact")
    def move_impact(
        principal_id: str, request: Request, to_org_id: str | None = Query(default=None, min_length=1, max_length=100)
    ):
        """What moving this person changes (UM-D12), with the checks of the move itself; also who may own their
        prompts next. Changes nothing."""
        ctx = ready(request)
        plan = runtime.admin.move_impact(ctx.principal, principal_id, to_org_id)
        return {
            **move_effects(plan).as_dict(),
            "from_org": plan.from_org.as_dict(),
            "owns": len(plan.owned),
            "owners": [{"principal_id": pid, "display_name": name} for pid, name in plan.owners],
        }

    @app.post("/api/access/people/{principal_id}/move")
    def move_person(principal_id: str, body: MovePersonRequest, request: Request):
        ctx = ready(request)
        person = runtime.admin.move_person(
            ctx.principal, principal_id, body.to_org_id, body.roles, body.new_owner_id, body.reason, body.from_org_id
        )
        return {
            "moved": principal_id,
            "to_org_id": body.to_org_id,
            "person": person_dict(
                person, runtime.store.bindings_for(principal_id), Scope.org(body.to_org_id), runtime.store.clock()
            ),
        }


def move_effects(plan: MovePlan) -> Impact:
    """The dialog's lines: what stands in the way, then what the move changes (UM-D12)."""
    found = Impact()
    for refusal in plan.refusals:
        found.block(
            refusal.notice_message.removesuffix(" Nothing was changed."),
            _NEXT.get(refusal.rule, "ask another superadmin"),
        )
    old = plan.from_org.name
    roles = sorted({b.role.replace("_", " ") for b in plan.ending})
    found.effects.append(
        f"Their role{'s' if len(roles) != 1 else ''} in {old} end{'s' if len(roles) == 1 else ''}: {named(roles)}."
        if roles
        else f"They hold no role in {old} now."
    )
    if plan.group_roles:
        groups = named(r.replace("_", " ") for r in plan.group_roles)
        found.effects.append(
            f"Their {groups} role{'s' if len(plan.group_roles) != 1 else ''} came from identity-provider "
            "groups: ask the identity-provider team to change their groups, or the roles are not given again."
        )
    kinds = (("prompt", "prompt"), ("dataset", "dataset"), ("usecase", "use case"))
    owned = [
        f"{count(n, label)} ({named(prompt_names(names))})"
        for kind, label in kinds
        if (n := len(names := [name for k, name in plan.owned if k == kind]))
    ]
    if owned:
        found.effects.append(f"They own {named(owned)} in {old}. They stay there with the new owner you choose.")
    found.effects.append(f"Agents and scorers they registered stay in {old}; its org admins can still change them.")
    if plan.shares:
        found.effects.append(
            f"{count(len(plan.shares), 'prompt')} shared with them in {old} "
            f"{'is' if len(plan.shares) == 1 else 'are'} no longer shared with them."
        )
    if plan.sessions:
        found.effects.append(
            f"{count(plan.sessions, 'open session')} end{'s' if plan.sessions == 1 else ''} at once; "
            "their next sign-in opens the new organization."
        )
    found.effects.append(
        f"Their past work (versions, approvals, runs, conversations) keeps their name and stays in {old}. "
        "Platform roles do not change."
    )
    return found
