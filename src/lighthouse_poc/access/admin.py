"""Access administration: organizations, role grants and revokes, disabling principals (ADR-028).

Every change goes through the fixed rules (``BindingRules``: self-change, grantable roles, last admin)
and the authorizer (``org.create``, ``org.manage``), and is written to the access audit. The API and
pages of item AC6 call this service; nothing writes bindings around it.
"""
from __future__ import annotations

from datetime import datetime

from .authorizer import Authorizer
from .errors import AccessError, BindingChangeRefused
from .model import DEFAULT_ORG_ID, Binding, Principal, PrincipalKind, Resource, Scope, ScopeType
from .policy import BindingRules, RbacPolicyEngine, would_leave_no_admin
from .names import DefaultOrgLocked
from .store import AccessStore, Organization, OrgNotFound


class AccessAdmin:
    def __init__(self, store: AccessStore, authorizer: Authorizer):
        self.store = store
        self.authorizer = authorizer
        engine = authorizer.engine if isinstance(authorizer.engine, RbacPolicyEngine) else RbacPolicyEngine(authorizer.catalog)
        self.rules = BindingRules(authorizer.catalog, engine)

    def _actor_bindings(self, actor: Principal | None):
        return self.store.bindings_for(actor.principal_id) if actor else []

    def _audit(self, action: str, actor: Principal | None, org_id: str | None, target_type: str,
               target_id: str | None, outcome: str, reason: str | None = None) -> None:
        self.store.record_event(action, actor.principal_id if actor else None, org_id, target_type,
                                target_id, outcome, reason)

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
        self._audit("org.rename", actor, org_id, "org", org_id, "allow")        # IDs only: no old or new name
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
    def grant(self, actor: Principal | None, principal_id: str, role: str, scope: Scope,
              expires_at: datetime | None = None, resource: Resource | None = None) -> Binding:
        org_id = self._org_of(scope, resource)
        if org_id:
            self.store.require_org(org_id)
        try:
            self.rules.check_grant(actor, self._actor_bindings(actor), principal_id, role, scope,
                                   self.store.clock(), resource)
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
        self.rules.check_revoke(actor, self._actor_bindings(actor), binding,
                                self.store.bindings_in_scope(binding.scope), self.store.clock(), resource)

    def create_service_principal(self, actor: Principal | None, org_id: str, name: str,
                                 role: str = "developer") -> tuple[Principal, Binding]:
        """A non-human principal for jobs and CI in one organization (AC10): owned by the org admin who
        creates it, holding one org role. It signs in by ID (``LIGHTHOUSE_PRINCIPAL_ID``), never with a
        password; disabling it ends its access at once."""
        org = self.store.require_org(org_id)
        self.authorizer.require(actor, "org.member.manage", org.as_resource())
        if not (name or "").strip() or len(name) > 100:
            raise AccessError("a service principal needs a name of 1-100 characters")
        principal = self.store.create_principal(PrincipalKind.SERVICE, display_name=name.strip(), home_org_id=org_id,
                                                owner_principal_id=actor.principal_id if actor else None)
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
        mapping = self.store.add_mapping(issuer.strip(), group.strip(), org_id, role, actor.principal_id if actor else "system")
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
        if any(b.role == "superadmin" and b.effective(self.store.clock())
               for b in self.store.bindings_in_scope(Scope.platform())):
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
                    self._audit("principal.disable", actor, binding.scope.id, "principal", principal_id,
                                "deny", "last_admin")
                    raise BindingChangeRefused("last_admin", "this principal is the last administrator of its scope")
        self.store.set_principal_active(principal_id, active)
        self._audit("principal.enable" if active else "principal.disable", actor, None, "principal",
                    principal_id, "allow")
