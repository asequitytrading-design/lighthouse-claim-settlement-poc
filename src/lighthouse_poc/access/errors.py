"""Typed access failures. The API maps each to a catalogued notice (ADR-023, item AC5)."""

from __future__ import annotations

from ..exceptions import ConfigurationError, LighthouseError
from .model import Decision


class AccessError(LighthouseError):
    """Base of every access-control failure."""


class RoleCatalogError(ConfigurationError):
    """config/access/roles.yaml is missing, malformed or breaks a fixed rule."""


class NotSignedIn(AccessError):
    """No principal: the request reached a protected action without a signed-in user."""


class PermissionDenied(AccessError):
    """The principal lacks the permission for this resource."""

    def __init__(self, decision: Decision):
        super().__init__(f"{decision.permission} denied ({decision.rule}): {decision.reason}")
        self.decision = decision


class PromptNotShared(PermissionDenied):
    """The prompt is neither the person's nor shared with them (or does not exist: the same answer)."""


class PromptViewOnly(PermissionDenied):
    """The prompt is shared with the person to view, and this would change or run it."""


class SeparationOfDutiesViolation(PermissionDenied):
    """The principal tried to approve or publish their own work."""


class BindingChangeRefused(AccessError):
    """A grant or revoke breaks a fixed rule (self-change, last admin, role not grantable)."""

    def __init__(self, rule: str, reason: str):
        super().__init__(f"{rule}: {reason}")
        self.rule = rule
        self.reason = reason
