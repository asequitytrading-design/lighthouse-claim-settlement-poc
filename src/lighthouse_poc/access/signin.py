"""Sign-in: verified identity -> principal, group roles, session (ADR-028, item AC3).

    1. find the principal by (issuer, subject); else link a person added before their first sign-in (``invited``)
       by e-mail, only when the provider vouches for the address (UM-D2); else create one (just in time)
    2. refresh e-mail, name and last sign-in
    3. refuse a disabled principal
    4. sync the roles that come from identity-provider groups (idp_group_mapping; source idp_group); a group never
       gives a role in another organization than the person's home (UM-D10)
    5. bootstrap the first superadmin when the identity is listed in access.bootstrap_superadmins
    6. refuse when the principal has no org and no platform role (catalogued notice)
    7. pick the active org, issue a session (random opaque ID; only its SHA-256 is stored), audit

The session cookie holds the opaque ID; every request resolves it here. Sessions end at their absolute
expiry, after ``idle_minutes`` without use, on sign-out, or when the principal is disabled.
"""

from __future__ import annotations

import hashlib
import secrets
import threading
from dataclasses import dataclass
from datetime import timedelta
from typing import Sequence

from .authorizer import Authorizer
from .errors import AccessError, NotSignedIn
from .model import DEFAULT_ORG_ID, Binding, Principal, Scope, ScopeType
from .people import INVITED, email_key
from .policy import EffectivePermissions
from .providers import VerifiedIdentity
from .store import AccessStore, Organization, ResolvedSession, SessionRecord

TOUCH_EVERY = timedelta(seconds=60)


class SignInRefused(AccessError):
    """The identity is valid but may not use the platform (disabled, or no organization)."""

    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason


