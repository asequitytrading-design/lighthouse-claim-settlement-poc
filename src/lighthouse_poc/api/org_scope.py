"""Organization scope of lists and new resources (ADR-028, item AC5).

With ``access.mode: enforce`` a list shows only what belongs to the active organization: prompts,
datasets and use cases by their ``org_resource`` row (unassigned ones belong to AgenticPlatform),
evaluation runs and review entries by their prompt. Creating a prompt or dataset assigns it to the
active organization with the creator as owner. In ``off`` and ``audit`` nothing is filtered (audit
never changes what people see).
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Iterable

from ..access.model import DEFAULT_ORG_ID, AccessMode

LOG = logging.getLogger("lighthouse_poc.api.org_scope")


def short(name: str) -> str:
    return str(name or "").split(".")[-1]


class OrgScope:
    """What one request may list: names of a resource type that belong to ``org_id``."""

    def __init__(self, store, org_id: str):
        self.store, self.org_id = store, org_id
        self._maps: dict[str, dict[str, tuple[str, str | None]]] = {}

    def _map(self, resource_type: str) -> dict[str, tuple[str, str | None]]:
        if resource_type not in self._maps:
            self._maps[resource_type] = short_map(self.store, resource_type)
        return self._maps[resource_type]

    def owns(self, resource_type: str, name: str | None) -> bool:
        return self._map(resource_type).get(short(name or ""), (DEFAULT_ORG_ID, None))[0] == self.org_id

    def keep(self, resource_type: str, items: Iterable[dict], key: str | Callable[[dict], Any] = "name") -> list[dict]:
        pick = key if callable(key) else (lambda item: item.get(key))
        return [i for i in items if self.owns(resource_type, pick(i))]


def short_map(store, resource_type: str) -> dict[str, tuple[str, str | None]]:
    return {short(k): v for k, v in store.resource_map(resource_type).items()}


def locate(store, resource_type: str, name: str) -> tuple[str, str | None]:
    """(org_id, owner) of a named resource; unassigned ones belong to AgenticPlatform."""
    return short_map(store, resource_type).get(short(name), (DEFAULT_ORG_ID, None))


def scope_of(request) -> OrgScope | None:
    """The request's scope when lists must be filtered (enforce, signed in), else None."""
    runtime = getattr(request.state, "access_runtime", None)
    ctx = getattr(request.state, "access", None)
    if runtime is None or runtime.mode is not AccessMode.ENFORCE or ctx is None or runtime.store is None:
        return None
    return OrgScope(runtime.store, ctx.org_id or DEFAULT_ORG_ID)


def usage_org(request, requested: str | None = None) -> str | None:
    """The organization a usage or cost view shows. Enforced: an org member sees the active org only;
    platform roles (superadmin, auditor) see every org or the one they ask for. Otherwise: as asked."""
    runtime = getattr(request.state, "access_runtime", None)
    ctx = getattr(request.state, "access", None)
    if runtime is None or ctx is None or runtime.mode is not AccessMode.ENFORCE or ctx.platform_roles:
        return requested or None
    return ctx.org_id or DEFAULT_ORG_ID


def claim(request, resource_type: str, name: str | None, new: bool = False) -> None:
    """Assign a newly created prompt or dataset to the active organization, owned by its creator.
    Runs whenever someone is signed in (also in audit), so ownership is right before enforce. ``new``: the
    resource did not exist before, so a row left by a deleted one of the same name goes to the new creator."""
    runtime = getattr(request.state, "access_runtime", None)
    ctx = getattr(request.state, "access", None)
    if runtime is None or runtime.store is None or ctx is None or not name:
        return
    try:
        if short(name) in short_map(runtime.store, resource_type):
            if new:                                          # the name of a deleted prompt, used again
                stored = next(k for k in runtime.store.resource_map(resource_type) if short(k) == short(name))
                runtime.store.reown_resource(resource_type, stored, ctx.org_id or DEFAULT_ORG_ID, ctx.principal.principal_id)
            return                                           # exists (a new version, not a new resource)
        runtime.store.assign_resource(resource_type, name, ctx.org_id or DEFAULT_ORG_ID, ctx.principal.principal_id)
    except Exception as exc:                                 # the resource was created; ownership can be fixed
        LOG.warning("org_resource_claim_failed", extra={"error_type": type(exc).__name__,
                                                        "org_id": ctx.org_id, "principal_id": ctx.principal.principal_id})
