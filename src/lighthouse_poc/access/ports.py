"""The access store's ports (X-97): one per concern, so a user of the store can ask for the part it needs.

``AccessStore`` (SQL) and ``MemoryAccessStore`` (dev sign-in, offline tests) keep all of them, and one contract test
(``tests/test_access_store_contract.py``) runs the same cases against both.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Callable, Protocol, Sequence

from .model import AccessMode, Binding, Decision, Principal, PrincipalKind, Resource, Scope, Share
from .people import ACTIVE

if TYPE_CHECKING:
    from .store import GroupMapping, Organization, ResolvedSession, SessionRecord


class OrgStore(Protocol):
    """Organizations."""

    def get_org(self, org_id: str) -> Organization | None: ...

    def require_org(self, org_id: str) -> Organization: ...

    def list_orgs(
        self, limit: int = 10, offset: int = 0, org_ids: Sequence[str] | None = None, count: bool = True
    ) -> tuple[list[Organization], int]: ...

    def create_org(self, slug: str, name: str, created_by: str) -> Organization: ...

    def rename_org(self, org_id: str, name: str) -> None:
        """The display name only; the ID and slug never change. Names are unique in any case or spacing (UM-D4)."""

    def set_org_status(self, org_id: str, status: str) -> None: ...

    def set_org_self_approval(self, org_id: str, value: str) -> None: ...


class PeopleStore(Protocol):
    """People and service principals, with the identities they sign in with."""

    def get_principal(self, principal_id: str) -> Principal | None: ...

    def find_by_email(self, email: str) -> list[Principal]: ...

    def find_by_identity(self, issuer: str, subject: str) -> Principal | None: ...

    def find_by_email_key(self, key: str | None) -> list[Principal]:
        """People whose address compares equal (UM-D3)."""

    def create_principal(
        self,
        kind: PrincipalKind = PrincipalKind.USER,
        email: str | None = None,
        display_name: str | None = None,
        home_org_id: str | None = None,
        owner_principal_id: str | None = None,
        status: str = ACTIVE,
        email_key: str | None = None,
    ) -> Principal: ...

    def email_key_free(self, key: str | None, except_principal: str | None = None) -> bool: ...

    def link_identity(self, issuer: str, subject: str, principal_id: str, provider: str) -> None: ...

    def record_sign_in(self, principal: Principal, issuer: str, subject: str) -> None: ...

    def set_principal_active(self, principal_id: str, active: bool) -> None: ...

    def set_principal_status(self, principal_id: str, status: str) -> None:
        """active | invited | suspended; suspending ends the person's sessions at once."""

    def activate_invited(self, principal_id: str) -> None: ...

    def update_person(
        self, principal_id: str, display_name: str, email: str | None = None, email_key: str | None = None
    ) -> None: ...

    def set_home_org(self, principal_id: str, org_id: str) -> None: ...

    def move_home_org(self, principal_id: str, from_org_id: str | None, to_org_id: str) -> bool: ...

    def delete_principal(self, principal_id: str) -> None:
        """Only for a person who never signed in: their bindings are revoked first, so the history stays."""

    def people(
        self, org_id: str, limit: int = 10, offset: int = 0, q: str | None = None, status: str | None = None
    ) -> tuple[list[tuple[Principal, list[Binding]]], int]:
        """People of one organization with their bindings, one row per person (search and status before paging)."""

    def people_by_status(self, org_id: str) -> dict[str, int]: ...

    def people_page(
        self, org_id: str, limit: int = 10, offset: int = 0, q: str | None = None, status: str | None = None
    ) -> tuple[list[tuple[Principal, list[Binding]]], int, dict[str, int]]: ...

    def platform_people(
        self, limit: int = 10, offset: int = 0, q: str | None = None
    ) -> tuple[list[tuple[Principal, list[Binding]]], int]: ...


