"""Value types of the access-control layer (ADR-028, docs/spec-access-control.md).

Plain frozen dataclasses with no I/O: the policy engine decides from these alone, so it can be
tested table-driven and replaced (OPA, Cedar) behind the same port.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum

DEFAULT_ORG_ID = "agenticplatform"      # AC-D9: everything that exists today belongs to it
DEFAULT_ORG_NAME = "Platform Team"


# How far one person's access to a prompt goes (access/sharing.py, ADR-043)
FULL, EDIT, VIEW, OUTSIDE, NO_ACCESS = "full", "edit", "view", "outside", "none"


class ScopeType(str, Enum):
    PLATFORM = "platform"
    ORG = "org"
    RESOURCE = "resource"


class PrincipalKind(str, Enum):
    USER = "user"
    SERVICE = "service"


class AccessMode(str, Enum):
    """``off``: no checks; ``audit``: evaluate and log what would be denied; ``enforce``: deny."""
    OFF = "off"
    AUDIT = "audit"
    ENFORCE = "enforce"


@dataclass(frozen=True)
class Scope:
    type: ScopeType
    id: str | None = None          # org_id, or "<resource_type>:<resource_id>"; None for platform

    @classmethod
    def platform(cls) -> "Scope":
        return cls(ScopeType.PLATFORM)

    @classmethod
    def org(cls, org_id: str) -> "Scope":
        return cls(ScopeType.ORG, org_id)

    @classmethod
    def resource(cls, resource_type: str, resource_id: str) -> "Scope":
        return cls(ScopeType.RESOURCE, f"{resource_type}:{resource_id}")


@dataclass(frozen=True)
class Principal:
    """Who acts: a signed-in person or a service identity (agent, job, CI)."""
    principal_id: str
    kind: PrincipalKind = PrincipalKind.USER
    email: str | None = None
    display_name: str | None = None
    active: bool = True
    status: str = "active"                 # active | invited (added, not signed in yet) | suspended (UM2)
    home_org_id: str | None = None         # the one organization the person belongs to (UM-D1)
    last_sign_in_at: datetime | None = None


@dataclass(frozen=True)
class Binding:
    """A role held at a scope. Org-scope roles in an org; resource scope shares one resource."""
    principal_id: str
    role: str
    scope: Scope
    binding_id: str | None = None
    source: str = "manual"                 # manual | idp_group | bootstrap
    expires_at: datetime | None = None
    revoked_at: datetime | None = None

    def effective(self, now: datetime) -> bool:
        if self.revoked_at is not None and self.revoked_at <= now:
            return False
        return self.expires_at is None or self.expires_at > now


@dataclass(frozen=True)
class Resource:
    """What is acted on. ``org_id`` None means a platform-level action (create an organization).

    ``author_ids`` are the principals whose work this is (the version's author, the last editor of
    the dataset version an evaluation used): they approve or publish it only when ``self_approval``
    is set, i.e. their organization allows self-approval (AC-D11, ADR-029).
    """
    type: str
    id: str | None = None
    org_id: str | None = None
    owner_id: str | None = None
    author_ids: frozenset[str] = field(default_factory=frozenset)
    org_active: bool = True
    self_approval: bool = False
    level: str | None = None               # prompts: how far this person's access goes; None: not a prompt

    def self_approved_by(self, principal_id: str | None) -> bool:
        """True when ``principal_id`` is an author of this work (an approval would be a self-approval)."""
        return bool(principal_id) and principal_id in self.author_ids

    @classmethod
    def platform(cls) -> "Resource":
        return cls(type="platform")

    @classmethod
    def org(cls, org_id: str, active: bool = True) -> "Resource":
        return cls(type="org", id=org_id, org_id=org_id, org_active=active)


@dataclass(frozen=True)
class Share:
    """A prompt shared with a person, or with everyone in its organization (ADR-043)."""
    share_id: str
    resource_type: str
    resource_name: str
    org_id: str                            # the prompt's organization
    grantee_type: str                      # person | org
    grantee_id: str
    access: str                            # view | edit
    outside: bool = False                  # with a person outside the organization: view only
    shared_by: str | None = None
    shared_at: datetime | None = None


@dataclass(frozen=True)
class Decision:
    """The outcome of one check. ``rule`` names why (a stable, log-safe label)."""
    allowed: bool
    permission: str
    rule: str
    reason: str
    principal_id: str | None = None
    org_id: str | None = None
    enforced: bool = True                  # False: audit mode let a denied check through

    def __bool__(self) -> bool:
        return self.allowed


def utcnow() -> datetime:
    return datetime.now(timezone.utc)
