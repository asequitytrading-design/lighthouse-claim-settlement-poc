"""Sign-in: verified identity -> principal, group roles, session (ADR-028, item AC3).

    1. find the principal by (issuer, subject), or create it (just in time) and link the identity
    2. refresh e-mail, name and last sign-in
    3. refuse a disabled principal
    4. sync the roles that come from identity-provider groups (idp_group_mapping; source idp_group)
    5. bootstrap the first superadmin when the identity is listed in access.bootstrap_superadmins
    6. refuse when the principal has no org and no platform role (catalogued notice)
    7. pick the active org, issue a session (random opaque ID; only its SHA-256 is stored), audit

The session cookie holds the opaque ID; every request resolves it here. Sessions end at their absolute
expiry, after ``idle_minutes`` without use, on sign-out, or when the principal is disabled.
"""
from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import timedelta
from typing import Sequence

from .authorizer import Authorizer
from .errors import AccessError, NotSignedIn
from .model import DEFAULT_ORG_ID, Binding, Principal, Scope, ScopeType
from .policy import EffectivePermissions
from .providers import VerifiedIdentity
from .store import AccessStore, Organization, SessionRecord

TOUCH_EVERY = timedelta(seconds=60)


class SignInRefused(AccessError):
    """The identity is valid but may not use the platform (disabled, or no organization)."""

    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason


class NoOrgAccess(AccessError):
    """The principal asked for an organization they are not a member of."""


