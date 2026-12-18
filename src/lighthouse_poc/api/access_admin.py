"""Access administration over HTTP: organizations, members, group mappings, audit (ADR-028, item AC6).

    GET    /api/access/roles                                 role catalogue (names, scope, description)
    GET    /api/access/orgs?limit&offset                     organizations the person may see
    POST   /api/access/orgs                                  {org_id, name}: create (superadmin)
    POST   /api/access/orgs/{org_id}/name                    {name}: rename (superadmin; org admin: their own; not Platform Team)
    POST   /api/access/orgs/{org_id}/status                  {status}: suspend or reactivate (superadmin); GET .../impact
    POST   /api/access/orgs/{org_id}/settings                {self_approval}: allowed | blocked (org admin, AC13)
    GET    /api/access/orgs/{org_id}/members?limit&offset    role bindings in the org
    POST   /api/access/orgs/{org_id}/members                 {email, role}: grant (the person signed in once)
    DELETE /api/access/bindings/{binding_id}                 revoke; GET .../impact: what it changes
    GET    /api/access/orgs/{org_id}/mappings                identity-provider group -> role
    POST   /api/access/orgs/{org_id}/mappings                {group, role, issuer?}
    DELETE /api/access/orgs/{org_id}/mappings/{mapping_id}
    GET    /api/access/audit?limit&offset&org_id             access audit (newest first)

Every change goes through ``AccessAdmin`` (its rules: nobody changes their own roles, grants only what
they hold, every org keeps an admin) and is audited. Lists page on the server (``limit`` 10/25/50/100).
"""
from __future__ import annotations

import logging

from fastapi import FastAPI, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from ..access.errors import AccessError, BindingChangeRefused, NotSignedIn
from ..access.names import DefaultOrgLocked, OrgNameInvalid, OrgNameTaken
from ..access.model import Resource, Scope
from ..access.runtime import AccessRuntime
from ..impact import Impact, count, named

LOG = logging.getLogger(__name__)
ORG_ID = r"^[a-z0-9][a-z0-9-]{1,62}$"
ROLE = r"^[a-z_]{2,40}$"


class OrgRequest(BaseModel):
    org_id: str = Field(pattern=ORG_ID)
    name: str = Field(min_length=1, max_length=100)


class NameRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=100)


class StatusRequest(BaseModel):
    status: str = Field(pattern=r"^(active|suspended)$")


class SettingsRequest(BaseModel):
    self_approval: str = Field(pattern=r"^(allowed|blocked)$")


class MemberRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    role: str = Field(pattern=ROLE)


class MappingRequest(BaseModel):
    group: str = Field(min_length=1, max_length=256)
    role: str = Field(pattern=ROLE)
    issuer: str | None = Field(default=None, max_length=512)


def _page(limit: int, offset: int) -> tuple[int, int]:
    return max(1, min(int(limit), 100)), max(0, int(offset))


