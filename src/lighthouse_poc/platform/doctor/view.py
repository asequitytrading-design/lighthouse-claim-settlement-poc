"""The doctor's result as plain data (JSON-able): shared by the app's Doctor page and notebook 07.

Both show the same report because both build it here: findings grouped (access / config / code),
requests for the administrator, suggested values. Every text passes through ``scrub``.
"""

from __future__ import annotations

from .report import scrub


def doctor_group(file: str) -> str:
    """Where a finding comes from: the workspace itself (access), config/workspace.yaml, or the code scan."""
    if not file:
        return "access"
    return "config" if file == "config/workspace.yaml" else "code"


def doctor_unavailable(reason: str) -> dict:
    """The Doctor page's answer when the checks cannot run here (not a Databricks workspace, no sign-in)."""
    return {"available": False, "reason": reason}


def doctor_view(findings: list, found: dict, user: str, generated_at: str) -> dict:
    """The Doctor page's result: findings grouped, requests for the administrator, suggested values.

    Every text passes through ``scrub`` (e-mail addresses become ``name@…``, tokens are cut) so the
    page can be screenshotted or forwarded. Secret values never reach the doctor, only their names.
    """
    import yaml

    rows = [
        {
            "status": f.status,
            "item": scrub(f.item),
            "group": doctor_group(f.file),
            "file": f.file,
            "line": f.line,
            "value_in_file": scrub(f.value_in_file),
            "found_in_workspace": scrub(f.found_in_workspace),
            "replace_with": scrub(f.replace_with),
            "ask": scrub(f.ask),
        }
        for f in findings
    ]
    counts = {status: sum(1 for r in rows if r["status"] == status) for status in ("MISSING", "UNKNOWN", "OK")}
    seen: set[tuple[str, str, str]] = set()
    asks = []
    for status in ("MISSING", "UNKNOWN"):  # what blocks the setup first
        for r in rows:
            key = (status, r["item"], r["ask"])
            if r["status"] == status and r["ask"] and key not in seen:
                seen.add(key)
                asks.append({"status": status, "item": r["item"], "ask": r["ask"]})
    return {
        "available": True,
        "ran": True,
        "generated_at": generated_at,
        "runs_as": scrub(user),
        "ok": counts["MISSING"] == 0,
        "counts": counts,
        "findings": rows,
        "asks": asks,
        "suggested_yaml": yaml.safe_dump(dict(found), sort_keys=False) if found else "",
    }