class EmailNotVerified(SignInRefused):
    """A person was added with this address, and the identity provider does not vouch for it (UM-D2)."""

    def __init__(self):
        super().__init__("email_not_verified", "the identity provider has not verified this e-mail address")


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
    def __init__(
        self,
        store: AccessStore,
        authorizer: Authorizer,
        session_hours: float = 8.0,
        idle_minutes: float = 60.0,
        bootstrap: Sequence[str] = (),
    ):
        self.store, self.authorizer = store, authorizer
        self.lifetime = timedelta(hours=session_hours)
        self.idle = timedelta(minutes=idle_minutes)
        self.bootstrap = {b.strip().lower() for b in bootstrap if b.strip()}
        self._touched: dict[str, object] = {}  # session -> when this process last wrote its last-seen time (PF3)
        self._touch_lock = threading.Lock()

    # ---------------------------------------------------------------- sign in
    def sign_in(self, identity: VerifiedIdentity, request_id: str | None = None) -> tuple[str, SessionContext]:
        principal = self.store.find_by_identity(identity.issuer, identity.subject)
        if principal is None:
            principal = self._first_sign_in(identity, request_id)
        principal = Principal(
            principal.principal_id,
            principal.kind,
            identity.email or principal.email,
            identity.display_name or principal.display_name,
            principal.active,
            principal.status,
            principal.home_org_id,
            principal.last_sign_in_at,
        )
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
        session = self.store.create_session(
            hash_token(token),
            principal.principal_id,
            active.org_id if active else None,
            identity.provider,
            self.store.clock() + self.lifetime,
        )
        self.store.record_event(
            "sign_in",
            principal.principal_id,
            active.org_id if active else None,
            "session",
            None,
            "allow",
            identity.provider,
            request_id,
        )
        return token, SessionContext(principal, session, active, tuple(orgs), tuple(platform_roles))

    def _first_sign_in(self, identity: VerifiedIdentity, request_id: str | None) -> Principal:
        """Link the identity to the person an admin added (``invited``), or create a principal just in time.
        Only a vouched-for address links or claims an address: otherwise anyone could take over an invitation."""
        key = email_key(identity.email)
        invited = [p for p in self.store.find_by_email_key(key) if p.status == INVITED] if key else []
        if invited:
            person = invited[0]
            if not identity.email_verified:
                self.store.record_event(
                    "sign_in", person.principal_id, None, "session", None, "deny", "email_not_verified", request_id
                )
                raise EmailNotVerified()
            self.store.link_identity(identity.issuer, identity.subject, person.principal_id, identity.provider)
            self.store.activate_invited(person.principal_id)
            self.store.record_event(
                "person.link",
                person.principal_id,
                person.home_org_id,
                "principal",
                person.principal_id,
                "allow",
                identity.provider,
                request_id,
            )
            return self.store.get_principal(person.principal_id) or person
        claim = key if identity.email_verified and key and self.store.email_key_free(key) else None
        principal = self.store.create_principal(
            email=identity.email, display_name=identity.display_name, email_key=claim
        )
        self.store.link_identity(identity.issuer, identity.subject, principal.principal_id, identity.provider)
        return principal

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
        mapped group appears, revoked when it goes. Manually granted roles are never touched. A mapping into
        another organization than the person's home is not applied (UM-D10): recorded as ``other_org``."""
        wanted = {(m.role, m.scope()) for m in self.store.mappings_for_groups(identity.issuer, identity.groups)}
        held = [b for b in self.store.bindings_for(principal.principal_id) if b.source == "idp_group"]
        have = {(b.role, b.scope) for b in held}
        actor = f"idp:{identity.issuer}"
        home = self._home(principal, wanted)
        for role, scope in sorted(wanted - have, key=lambda x: (x[1].type.value, x[1].id or "", x[0])):
            if scope.type is ScopeType.ORG and self.store.get_org(scope.id) is None:
                continue  # mapping to an org that no longer exists
            if scope.type is ScopeType.ORG and home is not None and scope.id != home:
                self.store.record_event(
                    "grant",
                    principal.principal_id,
                    scope.id,
                    "role_binding",
                    f"{principal.principal_id}:{role}",
                    "deny",
                    "other_org",
                )
                continue
            binding = self.store.add_binding(principal.principal_id, role, scope, actor, source="idp_group")
            self.store.record_event("grant", None, scope.id, "role_binding", binding.binding_id, "allow", "idp_group")
        for binding in held:
            if (binding.role, binding.scope) not in wanted:
                self.store.revoke_binding(binding.binding_id, actor)
                self.store.record_event(
                    "revoke", None, binding.scope.id, "role_binding", binding.binding_id, "allow", "idp_group"
                )

    def _home(self, principal: Principal, wanted: set[tuple[str, Scope]]) -> str | None:
        """The person's home organization; set here when they have none yet: Platform Team when they hold or get a
        role there, else the organization of their oldest role, else of the first mapped group."""
        if principal.home_org_id:
            return principal.home_org_id
        now = self.store.clock()
        held = [
            b.scope.id
            for b in self.store.bindings_for(principal.principal_id)
            if b.scope.type is ScopeType.ORG and b.scope.id and b.effective(now)
        ]
        mapped = sorted(s.id for _, s in wanted if s.type is ScopeType.ORG and s.id and self.store.get_org(s.id))
        candidates = held or mapped
        if not candidates:
            return None
        home = DEFAULT_ORG_ID if DEFAULT_ORG_ID in candidates else candidates[0]
        self.store.set_home_org(principal.principal_id, home)
        return home

    def _memberships(
        self, principal: Principal, resolved: "ResolvedSession | None" = None
    ) -> tuple[list[Organization], list[str]]:
        """Organizations and platform roles of a person. With ``resolved`` (the joined session lookup) their bindings and
        the organizations those name are already read: only a person with a platform role needs another read, the
        list of every organization (without counting them)."""
        now = self.store.clock()
        bindings = resolved.bindings if resolved else self.store.bindings_for(principal.principal_id)
        held: list[Binding] = [b for b in bindings if b.effective(now)]
        platform_roles = sorted({b.role for b in held if b.scope.type is ScopeType.PLATFORM})
        if platform_roles:  # platform roles reach every organization
            orgs, _ = self.store.list_orgs(limit=500, count=False)
        else:
            ids = sorted({b.scope.id for b in held if b.scope.type is ScopeType.ORG and b.scope.id})
            read = resolved.orgs.get if resolved else self.store.get_org
            orgs = [o for o in (read(i) for i in ids) if o is not None]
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
        resolved = self.store.resolve_session(hash_token(token))  # session, person, bindings, organizations: one read
        now = self.store.clock()
        if resolved is None or not resolved.session.valid(now, self.idle):
            return None
        session, principal = resolved.session, resolved.principal
        if not principal.active:
            return None
        orgs, platform_roles = self._memberships(principal, resolved)
        active = next((o for o in orgs if o.org_id == session.active_org_id), None)
        if active is None and orgs:
            active = self._default_org(orgs, platform_roles)
        if now - session.last_seen_at >= TOUCH_EVERY and self._claim_touch(session.session_hash):
            try:
                self.store.touch_session(session.session_hash, only_if_older_than=now - TOUCH_EVERY)
            except Exception:
                self._release_touch(session.session_hash)  # the write failed: the next request tries again
                raise
        return SessionContext(principal, session, active, tuple(orgs), tuple(platform_roles))

    def _claim_touch(self, session_hash: str) -> bool:
        """True for the one request of this process that writes the session's last-seen time in this interval (PF3):
        requests that arrive together with a stale value do not each write it. The write itself is also conditional
        (``only_if_older_than``), so another process cannot repeat it either. Idle expiry is unchanged: the stored time
        is at most one interval behind a person who is using the app."""
        now = self.store.clock()  # the store's clock, as the idle limit is measured: one clock for both
        with self._touch_lock:
            last = self._touched.get(session_hash)
            if last is not None and timedelta(0) <= now - last < TOUCH_EVERY:  # a clock set back lets the write through
                return False
            self._touched[session_hash] = now
            if len(self._touched) > 5000:  # forget sessions not seen for a while: the dict stays small
                self._touched = {h: t for h, t in self._touched.items() if timedelta(0) <= now - t < TOUCH_EVERY}
        return True

    def _release_touch(self, session_hash: str) -> None:
        with self._touch_lock:
            self._touched.pop(session_hash, None)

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
        return {
            "signed_in": True,
            "access_mode": mode,
            "principal": {
                "principal_id": p.principal_id,
                "display_name": p.display_name,
                "email": p.email,
                "kind": p.kind.value,
            },
            "active_org": ctx.active_org.as_dict() if ctx.active_org else None,
            "orgs": [o.as_dict() for o in ctx.orgs],
            "platform_roles": list(ctx.platform_roles),
            "roles": list(perms.roles),
            "permissions": perms.as_dict(),
        }

    def require(self, ctx: SessionContext | None) -> SessionContext:
        if ctx is None:
            raise NotSignedIn("sign in to continue")
        return ctx
