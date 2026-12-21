"""Logical model names: ``small``, ``medium``, ``judge`` ... They name no use case (X-22).

Until 2026-12-16 they were ``claims-small`` and so on. Files and commands people wrote before may still have the
old names: they are read as the new ones here, in one place. Nothing writes them any more."""

from __future__ import annotations

_RENAMED = {f"claims-{name}": name for name in ("small", "medium", "judge", "judge-alt", "alt-qwen-next", "alt-llama")}


def current_model_name(name: str | None) -> str | None:
    return _RENAMED.get(name, name)
