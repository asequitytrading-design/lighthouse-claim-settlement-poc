"""Separation of duties on prompt versions, for the API and the CLI (ADR-028 rule 2, item AC8).

The author of a version is recorded at registration as the registry tag ``lighthouse_author_principal``
(the signed-in principal). Approving or publishing a version is checked against a resource whose
``author_ids`` hold that author: the engine refuses the author (``separation_of_duties``) whatever their
role, and an org admin or reviewer of the prompt's organization may approve anyone else's version.
Rejecting is not a separation-of-duties action (an author may withdraw their own version).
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


def version_resource(name: str, version: str, tags: Mapping[str, str] | None, org_id: str | None = None,
                     owner_id: str | None = None, org_active: bool = True) -> Resource:
    return Resource("prompt_version", f"{name}/{version}", org_id=org_id or DEFAULT_ORG_ID, owner_id=owner_id,
                    author_ids=authors_of(tags), org_active=org_active)


def permission_for(decision: str, publish: bool = False) -> str:
    if decision in ("rejected", "reject"):
        return "prompt.version.reject"
    return "prompt.version.approve"


def require_decision(authorizer: Authorizer, principal: Principal | None, decision: str, resource: Resource,
                     publish: bool = False) -> list[Decision]:
    """Approve (and publish when asked) or reject, refusing the version's author."""
    done = [authorizer.require(principal, permission_for(decision), resource)]
    if publish and decision not in ("rejected", "reject"):
        done.append(authorizer.require(principal, "prompt.version.publish", resource))
    return done
