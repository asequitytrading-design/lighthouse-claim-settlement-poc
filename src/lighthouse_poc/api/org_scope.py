"""Organization scope of lists and new resources (ADR-028, item AC5).

With ``access.mode: enforce`` a list shows only what belongs to the active organization: prompts,
datasets and use cases by their ``org_resource`` row (unassigned ones belong to Platform Team),
evaluation runs and review entries by their prompt. Prompts are narrower (ADR-043): a person sees the
ones they own or that are shared with them; org admins, reviewers and platform roles see all. Creating a prompt or dataset assigns it to the
active organization with the creator as owner. In ``off`` and ``audit`` nothing is filtered (audit
never changes what people see).
"""

from __future__ import annotations

from typing import Any, Callable, Iterable

from ..access.model import DEFAULT_ORG_ID, EDIT, FULL, NO_ACCESS, OUTSIDE, AccessMode
from ..access.sharing import PromptAccess, ResourceNames, short  # noqa: F401  (short: used by the route modules)
from ..logging_config import get_logger

LOG = get_logger("lighthouse_poc.api.org_scope")


class OrgScope:
    """What one request may list: names of a resource type that belong to ``org_id``, and of those prompts
    the ones the person may see (``prompts``; None: the organization's, whoever asks)."""

    def __init__(self, store, org_id: str, prompts: PromptAccess | None = None):
        self.store, self.org_id, self.prompts = store, org_id, prompts
        self._maps: dict[str, ResourceNames] = {}

    def _map(self, resource_type: str) -> ResourceNames:
        if resource_type not in self._maps:
            self._maps[resource_type] = resource_names(self.store, resource_type)
        return self._maps[resource_type]

    def owns(self, resource_type: str, name: str | None) -> bool:
        return self._map(resource_type).get(name or "")[0] == self.org_id

    def sees_prompt(self, name: str | None) -> bool:
        """A prompt of the active organization the person may see, with what is recorded about it (runs, reviews)."""
        return self.owns("prompt", name) and (
            self.prompts is None or self.prompts.level(name or "") not in (NO_ACCESS, OUTSIDE)
        )

    def works_on_prompt(self, name: str | None) -> bool:
        """Theirs, shared as "can edit", or every prompt: what starting an evaluation of it needs."""
        return self.owns("prompt", name) and (self.prompts is None or self.prompts.level(name or "") in (FULL, EDIT))

    def opens_prompt(self, name: str | None) -> bool:
        """``sees_prompt``, or shared with the person from another organization."""
        return self.sees_prompt(name) or (self.prompts is not None and self.prompts.level(name or "") == OUTSIDE)

    def keep(self, resource_type: str, items: Iterable[dict], key: str | Callable[[dict], Any] = "name") -> list[dict]:
        pick = key if callable(key) else (lambda item: item.get(key))
        keeps = self.sees_prompt if resource_type == "prompt" else (lambda name: self.owns(resource_type, name))
        return [i for i in items if keeps(pick(i))]


def resource_names(store, resource_type: str) -> ResourceNames:
    return ResourceNames(store.resource_map(resource_type))


def prompt_access(request) -> PromptAccess | None:
    """What the signed-in person may do with prompts; None without a person or a store (nothing is restricted)."""
    runtime = getattr(request.state, "access_runtime", None)
    ctx = getattr(request.state, "access", None)
    if runtime is None or runtime.store is None or ctx is None or runtime.mode is AccessMode.OFF:
        return None
    return PromptAccess(runtime.store, runtime.authorizer, ctx.principal)


def locate(store, resource_type: str, name: str) -> tuple[str, str | None]:
    """(org_id, owner) of a named resource; unassigned ones belong to Platform Team."""
    return resource_names(store, resource_type).get(name)


def scope_of(request) -> OrgScope | None:
    """The request's scope when lists must be filtered (enforce, signed in), else None."""
    runtime = getattr(request.state, "access_runtime", None)
    ctx = getattr(request.state, "access", None)
    if runtime is None or runtime.mode is not AccessMode.ENFORCE or ctx is None or runtime.store is None:
        return None
    return OrgScope(runtime.store, ctx.org_id or DEFAULT_ORG_ID, prompt_access(request))


Owns = Callable[[str], bool] | None


def dataset_owner(request) -> Owns:
    """Which datasets' saved records this request may read, by name (X-126); None: nothing is filtered."""
    scope = scope_of(request)
    return None if scope is None else lambda name: scope.owns("dataset", name)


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
        stored = resource_names(runtime.store, resource_type).key(name)
        if stored is not None:
            if new:  # the name of a deleted prompt, used again
                for old in runtime.store.shares_of(resource_type, stored):  # shared by its former owner
                    runtime.store.revoke_share(old.share_id, ctx.principal.principal_id)
                runtime.store.reown_resource(
                    resource_type, stored, ctx.org_id or DEFAULT_ORG_ID, ctx.principal.principal_id
                )
            return  # exists (a new version, not a new resource)
        runtime.store.assign_resource(resource_type, name, ctx.org_id or DEFAULT_ORG_ID, ctx.principal.principal_id)
    except Exception as exc:  # the resource was created; ownership can be fixed
        LOG.warning(
            "org_resource_claim_failed",
            extra={"error_type": type(exc).__name__, "org_id": ctx.org_id, "principal_id": ctx.principal.principal_id},
        )
