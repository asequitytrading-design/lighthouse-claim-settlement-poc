"""Authorizer: the one place the app asks "may this principal do this here?" (ADR-028).

It wires the policy engine to where bindings come from (``BindingSource``; the table store is item
AC2) and where decisions are recorded (``AuditSink``; the ``access_audit`` writer is item AC2), and
applies the rollout mode (AC-D8):

  off      no evaluation; every check passes (the permission name is still validated)
  audit    evaluate; a denied check is logged and audited as "would deny" and let through
  enforce  evaluate; a denied check raises ``PermissionDenied`` (or its SoD subclass) in ``require``
"""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import datetime
from typing import Callable, Protocol, Sequence

from ..logging_config import get_logger
from .catalog import RoleCatalog
from .errors import NotSignedIn, PermissionDenied, PromptNotShared, PromptViewOnly, SeparationOfDutiesViolation
from .model import AccessMode, Binding, Decision, Principal, Resource, utcnow
from .policy import EffectivePermissions, PolicyEngine, RbacPolicyEngine

# Allowed decisions on these are audited too (who approved, who granted); denials always are.
PRIVILEGED = frozenset(
    {
        "org.create",
        "org.manage",
        "access.grant.any",
        "org.member.manage",
        "org.settings.manage",
        "prompt.version.approve",
        "prompt.version.reject",
        "prompt.version.publish",
        "error.details.view",
        "usecase.experiment.assign",
        "scorer.version.approve",
        "scorer.version.reject",
    }
)  # prompt.share and prompt.owner.assign: PromptSharing records them


class BindingSource(Protocol):
    def bindings_for(self, principal_id: str) -> Sequence[Binding]: ...


class AuditSink(Protocol):
    def record(self, decision: Decision, resource: Resource, mode: AccessMode) -> None: ...


class InMemoryBindings:
    """Bindings held in memory: tests, the dev persona login and the default before AC2."""

    def __init__(self, bindings: Sequence[Binding] = ()):
        self._bindings = list(bindings)

    def add(self, binding: Binding) -> None:
        self._bindings.append(binding)

    def bindings_for(self, principal_id: str) -> Sequence[Binding]:
        return [b for b in self._bindings if b.principal_id == principal_id]

    def all(self) -> Sequence[Binding]:
        return list(self._bindings)


class LoggingAuditSink:
    """Writes decisions to the structured log (ids and labels only). AC2 adds the table writer."""

    def __init__(self, logger: logging.Logger):
        self.logger = logger

    def record(self, decision: Decision, resource: Resource, mode: AccessMode) -> None:
        outcome = "would_deny" if not decision.enforced else ("allow" if decision.allowed else "deny")
        self.logger.info(
            "access_decision",
            extra={
                "principal_id": decision.principal_id,
                "org_id": decision.org_id,
                "permission": decision.permission,
                "access_rule": decision.rule,
                "access_mode": mode.value,
                "access_outcome": outcome,
            },
        )


class Authorizer:
    def __init__(
        self,
        catalog: RoleCatalog,
        bindings: BindingSource,
        mode: AccessMode | str = AccessMode.OFF,
        engine: PolicyEngine | None = None,
        audit: AuditSink | None = None,
        logger: logging.Logger | None = None,
        clock: Callable[[], datetime] = utcnow,
    ):
        self.catalog = catalog
        self.bindings = bindings
        self.mode = AccessMode(mode)
        self.engine = engine or RbacPolicyEngine(catalog)
        self.logger = logger or get_logger("lighthouse_poc.access")
        self.audit = audit or LoggingAuditSink(self.logger)
        self.clock = clock

    def check(self, principal: Principal | None, permission: str, resource: Resource) -> Decision:
        """Decide and record. In audit mode a denial comes back allowed with ``enforced=False``."""
        if self.mode is AccessMode.OFF:
            self.catalog.require_permission(permission)
            return Decision(
                True,
                permission,
                "access_off",
                "access control is off",
                principal.principal_id if principal else None,
                resource.org_id,
            )
        held = self.bindings.bindings_for(principal.principal_id) if principal else ()
        decision = self.engine.decide(principal, held, permission, resource, self.clock())
        if not decision.allowed and self.mode is AccessMode.AUDIT:
            decision = replace(decision, allowed=True, enforced=False)
        if not decision.enforced or not decision.allowed or permission in PRIVILEGED:
            self.audit.record(decision, resource, self.mode)
        return decision

    def require(self, principal: Principal | None, permission: str, resource: Resource) -> Decision:
        """``check`` that raises when enforcement denies: the API and CLI enforcement point."""
        decision = self.check(principal, permission, resource)
        if decision.allowed:
            return decision
        if decision.rule == "not_signed_in":
            raise NotSignedIn(decision.reason)
        if decision.rule == "separation_of_duties":
            raise SeparationOfDutiesViolation(decision)
        if decision.rule == "not_shared":
            raise PromptNotShared(decision)
        if decision.rule == "view_only":
            raise PromptViewOnly(decision)
        raise PermissionDenied(decision)

    def allows(self, principal: Principal | None, permission: str, resource: Resource) -> bool:
        """Would the engine allow it? Not recorded and not relaxed by audit mode: for marking what a
        person may act on (the review queue, AC13), never for enforcement (use ``require``)."""
        if self.mode is AccessMode.OFF:
            return True
        if principal is None:
            return False
        held = self.bindings.bindings_for(principal.principal_id)
        return self.engine.decide(principal, held, permission, resource, self.clock()).allowed

    def allows_many(self, principal: Principal | None, checks: Sequence[tuple[str, Resource]]) -> list[bool]:
        """``allows`` for several (permission, resource) pairs, reading the principal's bindings once (a list
        page marks every row). For showing buttons only, never for enforcement."""
        if self.mode is AccessMode.OFF:
            return [True] * len(checks)
        if principal is None:
            return [False] * len(checks)
        held, now = self.bindings.bindings_for(principal.principal_id), self.clock()
        return [
            self.engine.decide(principal, held, permission, resource, now).allowed for permission, resource in checks
        ]

    def permissions(self, principal: Principal, org_id: str | None) -> EffectivePermissions:
        """What the principal may do in ``org_id``; the UI hides buttons from it (never enforces)."""
        engine = self.engine if isinstance(self.engine, RbacPolicyEngine) else RbacPolicyEngine(self.catalog)
        return engine.effective_permissions(
            principal, self.bindings.bindings_for(principal.principal_id), org_id, self.clock()
        )
