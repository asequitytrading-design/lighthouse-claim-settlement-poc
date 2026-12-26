"""The rows a page draws for a prompt and its versions, derived from what MLflow answers (PF12, ADR-063).

One function builds them, for the Prompt Registry service (which draws pages from MLflow today) and for the index (which
keeps them in Postgres), so that the two cannot drift apart: a test compares them for the same MLflow content.

A version row carries the template (the service shows it); the index drops it (PD-10: no prompt text in the index).
"""

from __future__ import annotations

import json
from typing import Any

from ..approval import APPROVE, PUBLISHED_ALIAS, REJECT, RETIRED_TAG, TAG
from ..exceptions import PromptRegistryError
from ..prompts import from_prompt_version

PUBLISHED, APPROVED, REJECTED, PENDING, RETIRED = "published", "approved", "rejected", "pending review", "retired"
REGISTERED_BY_TAG = "lighthouse_registered_by"  # on a prompt's first version: who registered it


def record_of(value: str | None) -> dict | None:
    """A {by, at} tag value (retired, deleted); a value that is not JSON still counts as set."""
    if value is None:
        return None
    try:
        record = json.loads(value)
    except ValueError:
        return {"by": None, "at": None}
    return record if isinstance(record, dict) else {"by": None, "at": None}


def millis(timestamp) -> int | None:
    """Epoch milliseconds (MLflow server) or protobuf Timestamp (Unity Catalog) -> ms."""
    if timestamp in (None, 0):
        return None
    if hasattr(timestamp, "seconds"):
        return int(timestamp.seconds * 1000 + getattr(timestamp, "nanos", 0) / 1e6) or None
    return int(timestamp)


def short_name(name: str) -> str:
    return name.rsplit(".", 1)[-1]


def champion_version(found: list, name: str, registry: Any) -> str | None:
    """The version ``@champion`` points at: from the aliases the listing carries, else (a registry whose listing carries
    none) one read of the alias."""
    champion = next((str(v.version) for v in found if PUBLISHED_ALIAS in (getattr(v, "aliases", None) or [])), None)
    if champion is None and found and not getattr(registry, "lists_aliases", False):
        try:
            champion = str(registry.load_alias(name, PUBLISHED_ALIAS).version)
        except PromptRegistryError:
            champion = None
    return champion


def version_rows(found: list, name: str, champion: str | None) -> list[dict]:
    """One row per registered version, newest first (``found`` is already in that order); the first has ``latest``."""
    rows = []
    for v in found:
        version = str(v.version)
        tags = dict(getattr(v, "tags", None) or {})
        review = {k[len(TAG) :]: val for k, val in tags.items() if k.startswith(TAG)}
        decision = review.get("decision")
        retired = record_of(tags.get(RETIRED_TAG))
        status = (
            RETIRED
            if retired is not None
            else PUBLISHED
            if version == champion
            else APPROVED
            if decision == APPROVE
            else REJECTED
            if decision == REJECT
            else PENDING
        )
        aliases = set(getattr(v, "aliases", None) or []) | ({PUBLISHED_ALIAS} if version == champion else set())
        resolved = from_prompt_version(v, name, version)
        rows.append(
            {
                "version": version,
                "status": status,
                "aliases": sorted(aliases),
                "created_ms": millis(getattr(v, "creation_timestamp", None)),
                "commit_message": getattr(v, "commit_message", None),
                "template": resolved.text,
                "is_chat": resolved.is_chat,
                "variables": sorted(resolved.variables),
                "tags": {k: val for k, val in tags.items() if not k.startswith(("mlflow.", TAG))},
                "review": review or None,
                "retired": retired,
            }
        )
    if rows:
        rows[0]["latest"] = True
    return rows


def prompt_summary(name: str, versions: list[dict]) -> dict:
    """What a list shows of one prompt, from its version rows (the Prompt Registry's list and the index's prompt row)."""
    published = next((v for v in versions if v["status"] == PUBLISHED), None)
    all_retired = bool(versions) and all(v["status"] == RETIRED for v in versions)
    return {
        "name": name,
        "short_name": short_name(name),
        "versions": len(versions),
        "latest_version": versions[0]["version"] if versions else None,
        "updated_ms": versions[0]["created_ms"] if versions else None,
        "published_version": published["version"] if published else None,
        "approved_versions": [v["version"] for v in versions if v["status"] in (PUBLISHED, APPROVED)],
        "pending_versions": [v["version"] for v in versions if v["status"] == PENDING],
        "retired": all_retired,
        "retired_info": versions[0]["retired"] if all_retired else None,
        "created_by": (versions[-1].get("tags") or {}).get(REGISTERED_BY_TAG) if versions else None,
    }