def install_access_admin(app: FastAPI, runtime: AccessRuntime) -> None:
    def ready(request: Request):
        if runtime.store is None or runtime.admin is None:
            raise HTTPException(404, "access control is not available on this profile")
        ctx = getattr(request.state, "access", None)
        if ctx is None:
            raise NotSignedIn("sign in to manage access")
        return ctx

    def org_resource(org_id: str) -> Resource:
        return runtime.store.require_org(org_id).as_resource()

    def issuer_default() -> str:
        provider = runtime.provider
        if provider is not None and getattr(provider, "key", "") == "oidc":
            return provider.settings.issuer
        if runtime.seed_issuer:
            return runtime.seed_issuer
        raise AccessError("name the identity provider (issuer) the group comes from")

    @app.get("/api/access/roles")
    def roles(request: Request):
        ready(request)
        return {"roles": [{"name": r.name, "scope": r.scope.value, "description": r.description,
                           "permissions": sorted(r.permissions), "own_permissions": sorted(r.own_permissions)}
                          for r in runtime.catalog.roles.values()]}

    @app.get("/api/access/orgs")
    def orgs(request: Request, limit: int = 10, offset: int = 0):
        ctx = ready(request)
        limit, offset = _page(limit, offset)
        visible = None if ctx.platform_roles else [o.org_id for o in ctx.orgs]
        found, total = runtime.store.list_orgs(limit, offset, visible)
        return {"orgs": [o.as_dict() for o in found], "total": total}

    @app.post("/api/access/orgs")
    def create_org(body: OrgRequest, request: Request):
        ctx = ready(request)
        return runtime.admin.create_org(ctx.principal, body.org_id, body.name).as_dict()

    @app.post("/api/access/orgs/{org_id}/name")
    def org_name(org_id: str, body: NameRequest, request: Request):
        ctx = ready(request)
        try:
            return runtime.admin.rename_org(ctx.principal, org_id, body.name).as_dict()
        except (OrgNameTaken, OrgNameInvalid, DefaultOrgLocked) as exc:          # KPI: Organization renames refused
            LOG.info("org_rename_refused", extra={"reason": type(exc).__name__, "org_id": org_id})
            raise

    @app.post("/api/access/orgs/{org_id}/status")
    def org_status(org_id: str, body: StatusRequest, request: Request):
        ctx = ready(request)
        runtime.admin.set_org_status(ctx.principal, org_id, body.status)
        return runtime.store.require_org(org_id).as_dict()

    @app.post("/api/access/orgs/{org_id}/settings")
    def org_settings(org_id: str, body: SettingsRequest, request: Request):
        ctx = ready(request)
        runtime.admin.set_org_self_approval(ctx.principal, org_id, body.self_approval)
        return runtime.store.require_org(org_id).as_dict()

    @app.get("/api/access/orgs/{org_id}/members")
    def members(org_id: str, request: Request, limit: int = 10, offset: int = 0):
        ctx = ready(request)
        runtime.authorizer.require(ctx.principal, "org.view", org_resource(org_id))
        limit, offset = _page(limit, offset)
        rows, total = runtime.store.members(org_id, limit, offset)
        return {"members": [_member(r) for r in rows], "total": total}

    @app.post("/api/access/orgs/{org_id}/members")
    def grant(org_id: str, body: MemberRequest, request: Request):
        ctx = ready(request)
        runtime.authorizer.require(ctx.principal, "org.member.manage", org_resource(org_id))
        people = [p for p in runtime.store.find_by_email(body.email.strip()) if p.active]
        if len(people) != 1:
            raise BindingChangeRefused("unknown_person", "this person has not signed in yet (or is disabled); "
                                                         "they appear here after their first sign-in")
        binding = runtime.admin.grant(ctx.principal, people[0].principal_id, body.role, Scope.org(org_id))
        return {"binding_id": binding.binding_id, "principal_id": binding.principal_id, "role": binding.role}

    @app.get("/api/access/bindings/{binding_id}/impact")
    def binding_impact(binding_id: str, request: Request):
        """What revoking this role changes: whether the person keeps another role here, and the prompts they own."""
        ctx = ready(request)
        try:
            binding = runtime.admin.revocable(ctx.principal, binding_id)
        except BindingChangeRefused as exc:
            if exc.rule not in ("last_admin", "self_change"):
                raise
            return Impact([exc.reason], ["give another person the administrator role first"] if exc.rule == "last_admin" else []).as_dict()
        found, store, org_id = Impact(), runtime.store, binding.scope.id
        now = store.clock()
        others = [b.role.replace("_", " ") for b in store.bindings_for(binding.principal_id)
                  if b.binding_id != binding_id and b.scope == binding.scope and b.effective(now)]
        if others:
            found.effects.append(f"They keep the role {named(sorted(others))} in this organization.")
            return found.as_dict()
        found.effects.append("They can no longer open this organization. Prompts shared with them here are no longer visible to them.")
        owned = sorted(name.rsplit(".", 1)[-1] for name, (org, owner) in store.resource_map("prompt").items()
                       if (org, owner) == (org_id, binding.principal_id))
        if owned:
            found.effects.append(f"They own {count(len(owned), 'prompt')}: {named(owned)}. Only administrators can manage "
                                 f"{'it' if len(owned) == 1 else 'them'} until Share gives {'it' if len(owned) == 1 else 'them'} another owner.")
        return found.as_dict()

    @app.get("/api/access/orgs/{org_id}/impact")
    def org_impact(org_id: str, request: Request):
        """What suspending the organization changes."""
        ctx = ready(request)
        runtime.authorizer.require(ctx.principal, "org.manage", org_resource(org_id))
        people = runtime.store.members(org_id, 1, 0)[1]
        return Impact(effects=[f"{count(people, 'role')} in it stop{'s' if people == 1 else ''} working at once, until you reactivate it."]
                      if people else []).as_dict()

    @app.delete("/api/access/bindings/{binding_id}")
    def revoke(binding_id: str, request: Request):
        ctx = ready(request)
        runtime.admin.revoke(ctx.principal, binding_id)
        return {"revoked": binding_id}

    @app.get("/api/access/orgs/{org_id}/mappings")
    def mappings(org_id: str, request: Request):
        ctx = ready(request)
        runtime.authorizer.require(ctx.principal, "org.view", org_resource(org_id))
        return {"mappings": [{"mapping_id": m.mapping_id, "issuer": m.issuer, "group": m.idp_group, "role": m.role}
                             for m in runtime.store.mappings_for_org(org_id)]}

    @app.post("/api/access/orgs/{org_id}/mappings")
    def add_mapping(org_id: str, body: MappingRequest, request: Request):
        ctx = ready(request)
        mapping = runtime.admin.add_mapping(ctx.principal, body.issuer or issuer_default(), body.group, org_id, body.role)
        return {"mapping_id": mapping.mapping_id, "group": mapping.idp_group, "role": mapping.role}

    @app.delete("/api/access/orgs/{org_id}/mappings/{mapping_id}")
    def remove_mapping(org_id: str, mapping_id: str, request: Request):
        ctx = ready(request)
        runtime.admin.remove_mapping(ctx.principal, mapping_id, org_id)
        return {"removed": mapping_id}

    @app.get("/api/access/audit")
    def audit(request: Request, limit: int = 10, offset: int = 0, org_id: str | None = Query(default=None, pattern=ORG_ID)):
        ctx = ready(request)
        limit, offset = _page(limit, offset)
        if ctx.platform_roles:
            runtime.authorizer.require(ctx.principal, "access.audit.view", Resource.platform())
            scope = [org_id] if org_id else None
        else:
            target = org_id or ctx.org_id
            runtime.authorizer.require(ctx.principal, "access.audit.view", org_resource(target))
            scope = [target]
        rows, total = runtime.store.audit(limit, offset, scope)
        return {"events": [_event(r) for r in rows], "total": total}


def _member(row: dict) -> dict:
    keep = ("binding_id", "principal_id", "role", "source", "expires_at", "email", "display_name", "kind",
            "principal_status")
    return {k: (str(row[k]) if k == "expires_at" and row.get(k) is not None else row.get(k)) for k in keep}


def _event(row: dict) -> dict:
    keep = ("event_id", "occurred_at", "actor_principal_id", "action", "org_id", "target_type", "target_id",
            "outcome", "reason")
    return {k: (str(row[k]) if k == "occurred_at" and row.get(k) is not None else row.get(k)) for k in keep}
