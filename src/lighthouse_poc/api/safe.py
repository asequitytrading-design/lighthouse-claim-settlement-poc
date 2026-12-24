"""Values that go into a statement, checked (moved from ``services``)."""

from __future__ import annotations


def _safe_value(value: str) -> str:
    """Filter values (model keys, use cases, activities...): never reach SQL, but keep them
    to the identifier alphabet anyway."""
    cleaned = "".join(ch for ch in str(value) if ch.isalnum() or ch in "_-.:/ ")
    if cleaned != str(value) or len(cleaned) > 200:
        raise ValueError("invalid filter value")
    return cleaned


def _safe(value: str) -> str:
    """Identifier-ish values only in SQL literals (use case, run ID)."""
    cleaned = "".join(ch for ch in str(value) if ch.isalnum() or ch in "_-.")
    if cleaned != str(value):
        raise ValueError("invalid identifier")
    return cleaned
