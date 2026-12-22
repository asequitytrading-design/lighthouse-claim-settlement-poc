"""Who may start, see and cancel jobs (spec-async-jobs QD-5): the access-control layer (ADR-028) behind one port.

A job is a resource of type ``job`` in its organization, owned by the person who asked; ``job.cancel:own`` therefore
lets a person cancel their own jobs. The worker asks the same port again before the work starts, as that person:
someone suspended, without the role any more or moved to another organization is refused there.
"""

from __future__ import annotations

from typing import Callable, Protocol

from ..access.authorizer import Authorizer
from ..access.model import Principal, Resource
from .model import Requester

VIEW, VIEW_ALL, CANCEL = "job.view", "job.view.all", "job.cancel"


class JobAccess(Protocol):
    def require(
        self, requester: Requester, permission: str, *, owner_id: str | None = None, job_id: str | None = None
    ) -> None:
        """Raise the access layer's refusal (a catalogued notice) when the person may not do this."""

    def allows(
        self, requester: Requester, permission: str, *, owner_id: str | None = None, job_id: str | None = None
    ) -> bool:
        """The same decision without raising, as enforced (audit mode lets it through and records it)."""


class OpenJobAccess:
    """Access control off (ADR-028 mode ``off``): everyone may do everything, like every other page."""

    def require(self, requester, permission, *, owner_id=None, job_id=None) -> None:
        return None

    def allows(self, requester, permission, *, owner_id=None, job_id=None) -> bool:
        return True


class AuthorizerJobAccess:
    """The access layer's decision for a requester, looked up fresh each time (a suspension counts at once)."""

    def __init__(
        self, authorizer: Authorizer, principal: Callable[[str], Principal | None], org_active: Callable[[str], bool]
    ):
        self.authorizer = authorizer
        self._principal = principal
        self._org_active = org_active

    def _check(self, requester: Requester, permission: str, owner_id: str | None, job_id: str | None):
        principal = self._principal(requester.principal_id) if requester.principal_id else None
        resource = Resource(
            type="job",
            id=job_id,
            org_id=requester.org_id,
            owner_id=owner_id,
            org_active=self._org_active(requester.org_id) if requester.org_id else True,
        )
        return principal, resource

    def require(self, requester, permission, *, owner_id=None, job_id=None) -> None:
        principal, resource = self._check(requester, permission, owner_id, job_id)
        self.authorizer.require(principal, permission, resource)

    def allows(self, requester, permission, *, owner_id=None, job_id=None) -> bool:
        principal, resource = self._check(requester, permission, owner_id, job_id)
        return self.authorizer.check(principal, permission, resource).allowed


def access_from_runtime(runtime) -> "JobAccess":
    """The job access check for a process that already built its access runtime (the API): off → everyone may;
    audit or enforce → the runtime's authorizer, with people and organizations read fresh from its store."""
    store = getattr(runtime, "store", None)
    if runtime is None or store is None or getattr(runtime.mode, "value", runtime.mode) == "off":
        return OpenJobAccess()

    def org_active(org_id: str) -> bool:
        org = store.get_org(org_id)
        return bool(org and org.active)

    return AuthorizerJobAccess(runtime.authorizer, store.get_principal, org_active)
