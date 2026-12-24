"""Settings every organization shares (models, the gateway's connection; ADR-041, ADR-042).

A change here reaches all organizations, so the permission counts in Platform Team only: superadmins and the organization
admins of Platform Team pass, another organization's admin does not, whatever organization is active.
"""

from __future__ import annotations

from fastapi import HTTPException, Request

from ..access.model import DEFAULT_ORG_ID, AccessMode, Resource
from ..access.runtime import AccessRuntime


def _resource(runtime: AccessRuntime) -> Resource:
    org = runtime.store.get_org(DEFAULT_ORG_ID) if runtime.store is not None else None
    return Resource.org(DEFAULT_ORG_ID, org.active if org else True)


def allowed_for_all(request: Request, permission: str) -> bool:
    """Whether to offer it. As everywhere, only enforced access hides anything."""
    runtime: AccessRuntime | None = getattr(request.state, "access_runtime", None)
    if runtime is None or runtime.mode is not AccessMode.ENFORCE:
        return True
    ctx = getattr(request.state, "access", None)
    return ctx is not None and runtime.authorizer.allows(ctx.principal, permission, _resource(runtime))


def holds_for_all(request: Request, permission: str) -> bool:
    """Whether the person really holds it, in ``audit`` as in ``enforce``: for what a permission *grants* rather than
    what it shows (a file's approvals are recorded only for the model council, MM9). With access control off, there is
    nobody to tell apart and everyone does."""
    runtime: AccessRuntime | None = getattr(request.state, "access_runtime", None)
    if runtime is None or runtime.mode is AccessMode.OFF:
        return True
    ctx = getattr(request.state, "access", None)
    return ctx is not None and runtime.authorizer.allows(ctx.principal, permission, _resource(runtime))


def require_for_all(request: Request, permission: str) -> None:
    runtime: AccessRuntime | None = getattr(request.state, "access_runtime", None)
    ctx = getattr(request.state, "access", None)
    if runtime is None:
        raise HTTPException(503, "access control is not ready")
    if ctx is not None or runtime.mode is AccessMode.ENFORCE:
        runtime.authorizer.require(ctx.principal if ctx else None, permission, _resource(runtime))


def record_for_all(request: Request, permission: str, kind: str, name: str, change: str) -> None:
    """The change in the access audit."""
    runtime: AccessRuntime | None = getattr(request.state, "access_runtime", None)
    ctx = getattr(request.state, "access", None)
    if runtime is not None and runtime.store is not None and runtime.mode is not AccessMode.OFF:
        runtime.store.record_event(
            permission, ctx.principal.principal_id if ctx else None, DEFAULT_ORG_ID, kind, name, "allow", change
        )
