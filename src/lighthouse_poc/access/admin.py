"""Access administration: organizations, people, role grants and revokes, moves (ADR-028, items UM2, UM4).

Every change goes through the fixed rules (``BindingRules``: self-change, grantable roles, last admin)
and the authorizer (``org.create``, ``org.manage``), and is written to the access audit. The API and
pages of item AC6 call this service; nothing writes bindings around it.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Iterable, Sequence

from .authorizer import Authorizer
from .catalog import ORG_ADMIN_ROLE
from .errors import AccessError, BindingChangeRefused, PermissionDenied
from .model import DEFAULT_ORG_ID, Binding, Decision, Principal, PrincipalKind, Resource, Scope, ScopeType
from .moves import MovePlan, PersonMover
from .names import DefaultOrgLocked
from .people import (
    ACTIVE,
    INVITED,
    SUSPENDED,
    EmailTaken,
    PeopleManagedByOrgAdmin,
    PersonInOtherOrg,
    PersonInvalid,
    PersonNotFound,
    PersonNotInvited,
    email_key,
    validate_email,
    validate_person_name,
)
from .policy import BindingRules, RbacPolicyEngine, would_leave_no_admin
from .store import AccessStore, Organization, OrgNotFound

LOG = logging.getLogger("lighthouse_poc.access.admin")
PLATFORM_PEOPLE_ROLES = ("superadmin", "auditor")


def holds_platform_role(bindings: Iterable[Binding], now: datetime) -> bool:
    """Whether a person holds a platform role in force (superadmin, auditor): such a person is managed by
    superadmins only (UM-D6). The guard below and the People rows (X-58) both ask this, so the screen and the
    server agree."""
    return any(b.scope.type is ScopeType.PLATFORM and b.effective(now) for b in bindings)


@dataclass(frozen=True)
class PersonChange:
    """The outcome of adding or editing a person: who, and what happened (log-safe labels, no e-mail)."""

    principal: Principal
    outcome: str  # invited | added_existing | roles_added | updated | unchanged


class AccessAdmin:
    def __init__(self, store: AccessStore, authorizer: Authorizer):
        self.store = store
        self.authorizer = authorizer
        engine = (
            authorizer.engine
            if isinstance(authorizer.engine, RbacPolicyEngine)
            else RbacPolicyEngine(authorizer.catalog)
        )
        self.rules = BindingRules(authorizer.catalog, engine)

    def _actor_bindings(self, actor: Principal | None):
        return self.store.bindings_for(actor.principal_id) if actor else []

    def _audit(
        self,
        action: str,
        actor: Principal | None,
        org_id: str | None,
        target_type: str,
        target_id: str | None,
        outcome: str,
        reason: str | None = None,
    ) -> None:
        self.store.record_event(
            action, actor.principal_id if actor else None, org_id, target_type, target_id, outcome, reason
        )

    @staticmethod
    def _org_of(scope: Scope, resource: Resource | None) -> str | None:
        if scope.type is ScopeType.ORG:
            return scope.id
        return resource.org_id if resource else None

    # ---------------------------------------------------------- organizations
    def create_org(self, actor: Principal | None, slug: str, name: str) -> Organization:
        self.authorizer.require(actor, "org.create", Resource.platform())
        org = self.store.create_org(slug, name, actor.principal_id if actor else "system")
        self._audit("org.create", actor, org.org_id, "org", org.org_id, "allow")
        return org

    def rename_org(self, actor: Principal | None, org_id: str, name: str) -> Organization:
        """Change the display name (UM1). Platform Team is locked for everyone (UM-D5); names are unique (UM-D4).
        Another organization's admin gets "not found", not "denied": its existence is not shown."""
        org = self.store.require_org(org_id)
        if not self.authorizer.allows(actor, "org.view", org.as_resource()):
            raise OrgNotFound(f"organization {org_id!r} does not exist")
        self.authorizer.require(actor, "org.rename", org.as_resource())
        if org_id == DEFAULT_ORG_ID:
            self._audit("org.rename", actor, org_id, "org", org_id, "deny", "default_org_locked")
            raise DefaultOrgLocked("Platform Team cannot be renamed")
        try:
            self.store.rename_org(org_id, name)
        except AccessError as exc:
            self._audit("org.rename", actor, org_id, "org", org_id, "deny", type(exc).__name__)
            raise
        self._audit("org.rename", actor, org_id, "org", org_id, "allow")  # IDs only: no old or new name
        return self.store.require_org(org_id)

    def set_org_status(self, actor: Principal | None, org_id: str, status: str) -> None:
        org = self.store.require_org(org_id)
        self.authorizer.require(actor, "org.manage", org.as_resource())
        if org_id == DEFAULT_ORG_ID and status != "active":
            self._audit("org.manage", actor, org_id, "org", org_id, "deny", "default_org_locked")
            raise DefaultOrgLocked("Platform Team cannot be suspended")
        self.store.set_org_status(org_id, status)
        self._audit("org.manage", actor, org_id, "org", org_id, "allow", f"status={status}")

    def set_org_self_approval(self, actor: Principal | None, org_id: str, value: str) -> None:
        """Allow or block authors approving their own work in the org (AC-D11, ADR-029)."""
        org = self.store.require_org(org_id)
        self.authorizer.require(actor, "org.settings.manage", org.as_resource())
        self.store.set_org_self_approval(org_id, value)
        self._audit("org.settings.manage", actor, org_id, "org", org_id, "allow", f"self_approval={value}")

    # --------------------------------------------------------------- bindings
    def grant(
        self,
        actor: Principal | None,
        principal_id: str,
        role: str,
        scope: Scope,
        expires_at: datetime | None = None,
        resource: Resource | None = None,
    ) -> Binding:
        org_id = self._org_of(scope, resource)
        if org_id:
            self.store.require_org(org_id)
        try:
            self.rules.check_grant(
                actor, self._actor_bindings(actor), principal_id, role, scope, self.store.clock(), resource
            )
        except BindingChangeRefused as exc:
            self._audit("grant", actor, org_id, "role_binding", f"{principal_id}:{role}", "deny", exc.rule)
            raise
        binding = self.store.add_binding(principal_id, role, scope, actor.principal_id, expires_at=expires_at)
        self._audit("grant", actor, org_id, "role_binding", binding.binding_id, "allow", role)
        return binding

    def revoke(self, actor: Principal | None, binding_id: str, resource: Resource | None = None) -> None:
        binding = self._live_binding(binding_id)
        org_id = self._org_of(binding.scope, resource)
        try:
            self._check_revoke(actor, binding, resource)
        except BindingChangeRefused as exc:
            self._audit("revoke", actor, org_id, "role_binding", binding_id, "deny", exc.rule)
            raise
        self.store.revoke_binding(binding_id, actor.principal_id)
        self._audit("revoke", actor, org_id, "role_binding", binding_id, "allow", binding.role)

    def revocable(self, actor: Principal | None, binding_id: str) -> Binding:
        """The binding when ``actor`` may revoke it; else ``BindingChangeRefused``, as ``revoke`` would. Changes nothing."""
        binding = self._live_binding(binding_id)
        self._check_revoke(actor, binding, None)
        return binding

    def _live_binding(self, binding_id: str) -> Binding:
        binding = self.store.get_binding(binding_id)
        if binding is None or binding.revoked_at is not None:
            raise BindingChangeRefused("not_found", "this role binding does not exist or is already revoked")
        return binding

    def _check_revoke(self, actor: Principal | None, binding: Binding, resource: Resource | None) -> None:
        self.rules.check_revoke(
            actor,
            self._actor_bindings(actor),
            binding,
            self.store.bindings_in_scope(binding.scope),
            self.store.clock(),
            resource,
        )

    def create_service_principal(
        self, actor: Principal | None, org_id: str, name: str, role: str = "developer"
    ) -> tuple[Principal, Binding]:
        """A non-human principal for jobs and CI in one organization (AC10): owned by the org admin who
        creates it, holding one org role. It signs in by ID (``LIGHTHOUSE_PRINCIPAL_ID``), never with a
        password; disabling it ends its access at once."""
        org = self.store.require_org(org_id)
        self.authorizer.require(actor, "org.member.manage", org.as_resource())
        if not (name or "").strip() or len(name) > 100:
            raise AccessError("a service principal needs a name of 1-100 characters")
        principal = self.store.create_principal(
            PrincipalKind.SERVICE,
            display_name=name.strip(),
            home_org_id=org_id,
            owner_principal_id=actor.principal_id if actor else None,
        )
        binding = self.grant(actor, principal.principal_id, role, Scope.org(org_id))
        self._audit("service_principal.create", actor, org_id, "principal", principal.principal_id, "allow")
        return principal, binding

    def add_mapping(self, actor: Principal | None, issuer: str, group: str, org_id: str | None, role: str):
        """Map an identity-provider group to a role (org scope; platform scope for superadmins only)."""
        definition = self.authorizer.catalog.role(role)
        if definition is None or definition.scope.value != ("org" if org_id else "platform"):
            raise AccessError(f"{role!r} is not an {'organization' if org_id else 'platform'} role")
        if org_id:
            self.authorizer.require(actor, "org.member.manage", self.store.require_org(org_id).as_resource())
        else:
            self.authorizer.require(actor, "access.grant.any", Resource.platform())
        if not (group or "").strip() or not (issuer or "").strip():
            raise AccessError("a group mapping needs the identity provider and the group name")
        mapping = self.store.add_mapping(
            issuer.strip(), group.strip(), org_id, role, actor.principal_id if actor else "system"
        )
        self._audit("mapping.add", actor, org_id, "idp_group_mapping", mapping.mapping_id, "allow", role)
        return mapping

    def remove_mapping(self, actor: Principal | None, mapping_id: str, org_id: str | None) -> None:
        if org_id:
            self.authorizer.require(actor, "org.member.manage", self.store.require_org(org_id).as_resource())
        else:
            self.authorizer.require(actor, "access.grant.any", Resource.platform())
        if not any(m.mapping_id == mapping_id for m in self.store.mappings_for_org(org_id)):
            raise BindingChangeRefused("not_found", "this group mapping does not exist in the organization")
        self.store.remove_mapping(mapping_id)
        self._audit("mapping.remove", actor, org_id, "idp_group_mapping", mapping_id, "allow")

    def bootstrap_superadmin(self, principal_id: str) -> Binding | None:
        """First superadmin of a platform (``access.bootstrap_superadmins`` in config/workspace.yaml, at
        first sign-in, item AC3). Does nothing once any superadmin exists: later ones are granted."""
        if any(
            b.role == "superadmin" and b.effective(self.store.clock())
            for b in self.store.bindings_in_scope(Scope.platform())
        ):
            return None
        binding = self.store.add_binding(principal_id, "superadmin", Scope.platform(), "bootstrap", source="bootstrap")
        self.store.record_event("grant", None, None, "role_binding", binding.binding_id, "allow", "bootstrap")
        return binding

    # ------------------------------------------------------------- principals
    def set_principal_active(self, actor: Principal | None, principal_id: str, active: bool) -> None:
        """Disable (or enable) a principal. Disabling ends their sessions and is refused when it would
        leave an org without an org admin or the platform without a superadmin."""
        if actor is None or actor.principal_id == principal_id:
            raise BindingChangeRefused("self_change", "nobody disables or enables themselves")
        held = self.store.bindings_for(principal_id)
        orgs = sorted({b.scope.id for b in held if b.scope.type is ScopeType.ORG and b.scope.id})
        targets = [self.store.require_org(o).as_resource() for o in orgs] or [Resource.platform()]
        for target in targets:
            self.authorizer.require(actor, "org.member.manage", target)
        if not active:
            now = self.store.clock()
            for binding in held:
                if would_leave_no_admin(self.store.bindings_in_scope(binding.scope), binding, now):
                    self._audit(
                        "principal.disable", actor, binding.scope.id, "principal", principal_id, "deny", "last_admin"
                    )
                    raise BindingChangeRefused("last_admin", "this principal is the last administrator of its scope")
        self.store.set_principal_active(principal_id, active)
        self._audit(
            "principal.enable" if active else "principal.disable", actor, None, "principal", principal_id, "allow"
        )

    # ----------------------------------------------------------------- people (UM2)
    def visible_org(self, actor: Principal | None, org_id: str) -> Organization:
        """The org, or "not found" when the actor may not even see it (no hint that it exists)."""
        org = self.store.require_org(org_id)
        if not self.authorizer.allows(actor, "org.view", org.as_resource()):
            raise OrgNotFound(f"organization {org_id!r} does not exist")
        return org

    def _person_in(self, org_id: str, principal_id: str) -> Principal:
        """A person of this org: their home is here, or they hold a role here. Anyone else: not found (IDOR)."""
        person = self.store.get_principal(principal_id)
        if person is None or not (
            person.home_org_id == org_id
            or any(b.scope == Scope.org(org_id) for b in self.store.bindings_for(principal_id))
        ):
            raise PersonNotFound("no such person in this organization")
        return person

    def _org_admin_of(self, actor: Principal, org_id: str) -> bool:
        now = self.store.clock()
        return actor.active and any(
            b.scope == Scope.org(org_id)
            and b.effective(now)
            and (role := self.authorizer.catalog.role(b.role)) is not None
            and "org.member.manage" in role.permissions
            for b in self.store.bindings_for(actor.principal_id)
        )

    def has_active_org_admin(self, org_id: str) -> bool:
        now = self.store.clock()
        for binding in self.store.bindings_in_scope(Scope.org(org_id)):
            if binding.role == ORG_ADMIN_ROLE and binding.effective(now):
                person = self.store.get_principal(binding.principal_id)
                if person is not None and person.active:
                    return True
        return False

    def people_manager(self, actor: Principal | None, org: Organization, suspending: bool = False) -> str:
        """Who manages the people of an org (UM-D6): its org admins; a holder of ``access.override`` (the superadmin,
        ADR-045) everywhere; another holder of ``access.grant.any`` where it has no active org admin, and suspending. Returns the rule (``org_admin`` | ``org_without_admin`` | ``superadmin_suspend``)."""
        if actor is None:
            self.authorizer.require(actor, "org.member.manage", org.as_resource())
        if self._org_admin_of(actor, org.org_id) and org.active:
            return "org_admin"
        if self.authorizer.allows(actor, "access.override", Resource.platform()):  # ADR-045: everywhere
            return "org_admin" if self.has_active_org_admin(org.org_id) else "org_without_admin"
        if self.authorizer.allows(actor, "access.grant.any", Resource.platform()):
            if suspending:
                return "superadmin_suspend"
            if not self.has_active_org_admin(org.org_id):
                return "org_without_admin"
            raise PeopleManagedByOrgAdmin("the organization's admins manage its people")
        raise PermissionDenied(
            Decision(
                False,
                "org.member.manage",
                "no_role",
                "only an org admin of this organization manages its people",
                actor.principal_id,
                org.org_id,
            )
        )

    def _platform_person_guard(self, actor: Principal | None, person: Principal) -> None:
        """A person holding a platform role (superadmin, auditor) is managed by superadmins only (UM-D6): an org admin
        of their home organization neither edits, suspends, reactivates nor removes them."""
        if holds_platform_role(
            self.store.bindings_for(person.principal_id), self.store.clock()
        ) and not self.authorizer.allows(actor, "access.grant.any", Resource.platform()):
            raise PermissionDenied(
                Decision(
                    False,
                    "access.grant.any",
                    "platform_person",
                    "people with a platform role are managed by superadmins",
                    actor.principal_id if actor else None,
                    person.home_org_id,
                )
            )

    def _org_roles(self, roles: Sequence[str]) -> list[str]:
        """At least one, each an organization role of the catalogue (UM-D7); platform roles are refused here."""
        wanted = sorted(set(roles))
        if not wanted:
            raise BindingChangeRefused("no_role", "choose at least one role")
        for name in wanted:
            role = self.authorizer.catalog.role(name)
            if role is None:
                raise BindingChangeRefused("unknown_role", f"role {name!r} is not in the catalog")
            if role.scope is not ScopeType.ORG:
                raise BindingChangeRefused(
                    "not_grantable", "platform roles are given on Platform roles, by superadmins"
                )
        return wanted

    def _check_grants(self, actor: Principal, target_id: str, roles: Sequence[str], scope: Scope) -> None:
        now, held = self.store.clock(), self._actor_bindings(actor)
        for role in roles:
            self.rules.check_grant(actor, held, target_id, role, scope, now)

    def _refuse(
        self, action: str, actor: Principal | None, org_id: str | None, target: str | None, exc: Exception
    ) -> None:
        decision = getattr(exc, "decision", None)  # PermissionDenied keeps its rule here (e.g. platform_person, X-58)
        reason = getattr(exc, "rule", None) or getattr(decision, "rule", None) or type(exc).__name__
        self._audit(action, actor, org_id, "principal", target, "deny", reason)
        LOG.info(
            "person_change_refused",
            extra={"action": action, "reason": reason, "org_id": org_id, "principal_id": target},
        )

    def add_person(
        self, actor: Principal | None, org_id: str, email: str, display_name: str, roles: Sequence[str]
    ) -> PersonChange:
        """Add a person to an organization, before or after their first sign-in (UM-D1 to UM-D3, UM-D6, UM-D7)."""
        org = self.visible_org(actor, org_id)
        try:
            self.people_manager(actor, org)
            address, name, wanted = validate_email(email), validate_person_name(display_name), self._org_roles(roles)
            self._check_grants(actor, "(new person)", wanted, Scope.org(org_id))
        except (AccessError, PermissionDenied) as exc:
            self._refuse("person.add", actor, org_id, None, exc)
            raise
        for _ in range(2):  # a second pass when another add took the address meanwhile
            try:
                return self._add_person(actor, org, address, name, wanted)
            except EmailTaken:
                continue
        raise EmailTaken("another person was added with this e-mail address at the same moment")

    def _belongs_here(self, person: Principal, org_id: str) -> bool:
        """The person's home is this org, or they have none yet and hold nothing elsewhere (UM-D3)."""
        return person.home_org_id == org_id or (
            person.home_org_id is None
            and (not self.store.org_ids_of(person.principal_id) or org_id in self.store.org_ids_of(person.principal_id))
        )

    def _adds_themselves(self, actor: Principal | None, person: Principal) -> bool:
        """ADR-045: a holder of ``access.override`` takes org roles in any organization for themselves (one
        organization per person, UM-D1, holds for everybody else)."""
        return (
            actor is not None
            and actor.principal_id == person.principal_id
            and self.authorizer.allows(actor, "access.override", Resource.platform())
        )

    def plan_person(
        self, actor: Principal, org: Organization, email: str, display_name: str, roles: Sequence[str]
    ) -> str:
        """What ``add_person`` would do for this row, with the same checks and no write (item UM3): ``add``,
        ``update roles`` or ``unchanged``; raises what ``add_person`` would raise."""
        address, _ = validate_email(email), validate_person_name(display_name)
        wanted = self._org_roles(roles)
        existing = self.store.find_by_email_key(email_key(address))
        if not existing:
            self._check_grants(actor, "(new person)", wanted, Scope.org(org.org_id))
            return "add"
        person = existing[0]
        if not self._belongs_here(person, org.org_id) and not self._adds_themselves(actor, person):
            raise PersonInOtherOrg("this e-mail address belongs to a person of another organization")
        self._platform_person_guard(actor, person)
        now = self.store.clock()
        held = {
            b.role
            for b in self.store.bindings_for(person.principal_id)
            if b.scope == Scope.org(org.org_id) and b.effective(now)
        }
        added = [r for r in wanted if r not in held]
        if not added:
            return "unchanged"
        self._check_grants(actor, person.principal_id, added, Scope.org(org.org_id))
        return "update roles"

    def _add_person(
        self, actor: Principal, org: Organization, address: str, name: str, roles: list[str]
    ) -> PersonChange:
        key = email_key(address)
        existing = self.store.find_by_email_key(key)
        if existing:
            person = existing[0]
            if not self._belongs_here(person, org.org_id) and not self._adds_themselves(actor, person):
                grant_any = self.authorizer.allows(actor, "access.grant.any", Resource.platform())
                other = self.store.get_org(person.home_org_id) if person.home_org_id else None
                exc = PersonInOtherOrg(
                    "this e-mail address belongs to a person of another organization",
                    (other.name if other else "another organization") if grant_any else None,
                )
                self._refuse("person.add", actor, org.org_id, person.principal_id, exc)
                LOG.info("person_in_other_org", extra={"org_id": org.org_id, "principal_id": person.principal_id})
                raise exc
            try:
                self._platform_person_guard(actor, person)  # UM-D6: platform people, superadmins only
            except PermissionDenied as exc:
                self._refuse("person.add", actor, org.org_id, person.principal_id, exc)
                raise
            if person.home_org_id is None:
                self.store.set_home_org(person.principal_id, org.org_id)
            held = {
                b.role
                for b in self.store.bindings_for(person.principal_id)
                if b.scope == Scope.org(org.org_id) and b.effective(self.store.clock())
            }
            added = [r for r in roles if r not in held]
            for role in added:
                self.grant(actor, person.principal_id, role, Scope.org(org.org_id))
            outcome = "roles_added" if added else "unchanged"
            self._audit("person.add", actor, org.org_id, "principal", person.principal_id, "allow", outcome)
            return PersonChange(self.store.get_principal(person.principal_id) or person, outcome)
        person = self.store.create_principal(
            email=address, display_name=name, home_org_id=org.org_id, status=INVITED, email_key=key
        )
        for role in roles:
            self.grant(actor, person.principal_id, role, Scope.org(org.org_id))
        self._audit("person.add", actor, org.org_id, "principal", person.principal_id, "allow", "invited")
        LOG.info(
            "person_added",
            extra={"org_id": org.org_id, "principal_id": person.principal_id, "status": INVITED, "roles": len(roles)},
        )
        return PersonChange(person, "invited")

    def edit_person(
        self,
        actor: Principal | None,
        org_id: str,
        principal_id: str,
        display_name: str,
        roles: Sequence[str],
        email: str | None = None,
    ) -> PersonChange:
        """Name and manual org roles of a person in this org (group roles stay as the groups say); the e-mail only
        while they are invited. Never their organization (UM-D1)."""
        org = self.visible_org(actor, org_id)
        person = self._person_in(org_id, principal_id)
        try:
            if (
                actor is not None
                and actor.principal_id == principal_id
                and not self.authorizer.allows(actor, "access.override", Resource.platform())
            ):
                raise BindingChangeRefused("self_change", "nobody changes their own roles")
            self.people_manager(actor, org)
            self._platform_person_guard(actor, person)
            name, wanted = validate_person_name(display_name), self._org_roles(roles)
            new_email = new_key = None
            if email is not None and email_key(email) != email_key(person.email):
                if person.status != INVITED:
                    raise PersonNotInvited(
                        "the e-mail address of a person who signed in comes from the identity provider"
                    )
                new_email = validate_email(email)
                new_key = email_key(new_email)
                if not self.store.email_key_free(new_key, principal_id):
                    raise PersonInOtherOrg("this e-mail address belongs to another person")
            now = self.store.clock()
            manual = [
                b
                for b in self.store.bindings_for(principal_id)
                if b.scope == Scope.org(org_id) and b.source != "idp_group" and b.effective(now)
            ]
            have = {b.role for b in manual}
            grants = [r for r in wanted if r not in have]
            revokes = [b for b in manual if b.role not in wanted]
            self._check_grants(actor, principal_id, grants, Scope.org(org_id))
            in_scope = self.store.bindings_in_scope(Scope.org(org_id))
            for binding in revokes:
                self.rules.check_revoke(actor, self._actor_bindings(actor), binding, in_scope, now)
        except (AccessError, PermissionDenied) as exc:
            self._refuse("person.edit", actor, org_id, principal_id, exc)
            raise
        self.store.update_person(principal_id, name, new_email, new_key)
        for role in grants:
            self.grant(actor, principal_id, role, Scope.org(org_id))
        for binding in revokes:
            self.revoke(actor, binding.binding_id)
        outcome = "updated" if (grants or revokes or new_email or name != person.display_name) else "unchanged"
        self._audit("person.edit", actor, org_id, "principal", principal_id, "allow", outcome)
        return PersonChange(self.store.get_principal(principal_id) or person, outcome)

    def _status_blocker(self, actor: Principal | None, person: Principal) -> BindingChangeRefused | None:
        if actor is not None and actor.principal_id == person.principal_id:
            return BindingChangeRefused("self_change", "nobody suspends or reactivates themselves")
        now = self.store.clock()
        for binding in self.store.bindings_for(person.principal_id):
            if would_leave_no_admin(self.store.bindings_in_scope(binding.scope), binding, now):
                return BindingChangeRefused(
                    "last_admin",
                    "this person is the last administrator of "
                    + ("the platform" if binding.scope.type is ScopeType.PLATFORM else "the organization"),
                )
        return None

    def set_person_status(self, actor: Principal | None, org_id: str, principal_id: str, status: str) -> Principal:
        """Suspend (sessions end at once; roles, prompts and history stay) or reactivate (UM-D9)."""
        if status not in (ACTIVE, SUSPENDED):
            raise PersonInvalid("status is active or suspended")
        org = self.visible_org(actor, org_id)
        person = self._person_in(org_id, principal_id)
        action = "person.suspend" if status == SUSPENDED else "person.reactivate"
        try:
            self.people_manager(actor, org, suspending=status == SUSPENDED)
            self._platform_person_guard(actor, person)
            blocker = self._status_blocker(actor, person)
            if blocker is not None and (status == SUSPENDED or blocker.rule == "self_change"):
                raise blocker
        except (AccessError, PermissionDenied) as exc:
            self._refuse(action, actor, org_id, principal_id, exc)
            raise
        if status == SUSPENDED:
            self.store.set_principal_status(principal_id, SUSPENDED)
        elif person.status == SUSPENDED:  # back to where they were: invited until their first sign-in
            self.store.set_principal_status(principal_id, ACTIVE if person.last_sign_in_at else INVITED)
        self._audit(action, actor, org_id, "principal", principal_id, "allow")
        return self.store.get_principal(principal_id) or person

    def remove_invited(self, actor: Principal | None, org_id: str, principal_id: str) -> None:
        """A person who never signed in: nothing depends on them, so they can be removed (UM-D9)."""
        org = self.visible_org(actor, org_id)
        person = self._person_in(org_id, principal_id)
        try:
            self.people_manager(actor, org)
            self._platform_person_guard(actor, person)
            if person.status != INVITED:
                raise PersonNotInvited("only a person who never signed in is removed; suspend the others")
        except (AccessError, PermissionDenied) as exc:
            self._refuse("person.remove", actor, org_id, principal_id, exc)
            raise
        self.store.delete_principal(principal_id)
        self._audit("person.remove", actor, org_id, "principal", principal_id, "allow")

    def person_blockers(
        self, actor: Principal | None, org_id: str, principal_id: str, action: str
    ) -> tuple[Principal, list[str]]:
        """For the impact dialog: the person and why ``action`` (suspend | remove) cannot be done, with the checks
        of the action itself. Changes nothing."""
        org = self.visible_org(actor, org_id)
        person = self._person_in(org_id, principal_id)
        reasons: list[str] = []
        try:
            self.people_manager(actor, org, suspending=action == "suspend")
        except PeopleManagedByOrgAdmin:
            reasons.append("The organization's admins manage its people.")
        try:
            self._platform_person_guard(actor, person)
        except PermissionDenied:
            reasons.append("This person has a platform role, so only a superadmin manages them.")
        if action == "remove" and person.status != INVITED:
            reasons.append("This person has signed in, so their history refers to them.")
        blocker = self._status_blocker(actor, person)
        if blocker is not None and (action == "suspend" or blocker.rule == "self_change"):
            reasons.append(blocker.reason[0].upper() + blocker.reason[1:] + ".")
        return person, reasons

    def add_platform_person(self, actor: Principal | None, email: str, display_name: str, role: str) -> PersonChange:
        """A superadmin or auditor, added by a superadmin only; a new person's home is Platform Team."""
        try:
            self.authorizer.require(actor, "access.grant.any", Resource.platform())
            if role not in PLATFORM_PEOPLE_ROLES:
                raise BindingChangeRefused("not_grantable", "the platform roles are superadmin and auditor")
            address, name = validate_email(email), validate_person_name(display_name)
            self._check_grants(actor, "(new person)", [role], Scope.platform())
        except (AccessError, PermissionDenied) as exc:
            self._refuse("person.add", actor, None, None, exc)
            raise
        key = email_key(address)
        existing = self.store.find_by_email_key(key)
        if existing:
            person = existing[0]
            if any(
                b.role == role and b.scope.type is ScopeType.PLATFORM
                for b in self.store.bindings_for(person.principal_id)
            ):
                return PersonChange(person, "unchanged")
            self.grant(actor, person.principal_id, role, Scope.platform())
            self._audit("person.add", actor, None, "principal", person.principal_id, "allow", "roles_added")
            return PersonChange(person, "roles_added")
        try:
            person = self.store.create_principal(
                email=address, display_name=name, home_org_id=DEFAULT_ORG_ID, status=INVITED, email_key=key
            )
        except EmailTaken:
            return self.add_platform_person(actor, email, display_name, role)
        self.grant(actor, person.principal_id, role, Scope.platform())
        self._audit("person.add", actor, None, "principal", person.principal_id, "allow", "invited")
        return PersonChange(person, "invited")

    # ------------------------------------------------------------------ moves (UM4)
    def move_impact(self, actor: Principal | None, principal_id: str, to_org_id: str | None) -> MovePlan:
        """What moving this person would change and what stands in the way (UM-D12), before the form is filled in:
        the checks of the move itself. Changes nothing."""
        return PersonMover(self).plan(actor, principal_id, to_org_id, form=False)

    def move_person(
        self,
        actor: Principal | None,
        principal_id: str,
        to_org_id: str,
        roles: Sequence[str],
        new_owner_id: str | None,
        reason: str,
        from_org_id: str | None = None,
    ) -> Principal:
        """Move a person to another organization, superadmins only (UM-D12, ``access/moves.py``)."""
        return PersonMover(self).move(actor, principal_id, to_org_id, roles, new_owner_id, reason, from_org_id)

    def install_superadmins(self, entries: Sequence[str]) -> list[str]:
        """The default superadmins at installation (UM-D8): ``email:<address>`` entries of
        ``access.bootstrap_superadmins`` become invited people of Platform Team holding the platform role superadmin.
        Idempotent. Returns one outcome per entry (``created``, ``already there``, ``at first sign-in``), never the
        address."""
        outcomes = []
        for entry in entries:
            kind, _, value = entry.strip().partition(":")
            if kind.lower() != "email" or not value.strip():
                outcomes.append("at first sign-in")  # issuer|subject entries: nothing to create before it
                continue
            address = validate_email(value)
            key = email_key(address)
            found = self.store.find_by_email_key(key)
            person = (
                found[0]
                if found
                else self.store.create_principal(
                    email=address,
                    display_name=address.split("@", 1)[0],
                    home_org_id=DEFAULT_ORG_ID,
                    status=INVITED,
                    email_key=key,
                )
            )
            held = any(
                b.role == "superadmin" and b.scope.type is ScopeType.PLATFORM
                for b in self.store.bindings_for(person.principal_id)
            )
            if not held:
                binding = self.store.add_binding(
                    person.principal_id, "superadmin", Scope.platform(), "bootstrap", source="bootstrap"
                )
                self.store.record_event("grant", None, None, "role_binding", binding.binding_id, "allow", "bootstrap")
            outcomes.append("already there" if found and held else "created")
        return outcomes