class BindingStore(Protocol):
    """Who holds which role where, and the group mappings that give roles at sign-in."""

    def bindings_for(self, principal_id: str) -> Sequence[Binding]:
        """``BindingSource``: unrevoked bindings (the engine applies expiry with its clock)."""

    def bindings_in_scope(self, scope: Scope) -> list[Binding]: ...

    def has_active_org_admin(self, org_id: str, role: str) -> bool: ...

    def get_binding(self, binding_id: str) -> Binding | None: ...

    def add_binding(
        self,
        principal_id: str,
        role: str,
        scope: Scope,
        granted_by: str,
        source: str = "manual",
        expires_at: datetime | None = None,
    ) -> Binding: ...

    def revoke_binding(self, binding_id: str, revoked_by: str) -> None: ...

    def members(self, org_id: str, limit: int = 10, offset: int = 0) -> tuple[list[dict], int]: ...

    def org_ids_of(self, principal_id: str) -> list[str]: ...

    def mappings_for_groups(self, issuer: str, groups: Sequence[str]) -> list[GroupMapping]: ...

    def mappings_for_org(self, org_id: str | None) -> list[GroupMapping]: ...

    def add_mapping(
        self, issuer: str, idp_group: str, org_id: str | None, role: str, created_by: str
    ) -> GroupMapping: ...

    def remove_mapping(self, mapping_id: str) -> None: ...


class SessionStore(Protocol):
    """Server-side sessions."""

    clock: Callable[[], datetime]

    def create_session(
        self, session_hash: str, principal_id: str, active_org_id: str | None, provider: str, expires_at: datetime
    ) -> SessionRecord: ...

    def get_session(self, session_hash: str) -> SessionRecord | None: ...

    def resolve_session(self, session_hash: str) -> ResolvedSession | None: ...

    def touch_session(
        self, session_hash: str, active_org_id: str | None = None, only_if_older_than: datetime | None = None
    ) -> None: ...

    def revoke_session(self, session_hash: str) -> None: ...

    def end_sessions(self, principal_id: str) -> None:
        """End every open session of the person (a move, UM4): their next sign-in starts afresh."""

    def open_sessions(self, principal_id: str) -> int: ...


class ResourceStore(Protocol):
    """Which organization and owner a resource has, and who it is shared with."""

    def resource_org(self, resource_type: str, resource_name: str) -> tuple[str, str | None]:
        """(org_id, owner) of a prompt, dataset or scorer; unassigned ones belong to Platform Team."""

    def assign_resource(
        self, resource_type: str, resource_name: str, org_id: str, owner_principal_id: str | None = None
    ) -> None: ...

    def reown_resource(
        self, resource_type: str, resource_name: str, org_id: str, owner_principal_id: str | None
    ) -> None:
        """Assign a resource to a new owner, whoever had it before (a prompt created again under a deleted name)."""

    def move_resource(self, resource_type: str, resource_name: str, org_id: str) -> None:
        """Assign a resource, or move it to another organization (US2: experiments)."""

    def retire_resource(self, resource_type: str, resource_name: str, actor: str | None) -> None: ...

    def resource_status(self, resource_type: str, resource_name: str) -> dict | None:
        """status, retired_at, retired_by of the current row, None when the resource has no row."""

    def resource_map(self, resource_type: str) -> dict[str, tuple[str, str | None]]:
        """name -> (org_id, owner) of every assigned resource of a type (unlisted: Platform Team)."""

    def resources_of(self, resource_type: str, org_ids: Sequence[str]) -> list[str]: ...

    def shares_for(self, resource_type: str, principal_id: str, org_ids: Sequence[str]) -> list[Share]:
        """Shares in force with this person, or with everyone in one of their organizations."""

    def shares_of(self, resource_type: str, resource_name: str) -> list[Share]: ...

    def add_share(
        self,
        resource_type: str,
        resource_name: str,
        org_id: str,
        grantee_type: str,
        grantee_id: str,
        access: str,
        outside: bool,
        shared_by: str,
    ) -> Share: ...

    def revoke_share(self, share_id: str, revoked_by: str) -> None: ...


class AuditStore(Protocol):
    """The access audit (also the authorizer's ``AuditSink``)."""

    def record(self, decision: Decision, resource: Resource, mode: AccessMode) -> None:
        """``AuditSink``: one decision. A failing audit write is logged, never hides the decision."""

    def record_event(
        self,
        action: str,
        actor_principal_id: str | None,
        org_id: str | None,
        target_type: str | None,
        target_id: str | None,
        outcome: str,
        reason: str | None = None,
        request_id: str | None = None,
    ) -> None: ...

    def audit(
        self, limit: int = 10, offset: int = 0, org_ids: Sequence[str] | None = None
    ) -> tuple[list[dict], int]: ...

    def audit_of_request(self, request_id: str, action: str) -> list[dict]: ...


class AccessStorePort(OrgStore, PeopleStore, BindingStore, SessionStore, ResourceStore, AuditStore, Protocol):
    """Every port: what the access runtime is built with."""

    clock: Callable[[], datetime]
    new_id: Callable[[], str]
