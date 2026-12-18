"""Organization names: one rule for create and rename (UM-D4, item UM1).

A name is 2-60 characters: letters, digits, spaces and ``& - ' . ( ) ,``. Names are unique across the platform,
compared by ``org_name_key``: Unicode NFKC (full-width and look-alike forms fold to plain ones), trimmed, spaces
collapsed, case folded. The ID and slug never change.
"""
from __future__ import annotations

import re
import unicodedata

from .errors import AccessError

NAME_MIN, NAME_MAX = 2, 60
_ALLOWED = re.compile(r"^[^\W_](?:[^\W_]|[ &\-'.(),])*$", re.UNICODE)
_SPACES = re.compile(r"\s+")


class OrgNameInvalid(AccessError):
    """The name breaks the rule (length, characters)."""


class OrgNameTaken(AccessError):
    """Another organization already has this name, in any case or spacing."""


class DefaultOrgLocked(AccessError):
    """Platform Team is installed with the platform: it cannot be renamed or suspended (UM-D5)."""


def org_name_key(name: str) -> str:
    """The form names are compared in."""
    return _SPACES.sub(" ", unicodedata.normalize("NFKC", name or "").strip()).casefold()


def validate_org_name(name: str) -> str:
    """The name as stored (NFKC, trimmed, single spaces); raises ``OrgNameInvalid``."""
    normal = unicodedata.normalize("NFKC", name or "").strip()
    if any(unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp") for c in normal):         # tabs, newlines, bidi, zero-width
        raise OrgNameInvalid("an organization name has no control or invisible characters")
    cleaned = _SPACES.sub(" ", normal)
    if not NAME_MIN <= len(cleaned) <= NAME_MAX:
        raise OrgNameInvalid(f"an organization name is {NAME_MIN}-{NAME_MAX} characters")
    if not _ALLOWED.match(cleaned):
        raise OrgNameInvalid("an organization name has letters, digits, spaces and & - ' . ( ) , only")
    return cleaned
