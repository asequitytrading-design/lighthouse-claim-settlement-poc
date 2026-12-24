"""In-memory access store: the same interface as ``AccessStore`` without a database.

Used by the dev sign-in on profiles without a platform store (profile ``local``) and by offline tests.
Everything is lost on restart; never used with a real identity provider (the runtime refuses it).
"""

from __future__ import annotations

import logging
import threading
import uuid
from dataclasses import replace
from datetime import datetime
from typing import Callable, Sequence

from ..logging_config import get_logger
from .errors import AccessError
from .model import (
    DEFAULT_ORG_ID,
    DEFAULT_ORG_NAME,
    AccessMode,
    Binding,
    Decision,
    Principal,
    PrincipalKind,
    Resource,
    Scope,
    Share,
    utcnow,
)
from .names import OrgNameTaken, org_name_key, validate_org_name
from .people import ACTIVE, INVITED, SUSPENDED, EmailTaken
from .store import (
    ORG_STATUSES,
    SELF_APPROVAL,
    SLUG,
    DuplicateOrg,
    GroupMapping,
    Organization,
    OrgNotFound,
    SessionRecord,
)


class MemoryAccessStore:
    def __init__(
        self,
        logger: logging.Logger | None = None,
        clock: Callable[[], datetime] = utcnow,
        new_id: Callable[[], str] = lambda: uuid.uuid4().hex,
    ):
        self.logger = logger or get_logger("lighthouse_poc.access")
        self.clock, self.new_id = clock, new_id
        self._lock = threading.RLock()
        self.orgs = {DEFAULT_ORG_ID: Organization(DEFAULT_ORG_ID, DEFAULT_ORG_ID, DEFAULT_ORG_NAME)}
        self.principals: dict[str, Principal] = {}
        self.identities: dict[tuple[str, str], str] = {}
        self.email_keys: dict[str, str] = {}  # principal_id -> email_key (UM-D3)
        self.bindings: dict[str, Binding] = {}
        self.mappings: dict[str, GroupMapping] = {}
        self.resources: dict[tuple[str, str], tuple[str, str | None]] = {}
        self.shares: dict[str, Share] = {}
        self.sessions: dict[str, SessionRecord] = {}
        self.events: list[dict] = []

    # orgs
    def get_org(self, org_id: str) -> Organization | None:
        return self.orgs.get(org_id)

    def require_org(self, org_id: str) -> Organization:
        org = self.get_org(org_id)
        if org is None:
            raise OrgNotFound(f"organization {org_id!r} does not exist")
        return org

    def list_orgs(self, limit: int = 10, offset: int = 0, org_ids: Sequence[str] | None = None, count: bool = True):
        orgs = sorted(
            (o for o in self.orgs.values() if org_ids is None or o.org_id in org_ids), key=lambda o: (o.name, o.org_id)
        )
        return orgs[offset : offset + limit], len(orgs)

    def create_org(self, slug: str, name: str, created_by: str) -> Organization:
        slug = slug.strip().lower()
        if not SLUG.match(slug):
            raise AccessError("an organization slug is 2-63 lowercase letters, digits or dashes")
        with self._lock:
            if slug in self.orgs:
                raise DuplicateOrg(f"organization {slug!r} exists")
            name = validate_org_name(name) if name.strip() else slug
            self._require_name_free(name)
            self.orgs[slug] = Organization(slug, slug, name)
            return self.orgs[slug]

    def rename_org(self, org_id: str, name: str) -> None:
        with self._lock:
            org = self.require_org(org_id)
            name = validate_org_name(name)
            self._require_name_free(name, except_org=org_id)
            self.orgs[org_id] = replace(org, name=name)

    def _require_name_free(self, name: str, except_org: str | None = None) -> None:
        key = org_name_key(name)
        if any(o.org_id != except_org and org_name_key(o.name) == key for o in self.orgs.values()):
            raise OrgNameTaken("another organization has this name")

    def set_org_status(self, org_id: str, status: str) -> None:
        if status not in ORG_STATUSES:
            raise AccessError(f"status must be one of {sorted(ORG_STATUSES)}")
        self.orgs[org_id] = replace(self.require_org(org_id), status=status)

    def set_org_self_approval(self, org_id: str, value: str) -> None:
        if value not in SELF_APPROVAL:
            raise AccessError(f"self_approval must be one of {sorted(SELF_APPROVAL)}")
        self.orgs[org_id] = replace(self.require_org(org_id), self_approval=value)

    # principals
    def get_principal(self, principal_id: str) -> Principal | None:
        return self.principals.get(principal_id)

    def find_by_email(self, email: str) -> list[Principal]:
        return [
            p
            for p in self.principals.values()
            if (p.email or "").lower() == email.lower() and p.kind is PrincipalKind.USER
        ]

    def find_by_identity(self, issuer: str, subject: str) -> Principal | None:
        pid = self.identities.get((issuer, subject))
        return self.principals.get(pid) if pid else None

    def find_by_email_key(self, key):
        return [
            self.principals[pid]
            for pid, k in self.email_keys.items()
            if key and k == key and pid in self.principals and self.principals[pid].kind is PrincipalKind.USER
        ]

    def email_key_free(self, key, except_principal=None) -> bool:
        return not any(p.principal_id != except_principal for p in self.find_by_email_key(key))

    def create_principal(
        self,
        kind: PrincipalKind = PrincipalKind.USER,
        email=None,
        display_name=None,
        home_org_id=None,
        owner_principal_id=None,
        status: str = ACTIVE,
        email_key=None,
    ) -> Principal:
        with self._lock:
            if email_key and not self.email_key_free(email_key):
                raise EmailTaken("another person has this e-mail address")
            principal = Principal(self.new_id(), kind, email, display_name, status == ACTIVE, status, home_org_id)
            self.principals[principal.principal_id] = principal
            if email_key:
                self.email_keys[principal.principal_id] = email_key
            return principal

    def link_identity(self, issuer: str, subject: str, principal_id: str, provider: str) -> None:
        self.identities[(issuer, subject)] = principal_id

    def record_sign_in(self, principal: Principal, issuer: str, subject: str) -> None:
        old = self.principals[principal.principal_id]
        self.principals[principal.principal_id] = replace(
            old, email=principal.email, display_name=principal.display_name, last_sign_in_at=self.clock()
        )

    def set_principal_active(self, principal_id: str, active: bool) -> None:
        self.set_principal_status(principal_id, ACTIVE if active else SUSPENDED)

    def set_principal_status(self, principal_id: str, status: str) -> None:
        self.principals[principal_id] = replace(self.principals[principal_id], active=status == ACTIVE, status=status)
        if status == SUSPENDED:
            self.end_sessions(principal_id)

    def end_sessions(self, principal_id: str) -> None:
        for key, s in list(self.sessions.items()):
            if s.principal_id == principal_id and s.revoked_at is None:
                self.sessions[key] = replace(s, revoked_at=self.clock())

    def activate_invited(self, principal_id: str) -> None:
        if self.principals[principal_id].status == INVITED:
            self.set_principal_status(principal_id, ACTIVE)

    def update_person(self, principal_id, display_name, email=None, email_key=None) -> None:
        with self._lock:
            old = self.principals[principal_id]
            if email is not None:
                if email_key and not self.email_key_free(email_key, principal_id):
                    raise EmailTaken("another person has this e-mail address")
                self.email_keys[principal_id] = email_key
            self.principals[principal_id] = replace(
                old, display_name=display_name, email=email if email is not None else old.email
            )

    def set_home_org(self, principal_id: str, org_id: str) -> None:
        self.principals[principal_id] = replace(self.principals[principal_id], home_org_id=org_id)

    def move_home_org(self, principal_id: str, from_org_id: str | None, to_org_id: str) -> bool:
        person = self.principals.get(principal_id)
        if person is None or person.home_org_id != from_org_id:
            return False
        self.principals[principal_id] = replace(person, home_org_id=to_org_id)
        return True

    def delete_principal(self, principal_id: str) -> None:
        for binding in self.bindings_for(principal_id):
            self.revoke_binding(binding.binding_id, "person.remove")
        self.principals.pop(principal_id, None)
        self.email_keys.pop(principal_id, None)

    def _people(self, where) -> list[Principal]:
        return sorted(
            (p for p in self.principals.values() if where(p)),
            key=lambda p: ((p.display_name or p.email or p.principal_id).lower(), p.principal_id),
        )

    def _of_org(self, org_id: str):
        return lambda p: (
            p.home_org_id == org_id or any(b.scope == Scope.org(org_id) for b in self.bindings_for(p.principal_id))
        )

    @staticmethod
    def _matches(p: Principal, q) -> bool:
        return not q or q.lower() in (p.email or "").lower() or q.lower() in (p.display_name or "").lower()

    def people(self, org_id, limit=10, offset=0, q=None, status=None):
        of_org = self._of_org(org_id)
        found = self._people(lambda p: of_org(p) and (not status or p.status == status) and self._matches(p, q))
        return [(p, self.bindings_for(p.principal_id)) for p in found[offset : offset + limit]], len(found)

    def people_page(self, org_id, limit=10, offset=0, q=None, status=None):
        rows, total = self.people(org_id, limit, offset, q, status)
        return rows, total, self.people_by_status(org_id)

    def people_by_status(self, org_id) -> dict[str, int]:
        counts: dict[str, int] = {}
        for p in self._people(self._of_org(org_id)):
            counts[p.status] = counts.get(p.status, 0) + 1
        return counts

    def platform_people(self, limit=10, offset=0, q=None):
        found = self._people(
            lambda p: (
                any(b.scope.type.value == "platform" for b in self.bindings_for(p.principal_id)) and self._matches(p, q)
            )
        )
        return [(p, self.bindings_for(p.principal_id)) for p in found[offset : offset + limit]], len(found)

    def open_sessions(self, principal_id: str) -> int:
        now = self.clock()
        return sum(1 for s in self.sessions.values() if s.principal_id == principal_id and s.valid(now))

    # bindings
    def bindings_for(self, principal_id: str):
        return [b for b in self.bindings.values() if b.principal_id == principal_id and b.revoked_at is None]

    def bindings_in_scope(self, scope: Scope):
        return [b for b in self.bindings.values() if b.scope == scope and b.revoked_at is None]

    def has_active_org_admin(self, org_id: str, role: str) -> bool:
        now = self.clock()
        return any(
            b.role == role and b.effective(now) and (p := self.principals.get(b.principal_id)) is not None and p.active
            for b in self.bindings_in_scope(Scope.org(org_id))
        )

    def get_binding(self, binding_id: str) -> Binding | None:
        return self.bindings.get(binding_id)

    def add_binding(self, principal_id, role, scope, granted_by, source="manual", expires_at=None) -> Binding:
        binding = Binding(principal_id, role, scope, binding_id=self.new_id(), source=source, expires_at=expires_at)
        self.bindings[binding.binding_id] = binding
        return binding

    def revoke_binding(self, binding_id: str, revoked_by: str) -> None:
        if binding_id in self.bindings and self.bindings[binding_id].revoked_at is None:
            self.bindings[binding_id] = replace(self.bindings[binding_id], revoked_at=self.clock())

    def members(self, org_id: str, limit: int = 10, offset: int = 0):
        rows = []
        for b in self.bindings.values():
            if b.scope != Scope.org(org_id) or b.revoked_at is not None:
                continue
            p = self.principals.get(b.principal_id)
            rows.append(
                {
                    "binding_id": b.binding_id,
                    "principal_id": b.principal_id,
                    "role": b.role,
                    "scope_type": b.scope.type.value,
                    "scope_id": b.scope.id,
                    "source": b.source,
                    "expires_at": b.expires_at,
                    "email": p.email if p else None,
                    "display_name": p.display_name if p else None,
                    "kind": p.kind.value if p else None,
                    "principal_status": p.status if p else None,
                }
            )
        return rows[offset : offset + limit], len(rows)

    def org_ids_of(self, principal_id: str) -> list[str]:
        return sorted({b.scope.id for b in self.bindings_for(principal_id) if b.scope.type.value == "org"})

    # group mappings
    def mappings_for_groups(self, issuer: str, groups):
        wanted = set(groups)
        return [m for m in self.mappings.values() if m.issuer == issuer and m.idp_group in wanted]

    def mappings_for_org(self, org_id):
        return [m for m in self.mappings.values() if m.org_id == org_id]

    def add_mapping(self, issuer, idp_group, org_id, role, created_by) -> GroupMapping:
        mapping = GroupMapping(self.new_id(), issuer, idp_group, org_id, role)
        self.mappings[mapping.mapping_id] = mapping
        return mapping

    def remove_mapping(self, mapping_id: str) -> None:
        self.mappings.pop(mapping_id, None)

    # resources
    def resource_org(self, resource_type: str, resource_name: str):
        return self.resources.get((resource_type, resource_name), (DEFAULT_ORG_ID, None))

    def assign_resource(self, resource_type, resource_name, org_id, owner_principal_id=None) -> None:
        if (resource_type, resource_name) in self.resources:
            raise AccessError(f"{resource_type} {resource_name!r} already belongs to an organization")
        self.resources[(resource_type, resource_name)] = (org_id, owner_principal_id)

    def reown_resource(self, resource_type, resource_name, org_id, owner_principal_id) -> None:
        self.resources[(resource_type, resource_name)] = (org_id, owner_principal_id)

    def move_resource(self, resource_type, resource_name, org_id) -> None:
        self.resources[(resource_type, resource_name)] = (org_id, None)

    def retire_resource(self, resource_type, resource_name, actor) -> None:
        self.resources.setdefault((resource_type, resource_name), (DEFAULT_ORG_ID, None))
        self.retired = {**getattr(self, "retired", {}), (resource_type, resource_name): (actor, self.clock())}

    def resource_status(self, resource_type, resource_name):
        if (resource_type, resource_name) not in self.resources:
            return None
        retired = getattr(self, "retired", {}).get((resource_type, resource_name))
        actor, at = retired or (None, None)
        return {"status": "retired" if retired else "active", "retired_at": at, "retired_by": actor}

    def resource_map(self, resource_type: str) -> dict[str, tuple[str, str | None]]:
        return {n: v for (t, n), v in self.resources.items() if t == resource_type}

    def resources_of(self, resource_type: str, org_ids) -> list[str]:
        return sorted(n for (t, n), (o, _) in self.resources.items() if t == resource_type and o in set(org_ids))

    # shares
    def shares_for(self, resource_type, principal_id, org_ids) -> list[Share]:
        return [
            s
            for s in self.shares.values()
            if s.resource_type == resource_type
            and (
                (s.grantee_type == "person" and s.grantee_id == principal_id)
                or (s.grantee_type == "org" and s.grantee_id in set(org_ids))
            )
        ]

    def shares_of(self, resource_type, resource_name) -> list[Share]:
        return [s for s in self.shares.values() if (s.resource_type, s.resource_name) == (resource_type, resource_name)]

    def add_share(
        self, resource_type, resource_name, org_id, grantee_type, grantee_id, access, outside, shared_by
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
        self.shares[share.share_id] = share
        return share

    def revoke_share(self, share_id: str, revoked_by: str) -> None:
        self.shares.pop(share_id, None)

    # sessions
    def create_session(self, session_hash, principal_id, active_org_id, provider, expires_at) -> SessionRecord:
        now = self.clock()
        record = SessionRecord(session_hash, principal_id, active_org_id, provider, now, now, expires_at)
        self.sessions[session_hash] = record
        return record

    def resolve_session(self, session_hash: str):
        """The same answer as the SQL store's one statement, put together from the maps here (PF1)."""
        from .model import ScopeType
        from .store import ResolvedSession

        session = self.get_session(session_hash)
        principal = self.get_principal(session.principal_id) if session else None
        if session is None or principal is None:
            return None
        bindings = tuple(self.bindings_for(principal.principal_id))
        orgs = {
            b.scope.id: org
            for b in bindings
            if b.scope.type is ScopeType.ORG and b.scope.id and (org := self.get_org(b.scope.id)) is not None
        }
        return ResolvedSession(session, principal, bindings, orgs)

    def get_session(self, session_hash: str) -> SessionRecord | None:
        return self.sessions.get(session_hash)

    def touch_session(self, session_hash: str, active_org_id: str | None = None, only_if_older_than=None) -> None:
        s = self.sessions.get(session_hash)
        if s and s.revoked_at is None and (only_if_older_than is None or s.last_seen_at < only_if_older_than):
            self.sessions[session_hash] = replace(
                s,
                last_seen_at=self.clock(),
                active_org_id=active_org_id if active_org_id is not None else s.active_org_id,
            )

    def revoke_session(self, session_hash: str) -> None:
        s = self.sessions.get(session_hash)
        if s and s.revoked_at is None:
            self.sessions[session_hash] = replace(s, revoked_at=self.clock())

    # audit
    def record(self, decision: Decision, resource: Resource, mode: AccessMode) -> None:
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
        self, action, actor_principal_id, org_id, target_type, target_id, outcome, reason=None, request_id=None
    ) -> None:
        self.events.append(
            {
                "event_id": self.new_id(),
                "occurred_at": self.clock(),
                "actor_principal_id": actor_principal_id,
                "action": action,
                "org_id": org_id,
                "target_type": target_type,
                "target_id": None if target_id is None else str(target_id)[:200],  # as the SQL store keeps it
                "outcome": outcome,
                "reason": reason,
                "request_id": request_id,
            }
        )

    def audit(self, limit: int = 10, offset: int = 0, org_ids=None):
        rows = [e for e in reversed(self.events) if org_ids is None or e["org_id"] in set(org_ids)]
        return rows[offset : offset + limit], len(rows)

    def audit_of_request(self, request_id: str, action: str) -> list[dict]:
        return [e for e in self.events if e["request_id"] == request_id and e["action"] == action]