@dataclass(frozen=True)
class SessionContext:
    """The signed-in request: who, in which org, through which session."""
    principal: Principal
    session: SessionRecord
    active_org: Organization | None
    orgs: tuple[Organization, ...]
    platform_roles: tuple[str, ...]

    @property
    def org_id(self) -> str | None:
        return self.active_org.org_id if self.active_org else None


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class SignInService:
    def __init__(self, store: AccessStore, authorizer: Authorizer, session_hours: float = 8.0,
                 idle_minutes: float = 60.0, bootstrap: Sequence[str] = ()):
        self.store, self.authorizer = store, authorizer
        self.lifetime = timedelta(hours=session_hours)
        self.idle = timedelta(minutes=idle_minutes)
        self.bootstrap = {b.strip().lower() for b in bootstrap if b.strip()}

    # ---------------------------------------------------------------- sign in
    def sign_in(self, identity: VerifiedIdentity, request_id: str | None = None) -> tuple[str, SessionContext]:
        principal = self.store.find_by_identity(identity.issuer, identity.subject)
        if principal is None:
            principal = self.store.create_principal(email=identity.email, display_name=identity.display_name)
            self.store.link_identity(identity.issuer, identity.subject, principal.principal_id, identity.provider)
        principal = Principal(principal.principal_id, principal.kind, identity.email or principal.email,
                              identity.display_name or principal.display_name, principal.active)
        self.store.record_sign_in(principal, identity.issuer, identity.subject)
        if not principal.active:
            self._refuse(principal, "principal_disabled", "this account is disabled", request_id)
        self.sync_groups(principal, identity)
        if self._listed(identity):
            from .admin import AccessAdmin
            AccessAdmin(self.store, self.authorizer).bootstrap_superadmin(principal.principal_id)
        orgs, platform_roles = self._memberships(principal)
        if not orgs and not platform_roles:
            self._refuse(principal, "no_org", "no organization has given this account a role", request_id)
        active = self._default_org(orgs, platform_roles)
        token = secrets.token_urlsafe(32)
        session = self.store.create_session(hash_token(token), principal.principal_id,
                                            active.org_id if active else None, identity.provider,
                                            self.store.clock() + self.lifetime)
        self.store.record_event("sign_in", principal.principal_id, active.org_id if active else None, "session",
                                None, "allow", identity.provider, request_id)
        return token, SessionContext(principal, session, active, tuple(orgs), tuple(platform_roles))

    def _listed(self, identity: VerifiedIdentity) -> bool:
        keys = {f"{identity.issuer}|{identity.subject}".lower()}
        if identity.email:
            keys.add(f"email:{identity.email}".lower())
        return bool(self.bootstrap & keys)

    def _refuse(self, principal: Principal, reason: str, message: str, request_id: str | None) -> None:
        self.store.record_event("sign_in", principal.principal_id, None, "session", None, "deny", reason, request_id)
        raise SignInRefused(reason, message)

    def sync_groups(self, principal: Principal, identity: VerifiedIdentity) -> None:
        """Roles from identity-provider groups follow the groups at every sign-in: added when a
        mapped group appears, revoked when it goes. Manually granted roles are never touched."""
        wanted = {(m.role, m.scope()) for m in self.store.mappings_for_groups(identity.issuer, identity.groups)}
        held = [b for b in self.store.bindings_for(principal.principal_id) if b.source == "idp_group"]
        have = {(b.role, b.scope) for b in held}
        actor = f"idp:{identity.issuer}"
        for role, scope in sorted(wanted - have, key=lambda x: (x[1].type.value, x[1].id or "", x[0])):
            if scope.type is ScopeType.ORG and self.store.get_org(scope.id) is None:
                continue                                   # mapping to an org that no longer exists
            binding = self.store.add_binding(principal.principal_id, role, scope, actor, source="idp_group")
            self.store.record_event("grant", None, scope.id, "role_binding", binding.binding_id, "allow", "idp_group")
        for binding in held:
            if (binding.role, binding.scope) not in wanted:
                self.store.revoke_binding(binding.binding_id, actor)
                self.store.record_event("revoke", None, binding.scope.id, "role_binding", binding.binding_id,
                                        "allow", "idp_group")

    def _memberships(self, principal: Principal) -> tuple[list[Organization], list[str]]:
        now = self.store.clock()
        held: list[Binding] = [b for b in self.store.bindings_for(principal.principal_id) if b.effective(now)]
        platform_roles = sorted({b.role for b in held if b.scope.type is ScopeType.PLATFORM})
        if platform_roles:                                  # platform roles reach every organization
            orgs, _ = self.store.list_orgs(limit=500)
        else:
            ids = sorted({b.scope.id for b in held if b.scope.type is ScopeType.ORG and b.scope.id})
            orgs = [o for o in (self.store.get_org(i) for i in ids) if o is not None]
        return [o for o in orgs if o.active or platform_roles], platform_roles

    @staticmethod
    def _default_org(orgs: Sequence[Organization], platform_roles: Sequence[str]) -> Organization | None:
        if not orgs:
            return None
        return next((o for o in orgs if o.org_id == DEFAULT_ORG_ID), orgs[0])

    # --------------------------------------------------------------- resolve
    def resolve(self, token: str | None) -> SessionContext | None:
        """The session behind a cookie, or None (no cookie, unknown, expired, idle, revoked, disabled)."""
        if not token:
            return None
        session = self.store.get_session(hash_token(token))
        now = self.store.clock()
        if session is None or not session.valid(now, self.idle):
            return None
        principal = self.store.get_principal(session.principal_id)
        if principal is None or not principal.active:
            return None
        orgs, platform_roles = self._memberships(principal)
        active = next((o for o in orgs if o.org_id == session.active_org_id), None)
        if active is None and orgs:
            active = self._default_org(orgs, platform_roles)
        if now - session.last_seen_at >= TOUCH_EVERY:
            self.store.touch_session(session.session_hash)
        return SessionContext(principal, session, active, tuple(orgs), tuple(platform_roles))

    def switch_org(self, ctx: SessionContext, org_id: str) -> SessionContext:
        org = next((o for o in ctx.orgs if o.org_id == org_id), None)
        if org is None:
            raise NoOrgAccess(f"not a member of organization {org_id!r}")
        self.store.touch_session(ctx.session.session_hash, active_org_id=org_id)
        self.store.record_event("switch_org", ctx.principal.principal_id, org_id, "session", None, "allow")
        return SessionContext(ctx.principal, ctx.session, org, ctx.orgs, ctx.platform_roles)

    def sign_out(self, token: str | None) -> None:
        if not token:
            return
        session = self.store.get_session(hash_token(token))
        if session is None:
            return
        self.store.revoke_session(session.session_hash)
        self.store.record_event("sign_out", session.principal_id, session.active_org_id, "session", None, "allow")

    # ------------------------------------------------------------------- /me
    def me(self, ctx: SessionContext | None, mode: str) -> dict:
        if ctx is None:
            return {"signed_in": False, "access_mode": mode}
        perms: EffectivePermissions = self.authorizer.permissions(ctx.principal, ctx.org_id)
        p = ctx.principal
        return {"signed_in": True, "access_mode": mode,
                "principal": {"principal_id": p.principal_id, "display_name": p.display_name, "email": p.email,
                              "kind": p.kind.value},
                "active_org": ctx.active_org.as_dict() if ctx.active_org else None,
                "orgs": [o.as_dict() for o in ctx.orgs],
                "platform_roles": list(ctx.platform_roles),
                "roles": list(perms.roles), "permissions": perms.as_dict()}

    def require(self, ctx: SessionContext | None) -> SessionContext:
        if ctx is None:
            raise NotSignedIn("sign in to continue")
        return ctx


