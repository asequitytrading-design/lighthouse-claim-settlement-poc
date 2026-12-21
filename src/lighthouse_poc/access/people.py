"""People: e-mail and name rules, statuses and the typed refusals of item UM2 (UM-D1 to UM-D3, UM-D9).

An e-mail address is unique across the platform, compared by ``email_key``: Unicode NFKC, trimmed, lower case. A
person's name is 1-100 characters without control or invisible characters. Statuses: ``invited`` (added, has not
signed in yet), ``active``, ``suspended`` (``disabled`` before revision 0035).
"""

from __future__ import annotations

import re
import unicodedata

from .errors import AccessError

INVITED, ACTIVE, SUSPENDED = "invited", "active", "suspended"
STATUSES = (ACTIVE, INVITED, SUSPENDED)
EMAIL_MAX, NAME_MAX = 254, 100
_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")
_SPACES = re.compile(r"\s+")


class PersonInvalid(AccessError):
    """An e-mail address or name breaks the rule (format, length, characters)."""

    rule = "person_invalid"


class PersonInOtherOrg(AccessError):
    """The address belongs to a person of another organization (UM-D3). ``notice_message`` names that organization
    and is set only for superadmins."""

    rule = "person_in_other_org"

    def __init__(self, message: str, org_name: str | None = None):
        super().__init__(message)
        self.notice_message = (
            (
                f"This address belongs to a person of {org_name}. People belong to one organization, "
                "so nothing was changed."
            )
            if org_name
            else None
        )


class PersonNotFound(AccessError):
    """No such person in this organization (another organization's person gets the same answer: no hint)."""

    rule = "person_not_found"


class PeopleManagedByOrgAdmin(AccessError):
    """A superadmin changes the people of an organization only where it has no active org admin (UM-D6)."""

    rule = "org_has_admin"


class PersonNotInvited(AccessError):
    """Only a person who never signed in can be removed or have their e-mail address changed (UM-D9)."""

    rule = "not_invited"


class EmailTaken(AccessError):
    """Another person took this address at the same moment (the unique index, or the re-read after writing)."""

    rule = "email_taken"


def _clean(text: str | None) -> str:
    normal = unicodedata.normalize("NFKC", text or "").strip()
    if any(unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp") for c in normal):  # tabs, newlines, bidi, zero-width
        raise PersonInvalid("no control or invisible characters")
    return normal


def email_key(email: str | None) -> str | None:
    """The form addresses are compared in (None for no address)."""
    normal = unicodedata.normalize("NFKC", email or "").strip().lower()
    return normal or None


def validate_email(email: str) -> str:
    """The address as stored (NFKC, trimmed); raises ``PersonInvalid``."""
    cleaned = _clean(email)
    if len(cleaned) > EMAIL_MAX or not _EMAIL.match(cleaned):
        raise PersonInvalid("an e-mail address looks like name@example.com")
    return cleaned


def validate_person_name(name: str) -> str:
    cleaned = _SPACES.sub(" ", _clean(name))
    if not 1 <= len(cleaned) <= NAME_MAX:
        raise PersonInvalid(f"a name is 1-{NAME_MAX} characters")
    if any(c in "<>" for c in cleaned):
        raise PersonInvalid("a name has no < or >")
    return cleaned
