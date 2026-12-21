"""Access control: organizations, roles and permissions (ADR-028, docs/spec-access-control.md).

  model.py       value types (Principal, Binding, Scope, Resource, Decision)
  catalog.py     RoleCatalog from config/access/roles.yaml (validated on load)
  policy.py      PolicyEngine port, RbacPolicyEngine, BindingRules (fixed rules)
  authorizer.py  Authorizer: mode off | audit | enforce, BindingSource and AuditSink ports
  errors.py      typed failures

Item AC1 builds this core. The tables behind ``BindingSource`` and ``AuditSink`` are AC2, sign-in
(the principal) is AC3, and the API enforcement point is AC5.
"""

from __future__ import annotations

import logging
from pathlib import Path

from .authorizer import AuditSink, Authorizer, BindingSource, InMemoryBindings, LoggingAuditSink
from .catalog import RoleCatalog
from .errors import (
    AccessError,
    BindingChangeRefused,
    NotSignedIn,
    PermissionDenied,
    RoleCatalogError,
    SeparationOfDutiesViolation,
)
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
    ScopeType,
)
from .policy import BindingRules, PolicyEngine, RbacPolicyEngine, would_leave_no_admin

__all__ = [
    "AccessError",
    "AccessMode",
    "AuditSink",
    "Authorizer",
    "Binding",
    "BindingChangeRefused",
    "BindingRules",
    "BindingSource",
    "DEFAULT_ORG_ID",
    "DEFAULT_ORG_NAME",
    "Decision",
    "InMemoryBindings",
    "LoggingAuditSink",
    "NotSignedIn",
    "PermissionDenied",
    "PolicyEngine",
    "Principal",
    "PrincipalKind",
    "RbacPolicyEngine",
    "Resource",
    "RoleCatalog",
    "RoleCatalogError",
    "Scope",
    "ScopeType",
    "SeparationOfDutiesViolation",
    "build_authorizer",
    "would_leave_no_admin",
]


def build_authorizer(
    profile, bindings: BindingSource | None = None, audit: AuditSink | None = None, logger: logging.Logger | None = None
) -> Authorizer:
    """The authorizer a profile asks for (``access.mode``, ``access.roles_file``)."""
    access = getattr(profile, "access", None)
    roles_file = getattr(access, "roles_file", None)
    catalog = RoleCatalog.load(Path(roles_file) if roles_file else None)
    return Authorizer(
        catalog, bindings or InMemoryBindings(), mode=getattr(access, "mode", "off"), audit=audit, logger=logger
    )
