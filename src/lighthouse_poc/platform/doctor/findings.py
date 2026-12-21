"""One row of the doctor report."""

from __future__ import annotations

from dataclasses import dataclass

from ..access_check import MISSING, OK, UNKNOWN, AccessResult

__all__ = ["DoctorFinding", "OK", "MISSING", "UNKNOWN"]


@dataclass(frozen=True)
class DoctorFinding:
    """``item | file:line | value in the file | found in the workspace | replace with``.

    ``status`` follows the access check: OK, MISSING (the setup will fail here; ``ask`` is the
    request for the administrator) or UNKNOWN (could not be verified; ``ask`` says what to request
    if the step later fails).
    """

    item: str
    file: str = ""
    line: int | None = None
    value_in_file: str = ""
    found_in_workspace: str = ""
    replace_with: str = ""
    status: str = OK
    ask: str = ""

    @classmethod
    def from_access(cls, result: AccessResult) -> "DoctorFinding":
        return cls(item=result.area, found_in_workspace=result.detail, status=result.status, ask=result.ask)
