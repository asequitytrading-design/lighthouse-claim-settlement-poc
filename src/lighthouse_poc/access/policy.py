"""Policy engine port and the RBAC engine (AC-D6), plus the fixed rules for changing bindings.

The engine is pure: it decides from a principal, their bindings, a permission and a resource. No
I/O, no clock of its own (``now`` is passed in), so every cell of the role matrix and every rule is
a table-driven test. OPA or Cedar can replace ``RbacPolicyEngine`` behind ``PolicyEngine``.

Fixed rules (docs/spec-access-control.md, not configurable):
  1. deny by default (no granting binding → denied; unknown permission → configuration error)
  2. separation of duties: an author approves or publishes their own work only where the
     organization allows self-approval (``organization.self_approval``, AC-D11, ADR-029)
  3. an org keeps one org admin, the platform one superadmin
  4. nobody changes their own bindings (except org roles, by a holder of ``access.override``, ADR-045); nobody
     grants what they could not do themselves
  5. disabled principal or suspended org → denied (platform roles may still view and reactivate)
  6. a binding past ``expires_at`` or revoked no longer counts
  7. a platform role with ``access.override`` (the superadmin, ADR-045) is granted every permission on every
     resource: past rules 2 and 5 and prompt sharing. Rules 3, 4 and 6 still hold, and so does a disabled principal.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from typing import Iterable, Sequence

from .catalog import ORG_ADMIN_ROLE, OVERRIDE, SOD_PERMISSIONS, SUPERADMIN_ROLE, RoleCatalog, RoleDefinition
from .errors import BindingChangeRefused, NotSignedIn
from .model import EDIT, NO_ACCESS, OUTSIDE, VIEW, Binding, Decision, Principal, Resource, Scope, ScopeType

# Platform roles keep these on a suspended org, so it can be inspected and reactivated.
SUSPENDED_ORG_EXEMPT = frozenset({"org.view", "org.manage", "access.audit.view"})


VIEW_PERMISSIONS = frozenset({"registry.view"})  # all a prompt shared as "can view" allows (ADR-043)
SHARED_EDIT = frozenset({"prompt.edit"})  # ":own" permissions that "can edit" extends to; never retiring


class PolicyEngine(ABC):
    """Port: decide one permission for one principal on one resource."""

    @abstractmethod
    def decide(
        self,
        principal: Principal | None,
        bindings: Sequence[Binding],
        permission: str,
        resource: Resource,
        now: datetime,
    ) -> Decision: ...


@dataclass(frozen=True)
class EffectivePermissions:
    """What a principal may do in one org: ``all`` on every resource, ``own`` on owned/shared ones."""

    all: frozenset[str]
    own: frozenset[str]
    roles: tuple[str, ...]

    def as_dict(self) -> dict:
        return {"all": sorted(self.all), "own": sorted(self.own - self.all), "roles": list(self.roles)}


class RbacPolicyEngine(PolicyEngine):
    def __init__(self, catalog: RoleCatalog):
        self.catalog = catalog

    # ------------------------------------------------------------------ decide
    def decide(
        self,
        principal: Principal | None,
        bindings: Sequence[Binding],
        permission: str,
        resource: Resource,
        now: datetime,
    ) -> Decision:
        self.catalog.require_permission(permission)
        if principal is None:
            return self._deny(permission, None, resource, "not_signed_in", "no signed-in principal")
        pid = principal.principal_id
        if not principal.active:
            return self._deny(permission, pid, resource, "principal_disabled", "the principal is disabled")
        override = self._override(pid, bindings, now)
        if override is not None:
            return Decision(True, permission, "override", f"granted by role {override}", pid, resource.org_id)
        if resource.level == NO_ACCESS:
            return self._deny(permission, pid, resource, "not_shared", "the prompt is not shared with this person")
        if resource.level in (VIEW, OUTSIDE) and permission not in VIEW_PERMISSIONS:
            return self._deny(permission, pid, resource, "view_only", "the prompt is shared with this person to view")
        if resource.level == OUTSIDE:
            return Decision(True, permission, "shared_outside", "shared with this person", pid, resource.org_id)
        if permission in SOD_PERMISSIONS and pid in resource.author_ids and not resource.self_approval:
            return self._deny(
                permission,
                pid,
                resource,
                "separation_of_duties",
                "the author of this work cannot approve or publish it in this organization",
            )
        held = [b for b in bindings if b.principal_id == pid and b.effective(now)]
        for binding in held:
            role = self._role_for(binding)
            if role is None:
                continue
            rule = self._grant_rule(binding, role, permission, resource, pid, held)
            if rule is None:
                continue
            if (
                resource.org_id
                and not resource.org_active
                and not (binding.scope.type is ScopeType.PLATFORM and permission in SUSPENDED_ORG_EXEMPT)
            ):
                continue
            return Decision(True, permission, rule, f"granted by role {role.name}", pid, resource.org_id)
        if resource.org_id and not resource.org_active:
            return self._deny(permission, pid, resource, "org_suspended", "the organization is suspended")
        return self._deny(permission, pid, resource, "no_role", "no role grants this permission here")

    def _override(self, pid: str, bindings: Sequence[Binding], now: datetime) -> str | None:
        """The name of a platform role of the person that holds ``access.override`` (rule 7), if any."""
        for b in bindings:
            if b.principal_id != pid or not b.effective(now) or b.scope.type is not ScopeType.PLATFORM:
                continue
            role = self._role_for(b)
            if role is not None and OVERRIDE in role.permissions:
                return role.name
        return None

    def _role_for(self, binding: Binding) -> RoleDefinition | None:
        role = self.catalog.role(binding.role)
        if role is None:
            return None
        if binding.scope.type is ScopeType.PLATFORM and role.scope is not ScopeType.PLATFORM:
            return None
        if binding.scope.type in (ScopeType.ORG, ScopeType.RESOURCE) and role.scope is not ScopeType.ORG:
            return None
        return role

    @staticmethod
    def _grant_rule(
        binding: Binding, role: RoleDefinition, permission: str, resource: Resource, pid: str, held: Sequence[Binding]
    ) -> str | None:
        scope = binding.scope
        if scope.type is ScopeType.PLATFORM:
            return "platform_role" if permission in role.permissions else None
        if scope.type is ScopeType.RESOURCE:
            if resource.id is None or scope.id != f"{resource.type}:{resource.id}":
                return None
            return "shared_resource" if role.grants(permission) else None
        # org scope
        if resource.org_id is None or scope.id != resource.org_id:
            return None
        if permission in role.permissions:
            return "org_role"
        if permission in role.own_permissions and _owns_or_shared(resource, pid, held):
            return "org_role_own"
        if permission in role.own_permissions and permission in SHARED_EDIT and resource.level == EDIT:
            return "org_role_shared"
        return None

    @staticmethod
    def _deny(permission: str, pid: str | None, resource: Resource, rule: str, reason: str) -> Decision:
        return Decision(False, permission, rule, reason, pid, resource.org_id)

    # ---------------------------------------------------------- what may I do
    def effective_permissions(
        self, principal: Principal, bindings: Sequence[Binding], org_id: str | None, now: datetime
    ) -> EffectivePermissions:
        """Permissions in one org (``org_id`` None: platform only). Feeds ``/api/me`` (AC3)."""
        if not principal.active:
            return EffectivePermissions(frozenset(), frozenset(), ())
        plain: set[str] = set()
        own: set[str] = set()
        roles: list[str] = []
        for b in bindings:
            if b.principal_id != principal.principal_id or not b.effective(now):
                continue
            role = self._role_for(b)
            if role is None:
                continue
            if b.scope.type is ScopeType.PLATFORM or (b.scope.type is ScopeType.ORG and b.scope.id == org_id):
                plain |= role.permissions
                own |= role.own_permissions
                roles.append(f"{role.name}@{b.scope.type.value}")
        return EffectivePermissions(frozenset(plain), frozenset(own), tuple(sorted(set(roles))))


def _owns_or_shared(resource: Resource, pid: str, held: Sequence[Binding]) -> bool:
    if resource.owner_id and resource.owner_id == pid:
        return True
    if resource.id is None:
        return False
    key = f"{resource.type}:{resource.id}"
    return any(b.scope.type is ScopeType.RESOURCE and b.scope.id == key for b in held)


class BindingRules:
    """Fixed rules for granting and revoking roles (rules 3 and 4). Raises ``BindingChangeRefused``."""

    def __init__(self, catalog: RoleCatalog, engine: RbacPolicyEngine):
        self.catalog = catalog
        self.engine = engine

    def _own_org_role(
        self, actor: Principal, actor_bindings: Sequence[Binding], role: RoleDefinition | None, now: datetime
    ) -> bool:
        """Rule 4's one exception (ADR-045): a person with ``access.override`` gives themselves or takes back an org
        role (developer, reviewer, org admin ...). Their own platform role stays out of their reach."""
        return (
            role is not None
            and role.scope is ScopeType.ORG
            and self.engine._override(actor.principal_id, actor_bindings, now) is not None
        )

    def check_grant(
        self,
        actor: Principal | None,
        actor_bindings: Sequence[Binding],
        target_principal_id: str,
        role_name: str,
        scope: Scope,
        now: datetime,
        resource: Resource | None = None,
    ) -> None:
        if actor is None:
            raise NotSignedIn("granting a role needs a signed-in principal")
        role = self.catalog.role(role_name)
        if target_principal_id == actor.principal_id and not self._own_org_role(actor, actor_bindings, role, now):
            raise BindingChangeRefused("self_change", "nobody changes their own roles")
        if role is None:
            raise BindingChangeRefused("unknown_role", f"role {role_name!r} is not in the catalog")
        self._check_authority(actor, actor_bindings, role, scope, now, resource)

    def check_revoke(
        self,
        actor: Principal | None,
        actor_bindings: Sequence[Binding],
        binding: Binding,
        scope_bindings: Iterable[Binding],
        now: datetime,
        resource: Resource | None = None,
    ) -> None:
        if actor is None:
            raise NotSignedIn("revoking a role needs a signed-in principal")
        role = self.catalog.role(binding.role)
        if binding.principal_id == actor.principal_id and not self._own_org_role(actor, actor_bindings, role, now):
            raise BindingChangeRefused("self_change", "nobody changes their own roles")
        if role is None:
            return  # a stale binding of a removed role carries no rights; removing it is safe
        self._check_authority(actor, actor_bindings, role, binding.scope, now, resource)
        if would_leave_no_admin(scope_bindings, binding, now):
            raise BindingChangeRefused("last_admin", "this is the last administrator of its scope")

    def _check_authority(
        self,
        actor: Principal,
        actor_bindings: Sequence[Binding],
        role: RoleDefinition,
        scope: Scope,
        now: datetime,
        resource: Resource | None,
    ) -> None:
        grant_any = self.engine.decide(actor, actor_bindings, "access.grant.any", Resource.platform(), now)
        if role.scope is ScopeType.PLATFORM:
            if scope.type is not ScopeType.PLATFORM:
                raise BindingChangeRefused("scope_mismatch", f"role {role.name!r} is a platform role")
            if not grant_any:
                raise BindingChangeRefused("not_grantable", "only a superadmin grants platform roles")
            return
        if scope.type is ScopeType.PLATFORM:
            raise BindingChangeRefused("scope_mismatch", f"role {role.name!r} is an organization role")
        if scope.type is ScopeType.ORG:
            org_id = scope.id
        else:
            if resource is None or resource.id is None or scope.id != f"{resource.type}:{resource.id}":
                raise BindingChangeRefused("scope_mismatch", "sharing a resource needs that resource")
            org_id = resource.org_id
        if grant_any:
            return
        target = Resource.org(org_id) if org_id else Resource.platform()
        manages = self.engine.decide(actor, actor_bindings, "org.member.manage", target, now)
        owns = bool(
            resource is not None and scope.type is ScopeType.RESOURCE and resource.owner_id == actor.principal_id
        )
        if not (manages or owns):
            raise BindingChangeRefused("not_grantable", "only an org admin or a superadmin manages roles here")
        mine = self.engine.effective_permissions(actor, actor_bindings, org_id, now)
        missing = sorted(role.all_permissions() - mine.all - mine.own)
        if missing:
            raise BindingChangeRefused(
                "not_grantable", f"role {role.name!r} holds permissions you do not have: {missing}"
            )


def would_leave_no_admin(scope_bindings: Iterable[Binding], removed: Binding, now: datetime) -> bool:
    """True when removing ``removed`` leaves its org without an org admin (or the platform without
    a superadmin). Also used when disabling a principal (item AC2)."""
    guarded = {ScopeType.ORG: ORG_ADMIN_ROLE, ScopeType.PLATFORM: SUPERADMIN_ROLE}.get(removed.scope.type)
    if guarded is None or removed.role != guarded:
        return False
    others = [
        b
        for b in scope_bindings
        if b.role == guarded and b.scope == removed.scope and b.effective(now) and not _same_binding(b, removed)
    ]
    return not others


def _same_binding(a: Binding, b: Binding) -> bool:
    if a.binding_id and b.binding_id:
        return a.binding_id == b.binding_id
    return a == b
