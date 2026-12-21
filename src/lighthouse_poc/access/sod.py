"""Separation of duties on prompt versions, for the API and the CLI (ADR-028 rule 2, AC8; ADR-029, AC13).

The author of a version is recorded at registration as the registry tag ``lighthouse_author_principal``
(the signed-in principal). Approving or publishing a version is checked against a resource whose
``author_ids`` hold that author. Where the prompt's organization blocks self-approval
(``organization.self_approval = 'blocked'``) the engine refuses the author (``separation_of_duties``)
whatever their role; where it allows it (the default) the author may approve, and the decision is
recorded as self-approved. A developer, reviewer or org admin of the organization approves anyone
else's version. Rejecting is not a separation-of-duties action (an author may withdraw their own version).
"""

from __future__ import annotations

from typing import Mapping

from .authorizer import Authorizer
from .model import DEFAULT_ORG_ID, Decision, Principal, Resource

AUTHOR_TAG = "lighthouse_author_principal"


def author_tags(principal_id: str | None) -> dict[str, str]:
    return {AUTHOR_TAG: principal_id} if principal_id else {}


def authors_of(tags: Mapping[str, str] | None) -> frozenset[str]:
    author = (tags or {}).get(AUTHOR_TAG)
    return frozenset({author}) if author else frozenset()


def version_resource(
    name: str,
    version: str,
    tags: Mapping[str, str] | None,
    org_id: str | None = None,
    owner_id: str | None = None,
    org_active: bool = True,
    self_approval: bool = False,
    level: str | None = None,
) -> Resource:
    return Resource(
        "prompt_version",
        f"{name}/{version}",
        org_id=org_id or DEFAULT_ORG_ID,
        owner_id=owner_id,
        author_ids=authors_of(tags),
        org_active=org_active,
        self_approval=self_approval,
        level=level,
    )


def org_policy(store, org_id: str | None) -> tuple[bool, bool]:
    """(active, allows self-approval) of the organization; an unknown org counts as active, allowed."""
    org = store.get_org(org_id or DEFAULT_ORG_ID) if store is not None else None
    return (org.active, org.allows_self_approval) if org is not None else (True, True)


def store_version_resource(
    store,
    name: str,
    version: str,
    tags: Mapping[str, str] | None,
    org_id: str | None,
    owner_id: str | None,
    level: str | None = None,
) -> Resource:
    """``version_resource`` with the organization's status and self-approval setting from the store."""
    active, allowed = org_policy(store, org_id)
    return version_resource(
        name, version, tags, org_id, owner_id, org_active=active, self_approval=allowed, level=level
    )


def decision_principals(resource: Resource, reviewer_id: str, decision: str) -> dict:
    """Org, author and reviewer principal IDs for the release decision, and whether it is a self-approval."""
    approving = decision not in ("rejected", "reject")
    return {
        "org_id": resource.org_id,
        "author_principal_id": next(iter(resource.author_ids), None),
        "reviewer_principal_id": reviewer_id,
        "self_approved": approving and resource.self_approved_by(reviewer_id),
    }


def permission_for(decision: str, publish: bool = False) -> str:
    if decision in ("rejected", "reject"):
        return "prompt.version.reject"
    return "prompt.version.approve"


def require_decision(
    authorizer: Authorizer, principal: Principal | None, decision: str, resource: Resource, publish: bool = False
) -> list[Decision]:
    """Approve (and publish when asked) or reject; the engine refuses the author unless the org allows it."""
    done = [authorizer.require(principal, permission_for(decision), resource)]
    if publish and decision not in ("rejected", "reject"):
        done.append(authorizer.require(principal, "prompt.version.publish", resource))
    return done
