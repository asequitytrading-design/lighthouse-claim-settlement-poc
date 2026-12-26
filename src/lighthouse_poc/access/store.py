"""Access store: the access-control tables (revision 0010) behind the AC1 ports (ADR-028).

Implements ``BindingSource`` (bindings of a principal) and ``AuditSink`` (decisions into
``access_audit``) and keeps organizations, principals, identities, group mappings, resource owners
and sessions. SQL comes from :class:`~lighthouse_poc.platform.access_queries.AccessQueries`; this
module maps rows to the value types of :mod:`lighthouse_poc.access.model`.

Logical keys (the warehouse does not enforce them):
  principal_identity.principal_id, role_binding.principal_id, auth_session.principal_id -> principal
  role_binding.scope_id (scope org) and idp_group_mapping.org_id, org_resource.org_id -> organization
  role_binding.scope_id (scope resource) = "<resource_type>:<resource_id>"
  org_id on use_case, agent, agent_version, release_decision, eval_dataset_change, eval_run,
  model_invocation, gateway_usage -> organization (NULL = Platform Team: rows written before AC5)
"""

from __future__ import annotations

import logging
import re
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Sequence

from ..logging_config import get_logger
from ..platform.access_queries import AccessQueries
from .errors import AccessError
from .model import (
    DEFAULT_ORG_ID,
    AccessMode,
    Binding,
    Decision,
    Principal,
    PrincipalKind,
    Resource,
    Scope,
    ScopeType,
    Share,
    utcnow,
)
from .names import OrgNameTaken, org_name_key, validate_org_name
from .people import ACTIVE, SUSPENDED, EmailTaken
from .request_scope import forget_all, remember, reused

SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")
ORG_STATUSES = {"active", "suspended"}
SELF_APPROVAL = {"allowed", "blocked"}  # organization.self_approval (AC-D11, ADR-029)


class OrgNotFound(AccessError):
    """No organization with this id."""


class DuplicateOrg(AccessError):
    """An organization with this slug exists."""


@dataclass(frozen=True)
class Organization:
    org_id: str
    slug: str
    name: str
    status: str = "active"
    self_approval: str = "allowed"

    @property
    def active(self) -> bool:
        return self.status == "active"

    @property
    def allows_self_approval(self) -> bool:
        return self.self_approval != "blocked"

    def as_resource(self) -> Resource:
        return Resource.org(self.org_id, active=self.active)

    def as_dict(self) -> dict:
        return {
            "org_id": self.org_id,
            "slug": self.slug,
            "name": self.name,
            "status": self.status,
            "self_approval": self.self_approval,
        }


def _org(row: dict) -> "Organization":
    return Organization(row["org_id"], row["slug"], row["name"], row["status"], row.get("self_approval") or "allowed")


@dataclass(frozen=True)
class GroupMapping:
    mapping_id: str
    issuer: str
    idp_group: str
    org_id: str | None
    role: str

    def scope(self) -> Scope:
        return Scope.org(self.org_id) if self.org_id else Scope.platform()


@dataclass(frozen=True)
class SessionRecord:
    session_hash: str
    principal_id: str
    active_org_id: str | None
    provider: str
    issued_at: datetime
    last_seen_at: datetime
    expires_at: datetime
    revoked_at: datetime | None = None

    def valid(self, now: datetime, idle_limit=None) -> bool:
        if self.revoked_at is not None or self.expires_at <= now:
            return False
        return idle_limit is None or self.last_seen_at + idle_limit > now


def _ts(value: Any) -> datetime | None:
    if value is None or isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


def _binding(row: dict) -> Binding:
    return Binding(
        principal_id=row["principal_id"],
        role=row["role"],
        scope=Scope(ScopeType(row["scope_type"]), row.get("scope_id")),
        binding_id=row["binding_id"],
        source=row.get("source") or "manual",
        expires_at=_ts(row.get("expires_at")),
        revoked_at=_ts(row.get("revoked_at")),
    )


