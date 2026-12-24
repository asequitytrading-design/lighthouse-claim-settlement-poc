"""Which models may be used (MM8, docs/spec-model-management.md Part A, ADR-054).

- ``versions``: the four forms of a version rule (``VersionRule``)
- ``register``: the entries, their live read and write, the form's rules (``ModelRegister``)
- ``policy``: the answer *allowed*, *not allowed* or *cannot tell*, and the mode (``ModelPolicy``, ``require_model``)
"""

from .policy import (
    ALLOWED,
    CANNOT_TELL,
    ENFORCE,
    MODES,
    NOT_ALLOWED,
    OFF,
    WARN,
    ModelNotAllowed,
    ModelPolicy,
    ModelRegisterUnreadable,
    Verdict,
    require_model,
)
from .register import ModelRegister, RegisterEntry, RegisterInvalid, entry_from_form
from .versions import VersionRule, VersionRuleInvalid

__all__ = [
    "ALLOWED",
    "CANNOT_TELL",
    "ENFORCE",
    "MODES",
    "NOT_ALLOWED",
    "OFF",
    "WARN",
    "ModelNotAllowed",
    "ModelPolicy",
    "ModelRegister",
    "ModelRegisterUnreadable",
    "RegisterEntry",
    "RegisterInvalid",
    "Verdict",
    "VersionRule",
    "VersionRuleInvalid",
    "entry_from_form",
    "require_model",
]
