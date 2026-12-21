"""Role catalog: roles and their permissions from ``config/access/roles.yaml`` (AC-D5).

The file is validated on load: unknown permissions, unknown scopes and a platform-scope role that
could approve or publish without ``access.override`` are configuration errors, so a bad change fails
at start-up and in CI, not at the first check. ``"*"`` stands for every permission of the file (ADR-045:
the superadmin holds them all, new ones included).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

import yaml

from ..config import PROJECT_ROOT
from .errors import RoleCatalogError
from .model import ScopeType

ROLES_FILE = PROJECT_ROOT / "config" / "access" / "roles.yaml"
OWN = ":own"

# Separation of duties (fixed rule): the author never performs these on their own work, and no
# platform-scope role may hold them.
SOD_PERMISSIONS = frozenset({"prompt.version.approve", "prompt.version.publish", "scorer.version.approve"})
# Roles the engine relies on for the last-admin rule.
ALL = "*"  # every permission of the catalog (ADR-045)
OVERRIDE = "access.override"  # past separation of duties, sharing and suspension (ADR-045)
ORG_ADMIN_ROLE = "org_admin"
SUPERADMIN_ROLE = "superadmin"


@dataclass(frozen=True)
class RoleDefinition:
    name: str
    scope: ScopeType
    description: str
    permissions: frozenset[str]  # unqualified: every resource in scope
    own_permissions: frozenset[str]  # ":own": owned or shared resources only

    def grants(self, permission: str) -> bool:
        return permission in self.permissions or permission in self.own_permissions

    def all_permissions(self) -> frozenset[str]:
        return self.permissions | self.own_permissions


class RoleCatalog:
    def __init__(self, permissions: Mapping[str, str], roles: Mapping[str, RoleDefinition]):
        self.permissions = dict(permissions)
        self.roles = dict(roles)
        self._validate()

    # ----------------------------------------------------------------- loading
    @classmethod
    def load(cls, path: Path | str | None = None) -> "RoleCatalog":
        source = Path(path) if path else ROLES_FILE
        try:
            data = yaml.safe_load(source.read_text(encoding="utf-8")) or {}
        except FileNotFoundError as exc:
            raise RoleCatalogError(f"Role catalog not found: {source}") from exc
        except yaml.YAMLError as exc:
            raise RoleCatalogError(f"Role catalog {source.name} is not valid YAML") from exc
        return cls.from_dict(data, source.name)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], label: str = "roles") -> "RoleCatalog":
        permissions = data.get("permissions")
        roles = data.get("roles")
        if not isinstance(permissions, Mapping) or not permissions:
            raise RoleCatalogError(f"{label}: 'permissions' must be a non-empty mapping")
        if not isinstance(roles, Mapping) or not roles:
            raise RoleCatalogError(f"{label}: 'roles' must be a non-empty mapping")
        parsed: dict[str, RoleDefinition] = {}
        for name, spec in roles.items():
            if not isinstance(spec, Mapping):
                raise RoleCatalogError(f"{label}: role {name!r} must be a mapping")
            try:
                scope = ScopeType(str(spec.get("scope")))
            except ValueError as exc:
                raise RoleCatalogError(f"{label}: role {name!r} scope must be 'platform' or 'org'") from exc
            if scope is ScopeType.RESOURCE:
                raise RoleCatalogError(f"{label}: role {name!r} scope must be 'platform' or 'org'")
            plain, own = set(), set()
            for entry in spec.get("permissions") or []:
                entry = str(entry)
                if entry == ALL:
                    plain |= {str(k) for k in permissions}
                    continue
                (own if entry.endswith(OWN) else plain).add(entry.removesuffix(OWN))
            parsed[str(name)] = RoleDefinition(
                name=str(name),
                scope=scope,
                description=str(spec.get("description") or ""),
                permissions=frozenset(plain),
                own_permissions=frozenset(own - plain),
            )
        return cls({str(k): str(v) for k, v in permissions.items()}, parsed)

    # -------------------------------------------------------------- validation
    def _validate(self) -> None:
        for role in self.roles.values():
            unknown = sorted(role.all_permissions() - set(self.permissions))
            if unknown:
                raise RoleCatalogError(f"role {role.name!r} names unknown permissions {unknown}")
            if role.scope is ScopeType.PLATFORM:
                if role.own_permissions:
                    raise RoleCatalogError(f"platform role {role.name!r} cannot hold ':own' permissions")
                forbidden = sorted(role.all_permissions() & SOD_PERMISSIONS)
                if forbidden and OVERRIDE not in role.permissions:
                    raise RoleCatalogError(
                        f"platform role {role.name!r} cannot approve or publish ({forbidden}): "
                        "approvals belong to a reviewer or org admin of the organization, or to a role with "
                        f"{OVERRIDE}"
                    )
        for required, scope in ((ORG_ADMIN_ROLE, ScopeType.ORG), (SUPERADMIN_ROLE, ScopeType.PLATFORM)):
            role = self.roles.get(required)
            if role is None or role.scope is not scope:
                raise RoleCatalogError(f"the catalog needs role {required!r} with scope {scope.value!r}")

    # ----------------------------------------------------------------- queries
    def role(self, name: str) -> RoleDefinition | None:
        return self.roles.get(name)

    def require_permission(self, permission: str) -> None:
        if permission not in self.permissions:
            raise RoleCatalogError(f"unknown permission {permission!r} (config/access/roles.yaml)")

    def roles_with(self, permission: str) -> list[str]:
        return sorted(r.name for r in self.roles.values() if r.grants(permission))