def _share(row: dict) -> Share:
    return Share(
        row["share_id"],
        row["resource_type"],
        row["resource_name"],
        row["org_id"],
        row["grantee_type"],
        row["grantee_id"],
        row["access"],
        str(row["outside"]).lower() in ("true", "1"),
        row.get("shared_by"),
        _ts(row.get("shared_at")),
    )


def _status(value: str | None) -> str:
    return SUSPENDED if value == "disabled" else (value or ACTIVE)  # "disabled": written before revision 0035


def _by_status(rows: list[dict]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in rows:
        key = _status(row.get("status"))
        counts[key] = counts.get(key, 0) + int(row["n"])
    return counts


def _principal(row: dict) -> Principal:
    status = _status(row.get("status"))
    return Principal(
        principal_id=row["principal_id"],
        kind=PrincipalKind(row.get("kind") or "user"),
        email=row.get("email"),
        display_name=row.get("display_name"),
        active=status == ACTIVE,
        status=status,
        home_org_id=row.get("home_org_id"),
        last_sign_in_at=_ts(row.get("last_sign_in_at")),
    )


@dataclass(frozen=True)
class ResolvedSession:
    """A session with everything the middleware needs about it, read at once (PF1, ADR-046): the session, its person,
    the person's unrevoked bindings (expiry is decided by the caller with its clock) and the organizations those
    bindings name, by ID."""

    session: SessionRecord
    principal: Principal
    bindings: tuple[Binding, ...]
    orgs: dict[str, "Organization"]


def _stripped(row: dict, prefix: str) -> dict:
    """``{"b_role": x}`` with prefix ``b_`` -> ``{"role": x}``."""
    return {k[len(prefix) :]: v for k, v in row.items() if k.startswith(prefix)}


@dataclass(frozen=True)
class ResourceTarget:
    """Where the resource tables are read and written: a query function, an execute function and the SQL of that store."""

    query: Callable[[str], list[dict]]
    execute: Callable[[str], Any]
    queries: AccessQueries


class AccessStore:
    def __init__(
        self,
        query: Callable[[str], list[dict]],
        execute: Callable[[str], Any],
        queries: AccessQueries,
        logger: logging.Logger | None = None,
        clock: Callable[[], datetime] = utcnow,
        new_id: Callable[[], str] = lambda: uuid.uuid4().hex,
        resources: "ResourceTarget | None" = None,
    ):
        self._query, self._execute_raw, self.q = query, execute, queries
        # Who owns prompts, datasets and use cases, and what is shared (``org_resource``, ``resource_share``) stays in
        # the platform store when the people, bindings, sessions and audit are on Lakebase (PF8, ADR-047).
        target = resources or ResourceTarget(query, execute, queries)
        self._rquery_raw, self._rexecute_raw, self.rq = target.query, target.execute, target.queries
        self.logger = logger or get_logger("lighthouse_poc.access")
        self.clock, self.new_id = clock, new_id

    def _execute(self, sql: str) -> Any:
        """A write that can change what the request read about people, bindings or organizations: the request's
        reused reads are dropped before and after it (PF1). Writes that cannot (a session's last-seen time, audit rows)
        use ``_execute_raw``."""
        forget_all()
        try:
            return self._execute_raw(sql)
        finally:
            forget_all()

    def _rexecute(self, sql: str) -> Any:
        """``_execute`` for the resource tables, which may be in another store than the people (PF8)."""
        forget_all()
        try:
            return self._rexecute_raw(sql)
        finally:
            forget_all()

    def _rquery(self, sql: str) -> list[dict]:
        return self._rquery_raw(sql)

    def _rone(self, sql: str) -> dict | None:
        rows = self._rquery_raw(sql)
        return rows[0] if rows else None

    def _one(self, sql: str) -> dict | None:
        rows = self._query(sql)
        return rows[0] if rows else None

    def _count(self, sql: str) -> int:
        row = self._one(sql)
        return int(row["n"]) if row else 0

    # ---------------------------------------------------------- organizations
    def get_org(self, org_id: str) -> Organization | None:
        def read() -> Organization | None:
            row = self._one(self.q.org(org_id))
            return _org(row) if row else None

        return reused(("org", org_id), read)

    def require_org(self, org_id: str) -> Organization:
        org = self.get_org(org_id)
        if org is None:
            raise OrgNotFound(f"organization {org_id!r} does not exist")
        return org

    def list_orgs(
        self, limit: int = 10, offset: int = 0, org_ids: Sequence[str] | None = None, count: bool = True
    ) -> tuple[list[Organization], int]:
        """One page of organizations and how many there are; ``count=False`` skips the count (the total is then the
        length of the page) for callers that only need the organizations."""
        rows = self._query(self.q.orgs(limit, offset, org_ids))
        found = [_org(r) for r in rows]
        for org in found:  # the same request reads one of them again (PF5: People, visible_org); never longer (PD-2)
            remember(("org", org.org_id), org)
        return (found, self._count(self.q.org_count(org_ids)) if count else len(found))

    def create_org(self, slug: str, name: str, created_by: str) -> Organization:
        slug = slug.strip().lower()
        if not SLUG.match(slug):
            raise AccessError("an organization slug is 2-63 lowercase letters, digits or dashes")
        if self._one(self.q.org_by_slug(slug)) or self.get_org(slug):
            raise DuplicateOrg(f"organization {slug!r} exists")
        name = validate_org_name(name) if name.strip() else slug
        self._require_name_free(name)
        org = Organization(slug, slug, name)
        self._write_name(
            org.org_id,
            lambda: self._execute(
                self.q.insert_org(
                    {
                        "org_id": org.org_id,
                        "slug": org.slug,
                        "name": org.name,
                        "name_key": org_name_key(name),
                        "status": org.status,
                        "self_approval": org.self_approval,
                        "created_by": created_by,
                        "created_at": self.clock(),
                    }
                )
            ),
            undo=lambda: self._execute(self.q.delete_org(org.org_id)),
            key=org_name_key(name),
        )
        return org

    def rename_org(self, org_id: str, name: str) -> None:
        """The display name only; the ID and slug never change. Names are unique in any case or spacing (UM-D4)."""
        old = self.require_org(org_id)
        name = validate_org_name(name)
        self._require_name_free(name, except_org=org_id)
        self._write_name(
            org_id,
            lambda: self._execute(self.q.rename_org(org_id, name, org_name_key(name))),
            undo=lambda: self._execute(self.q.rename_org(org_id, old.name, org_name_key(old.name))),
            key=org_name_key(name),
        )

    def _require_name_free(self, name: str, except_org: str | None = None) -> None:
        for row in self._query(self.q.orgs_by_name_key(org_name_key(name))):
            if row["org_id"] != except_org:
                raise OrgNameTaken("another organization has this name")

    def _write_name(self, org_id: str, write: Callable[[], Any], undo: Callable[[], Any], key: str) -> None:
        """Write, then read again: where the database has no unique index (Unity Catalog) a race shows up here."""
        try:
            write()
        except Exception as exc:  # the unique index of Postgres, whichever driver raised it
            if "organization_name_key_uq" in str(exc) or type(exc).__name__ == "IntegrityError":
                raise OrgNameTaken("another organization has this name") from exc
            raise
        rivals = [r for r in self._query(self.q.orgs_by_name_key(key)) if r["org_id"] != org_id]
        if rivals:
            undo()
            raise OrgNameTaken("another organization has this name")

    def set_org_status(self, org_id: str, status: str) -> None:
        if status not in ORG_STATUSES:
            raise AccessError(f"status must be one of {sorted(ORG_STATUSES)}")
        self.require_org(org_id)
        self._execute(self.q.set_org_status(org_id, status))

    def set_org_self_approval(self, org_id: str, value: str) -> None:
        if value not in SELF_APPROVAL:
            raise AccessError(f"self_approval must be one of {sorted(SELF_APPROVAL)}")
        self.require_org(org_id)
        self._execute(self.q.set_org_self_approval(org_id, value))

    # ------------------------------------------------------------- principals
    def get_principal(self, principal_id: str) -> Principal | None:
        def read() -> Principal | None:
            row = self._one(self.q.principal(principal_id))
            return _principal(row) if row else None

        return reused(("principal", principal_id), read)

    def find_by_email(self, email: str) -> list[Principal]:
        return [_principal(r) for r in self._query(self.q.principal_by_email(email))]

    def find_by_identity(self, issuer: str, subject: str) -> Principal | None:
        row = self._one(self.q.principal_by_identity(issuer, subject))
        return _principal(row) if row else None

    def find_by_email_key(self, key: str | None) -> list[Principal]:
        """People whose address compares equal (UM-D3)."""
        return [_principal(r) for r in self._query(self.q.principals_by_email_key(key))] if key else []

    def create_principal(
        self,
        kind: PrincipalKind = PrincipalKind.USER,
        email: str | None = None,
        display_name: str | None = None,
        home_org_id: str | None = None,
        owner_principal_id: str | None = None,
        status: str = ACTIVE,
        email_key: str | None = None,
    ) -> Principal:
        """A new principal. With ``email_key`` the address is claimed: unique across the platform (unique index on
        Postgres; on Unity Catalog the store reads again after writing and takes the row back on a clash)."""
        principal = Principal(self.new_id(), kind, email, display_name, status == ACTIVE, status, home_org_id)
        insert = lambda: self._execute(
            self.q.insert_principal(
                {  # noqa: E731
                    "principal_id": principal.principal_id,
                    "kind": kind.value,
                    "email": email,
                    "email_key": email_key,
                    "display_name": display_name,
                    "status": status,
                    "home_org_id": home_org_id,
                    "owner_principal_id": owner_principal_id,
                    "created_at": self.clock(),
                    "last_sign_in_at": None,
                }
            )
        )
        if email_key is None:
            insert()
            return principal
        try:
            insert()
        except Exception as exc:  # the unique index of Postgres, whichever driver raised it
            if "principal_email_key_uq" in str(exc) or type(exc).__name__ == "IntegrityError":
                raise EmailTaken("another person has this e-mail address") from exc
            raise
        if any(p.principal_id != principal.principal_id for p in self.find_by_email_key(email_key)):
            self._execute(self.q.delete_principal(principal.principal_id))
            raise EmailTaken("another person has this e-mail address")
        return principal

    def email_key_free(self, key: str | None, except_principal: str | None = None) -> bool:
        return not any(p.principal_id != except_principal for p in self.find_by_email_key(key))

    def link_identity(self, issuer: str, subject: str, principal_id: str, provider: str) -> None:
        now = self.clock()
        self._execute(
            self.q.insert_identity(
                {
                    "issuer": issuer,
                    "subject": subject,
                    "principal_id": principal_id,
                    "provider": provider,
                    "first_seen_at": now,
                    "last_seen_at": now,
                }
            )
        )

    def record_sign_in(self, principal: Principal, issuer: str, subject: str) -> None:
        now = self.clock()
        self._execute(self.q.record_sign_in(principal.principal_id, principal.email, principal.display_name, now))
        self._execute(self.q.touch_identity(issuer, subject, now))

    def set_principal_active(self, principal_id: str, active: bool) -> None:
        self.set_principal_status(principal_id, ACTIVE if active else SUSPENDED)

    def set_principal_status(self, principal_id: str, status: str) -> None:
        """active | invited | suspended; suspending ends the person's sessions at once."""
        self._execute(self.q.set_principal_status(principal_id, status))
        if status == SUSPENDED:
            self._execute(self.q.revoke_sessions_of(principal_id, self.clock()))

    def end_sessions(self, principal_id: str) -> None:
        """End every open session of the person (a move, UM4): their next sign-in starts afresh."""
        self._execute(self.q.revoke_sessions_of(principal_id, self.clock()))

    def activate_invited(self, principal_id: str) -> None:
        self._execute(self.q.activate_invited(principal_id))

    def update_person(
        self, principal_id: str, display_name: str, email: str | None = None, email_key: str | None = None
    ) -> None:
        self._execute(self.q.update_person(principal_id, display_name, email, email_key))

    def set_home_org(self, principal_id: str, org_id: str) -> None:
        self._execute(self.q.set_home_org(principal_id, org_id))

    def move_home_org(self, principal_id: str, from_org_id: str | None, to_org_id: str) -> bool:
        """Change the home organization only while it is still ``from_org_id`` (a move, UM4): True when it is now
        ``to_org_id``. A second move that planned on the old organization finds it changed and gets False."""
        changed = self._execute(self.q.move_home_org(principal_id, from_org_id, to_org_id))
        if isinstance(changed, int):  # did this update claim the person, not only: are they there now
            return changed == 1
        row = self._one(self.q.principal(principal_id))
        return bool(row) and row.get("home_org_id") == to_org_id

    def delete_principal(self, principal_id: str) -> None:
        """Only for a person who never signed in: their bindings are revoked first, so the history stays."""
        for binding in self.bindings_for(principal_id):
            self.revoke_binding(binding.binding_id, "person.remove")
        self._execute(self.q.delete_principal(principal_id))

    def people(
        self, org_id: str, limit: int = 10, offset: int = 0, q: str | None = None, status: str | None = None
    ) -> tuple[list[tuple[Principal, list[Binding]]], int]:
        """People of one organization with their bindings, one row per person (search and status before paging)."""
        found = [_principal(r) for r in self._query(self.q.people(org_id, limit, offset, q, status))]
        return self._with_bindings(found), self._count(self.q.people_count(org_id, q, status))

    def people_by_status(self, org_id: str) -> dict[str, int]:
        return _by_status(self._query(self.q.people_by_status(org_id)))

    def people_page(
        self, org_id: str, limit: int = 10, offset: int = 0, q: str | None = None, status: str | None = None
    ) -> tuple[list[tuple[Principal, list[Binding]]], int, dict[str, int]]:
        """The People page (PF5): one page with bindings, the filtered total and the counts by status. The counts by
        status are read anyway; without search text the total is taken from them (the same rows ``people_count``
        counts: all of them, or those whose stored status equals ``status``), so the count runs only for a search."""
        found = [_principal(r) for r in self._query(self.q.people(org_id, limit, offset, q, status))]
        raw = self._query(self.q.people_by_status(org_id))
        if q:
            total = self._count(self.q.people_count(org_id, q, status))
        elif status:
            total = sum(int(r["n"]) for r in raw if r.get("status") == status)
        else:
            total = sum(int(r["n"]) for r in raw)
        return self._with_bindings(found), total, _by_status(raw)

    def platform_people(
        self, limit: int = 10, offset: int = 0, q: str | None = None
    ) -> tuple[list[tuple[Principal, list[Binding]]], int]:
        found = [_principal(r) for r in self._query(self.q.platform_people(limit, offset, q))]
        return self._with_bindings(found), self._count(self.q.platform_people_count(q))

    def _with_bindings(self, people: list[Principal]) -> list[tuple[Principal, list[Binding]]]:
        held: dict[str, list[Binding]] = {}
        if people:
            for row in self._query(self.q.bindings_of([p.principal_id for p in people])):
                held.setdefault(row["principal_id"], []).append(_binding(row))
        return [(p, held.get(p.principal_id, [])) for p in people]

    def open_sessions(self, principal_id: str) -> int:
        return self._count(self.q.open_session_count(principal_id, self.clock()))

    # --------------------------------------------------------------- bindings
    def bindings_for(self, principal_id: str) -> Sequence[Binding]:
        """``BindingSource``: unrevoked bindings (the engine applies expiry with its clock)."""
        found = reused(
            ("bindings", principal_id),
            lambda: tuple(_binding(r) for r in self._query(self.q.bindings_for(principal_id))),
        )
        return list(found)

    def bindings_in_scope(self, scope: Scope) -> list[Binding]:
        return [_binding(r) for r in self._query(self.q.bindings_in_scope(scope.type.value, scope.id))]

    def has_active_org_admin(self, org_id: str, role: str) -> bool:
        """An active person holds an effective ``role`` binding here (PF5): one statement, once per request (an access
        write in the request reads it again, PF1)."""
        return reused(
            ("active_org_admin", org_id, role),
            lambda: bool(self._query(self.q.active_org_admin(org_id, role, self.clock()))),
        )

    def get_binding(self, binding_id: str) -> Binding | None:
        row = self._one(self.q.binding(binding_id))
        return _binding(row) if row else None

    def add_binding(
        self,
        principal_id: str,
        role: str,
        scope: Scope,
        granted_by: str,
        source: str = "manual",
        expires_at: datetime | None = None,
    ) -> Binding:
        binding = Binding(principal_id, role, scope, binding_id=self.new_id(), source=source, expires_at=expires_at)
        self._execute(
            self.q.insert_binding(
                {
                    "binding_id": binding.binding_id,
                    "principal_id": principal_id,
                    "role": role,
                    "scope_type": scope.type.value,
                    "scope_id": scope.id,
                    "source": source,
                    "granted_by": granted_by,
                    "granted_at": self.clock(),
                    "expires_at": expires_at,
                    "revoked_at": None,
                    "revoked_by": None,
                }
            )
        )
        return binding

    def revoke_binding(self, binding_id: str, revoked_by: str) -> None:
        self._execute(self.q.revoke_binding(binding_id, revoked_by, self.clock()))

    def members(self, org_id: str, limit: int = 10, offset: int = 0) -> tuple[list[dict], int]:
        return self._query(self.q.members(org_id, limit, offset)), self._count(self.q.member_count(org_id))

    def org_ids_of(self, principal_id: str) -> list[str]:
        return sorted(r["org_id"] for r in self._query(self.q.member_org_ids(principal_id)) if r.get("org_id"))

    # ---------------------------------------------------------- group mapping
    def mappings_for_groups(self, issuer: str, groups: Sequence[str]) -> list[GroupMapping]:
        return [
            GroupMapping(r["mapping_id"], r["issuer"], r["idp_group"], r.get("org_id"), r["role"])
            for r in self._query(self.q.mappings_for_groups(issuer, groups))
        ]

    def mappings_for_org(self, org_id: str | None) -> list[GroupMapping]:
        return [
            GroupMapping(r["mapping_id"], r["issuer"], r["idp_group"], r.get("org_id"), r["role"])
            for r in self._query(self.q.mappings_for_org(org_id))
        ]

    def add_mapping(self, issuer: str, idp_group: str, org_id: str | None, role: str, created_by: str) -> GroupMapping:
        mapping = GroupMapping(self.new_id(), issuer, idp_group, org_id, role)
        self._execute(
            self.q.insert_mapping(
                {
                    "mapping_id": mapping.mapping_id,
                    "issuer": issuer,
                    "idp_group": idp_group,
                    "org_id": org_id,
                    "role": role,
                    "created_by": created_by,
                    "created_at": self.clock(),
                }
            )
        )
        return mapping

    def remove_mapping(self, mapping_id: str) -> None:
        self._execute(self.q.delete_mapping(mapping_id))

    # ------------------------------------------------------- org resources
    def resource_org(self, resource_type: str, resource_name: str) -> tuple[str, str | None]:
        """(org_id, owner) of a prompt, dataset or scorer; unassigned ones belong to Platform Team."""
        row = self._rone(self.rq.org_resource(resource_type, resource_name))
        return (row["org_id"], row.get("owner_principal_id")) if row else (DEFAULT_ORG_ID, None)

    def assign_resource(
        self, resource_type: str, resource_name: str, org_id: str, owner_principal_id: str | None = None
    ) -> None:
        if self._rone(self.rq.org_resource(resource_type, resource_name)):
            raise AccessError(f"{resource_type} {resource_name!r} already belongs to an organization")
        from ..platform.scd2 import new_row

        at = self.clock()
        self._rexecute(
            self.rq.insert_org_resource(
                {
                    "resource_type": resource_type,
                    "resource_name": resource_name,
                    "org_id": org_id,
                    "owner_principal_id": owner_principal_id,
                    "created_at": at,
                    "status": "active",
                    "updated_at": at,
                    **new_row(at, "active"),
                }
            )
        )

    def reown_resource(
        self, resource_type: str, resource_name: str, org_id: str, owner_principal_id: str | None
    ) -> None:
        """Assign a resource to a new owner, whoever had it before (a prompt created again under a deleted name)."""
        if self._rone(self.rq.org_resource(resource_type, resource_name)):
            for sql in self.rq.reown_org_resource(
                resource_type, resource_name, org_id, owner_principal_id, self.clock()
            ):
                self._rexecute(sql)
        else:
            self.assign_resource(resource_type, resource_name, org_id, owner_principal_id)

    def move_resource(self, resource_type: str, resource_name: str, org_id: str) -> None:
        """Assign a resource, or move it to another organization (US2: experiments)."""
        if self._rone(self.rq.org_resource(resource_type, resource_name)):
            for sql in self.rq.move_org_resource(resource_type, resource_name, org_id, self.clock()):
                self._rexecute(sql)
        else:
            self.assign_resource(resource_type, resource_name, org_id)

    def retire_resource(self, resource_type: str, resource_name: str, actor: str | None) -> None:
        """Retire a prompt (or another resource) in its main row (ADR-037): a new SCD2 version with status retired.
        An unassigned one (Platform Team's) gets its first row first, so the retirement is recorded too."""
        if not self._rone(self.rq.org_resource(resource_type, resource_name)):
            self.assign_resource(resource_type, resource_name, DEFAULT_ORG_ID)
        for sql in self.rq.retire_org_resource(resource_type, resource_name, actor, self.clock()):
            self._rexecute(sql)

    def resource_status(self, resource_type: str, resource_name: str) -> dict | None:
        """status, retired_at, retired_by of the current row, None when the resource has no row."""
        row = self._rone(self.rq.org_resource(resource_type, resource_name))
        return {k: row.get(k) for k in ("status", "retired_at", "retired_by")} if row else None

    def resource_map(self, resource_type: str) -> dict[str, tuple[str, str | None]]:
        """name -> (org_id, owner) of every assigned resource of a type (unlisted: Platform Team)."""
        found = reused(
            ("resource_map", resource_type),
            lambda: {
                r["resource_name"]: (r["org_id"], r.get("owner_principal_id"))
                for r in self._rquery(self.rq.resource_orgs(resource_type))
            },
        )
        return dict(found)

    def resources_of(self, resource_type: str, org_ids: Sequence[str]) -> list[str]:
        return [r["resource_name"] for r in self._rquery(self.rq.org_resources(resource_type, org_ids))]

    # ----------------------------------------------------------------- shares
    def shares_for(self, resource_type: str, principal_id: str, org_ids: Sequence[str]) -> list[Share]:
        """Shares in force with this person, or with everyone in one of their organizations."""
        found = reused(
            ("shares_for", resource_type, principal_id, tuple(org_ids)),
            lambda: tuple(_share(r) for r in self._rquery(self.rq.shares_for(resource_type, principal_id, org_ids))),
        )
        return list(found)

    def shares_of(self, resource_type: str, resource_name: str) -> list[Share]:
        return [_share(r) for r in self._rquery(self.rq.shares_of(resource_type, resource_name))]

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
    ) -> Share:
        share = Share(
            self.new_id(),
            resource_type,
            resource_name,
            org_id,
            grantee_type,
            grantee_id,
            access,
            outside,
            shared_by,
            self.clock(),
        )
        self._rexecute(self.rq.insert_share({**share.__dict__, "revoked_at": None, "revoked_by": None}))
        return share

    def revoke_share(self, share_id: str, revoked_by: str) -> None:
        self._rexecute(self.rq.revoke_share(share_id, revoked_by, self.clock()))

    # --------------------------------------------------------------- sessions
    def create_session(
        self, session_hash: str, principal_id: str, active_org_id: str | None, provider: str, expires_at: datetime
    ) -> SessionRecord:
        now = self.clock()
        record = SessionRecord(session_hash, principal_id, active_org_id, provider, now, now, expires_at)
        self._execute_raw(
            self.q.insert_session(
                {
                    "session_hash": session_hash,
                    "principal_id": principal_id,
                    "active_org_id": active_org_id,
                    "provider": provider,
                    "issued_at": now,
                    "last_seen_at": now,
                    "expires_at": expires_at,
                    "revoked_at": None,
                }
            )
        )
        return record

    def get_session(self, session_hash: str) -> SessionRecord | None:
        row = self._one(self.q.session(session_hash))
        if not row:
            return None
        return SessionRecord(
            row["session_hash"],
            row["principal_id"],
            row.get("active_org_id"),
            row["provider"],
            _ts(row["issued_at"]),
            _ts(row["last_seen_at"]),
            _ts(row["expires_at"]),
            _ts(row.get("revoked_at")),
        )

    def resolve_session(self, session_hash: str) -> ResolvedSession | None:
        """The session, its person, their bindings and those bindings' organizations in one statement (PF1). None
        when there is no such session or its person is gone; whether the session is still valid, and the person
        active, is for the caller. What was read fills the request's reused reads: the checks that follow in this
        request do not ask the store again."""
        rows = self._query(self.q.session_context(session_hash))
        if not rows:
            return None
        first = rows[0]
        s, p = _stripped(first, "s_"), _stripped(first, "p_")
        session = SessionRecord(
            s["session_hash"],
            s["principal_id"],
            s.get("active_org_id"),
            s["provider"],
            _ts(s["issued_at"]),
            _ts(s["last_seen_at"]),
            _ts(s["expires_at"]),
            _ts(s.get("revoked_at")),
        )
        principal = _principal(p)
        bindings = tuple(_binding(_stripped(r, "b_")) for r in rows if r.get("b_binding_id"))
        orgs = {r["o_org_id"]: _org(_stripped(r, "o_")) for r in rows if r.get("o_org_id")}
        remember(("principal", principal.principal_id), principal)
        remember(("bindings", principal.principal_id), bindings)
        for org in orgs.values():
            remember(("org", org.org_id), org)
        return ResolvedSession(session, principal, bindings, orgs)

    def touch_session(
        self, session_hash: str, active_org_id: str | None = None, only_if_older_than: datetime | None = None
    ) -> None:
        """Write the session's last-seen time (and the active organization when given). With ``only_if_older_than`` the
        row is changed only if it was last seen before that time: of several writers at once, one changes the row."""
        self._execute_raw(
            self.q.touch_session(session_hash, self.clock(), active_org_id, only_if_older_than)
        )  # changes nothing read

    def revoke_session(self, session_hash: str) -> None:
        self._execute_raw(self.q.revoke_session(session_hash, self.clock()))

    # ------------------------------------------------------------------ audit
    def record(self, decision: Decision, resource: Resource, mode: AccessMode) -> None:
        """``AuditSink``: one decision. A failing audit write is logged, never hides the decision."""
        outcome = "would_deny" if not decision.enforced else ("allow" if decision.allowed else "deny")
        self.record_event(
            decision.permission,
            decision.principal_id,
            decision.org_id,
            resource.type,
            resource.id,
            outcome,
            decision.rule,
        )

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
    ) -> None:
        try:
            self._execute_raw(  # an audit row changes nothing the request read
                self.q.insert_audit(
                    {
                        "event_id": self.new_id(),
                        "occurred_at": self.clock(),
                        "actor_principal_id": actor_principal_id,
                        "action": action,
                        "org_id": org_id,
                        "target_type": target_type,
                        "target_id": None if target_id is None else str(target_id)[:200],
                        "outcome": outcome,
                        "reason": reason,
                        "request_id": request_id,
                    }
                )
            )
        except Exception as exc:
            self.logger.error(
                "access_audit_write_failed",
                exc_info=True,
                extra={
                    "permission": action,
                    "principal_id": actor_principal_id,
                    "org_id": org_id,
                    "access_outcome": outcome,
                    "error_type": type(exc).__name__,
                },
            )

    def audit(self, limit: int = 10, offset: int = 0, org_ids: Sequence[str] | None = None) -> tuple[list[dict], int]:
        return self._query(self.q.audit(limit, offset, org_ids)), self._count(self.q.audit_count(org_ids))

    def audit_of_request(self, request_id: str, action: str) -> list[dict]:
        return self._query(self.q.audit_of_request(request_id, action))
