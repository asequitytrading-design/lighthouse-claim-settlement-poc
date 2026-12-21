"""Retiring and prompt releases, as configuration (config/lifecycle.yaml; ADR-037, ADR-038).

Which use cases and prompts the app protects, what blocks a retirement, the status filters of the lists and how
prompt releases are written are read here, so another organization changes a file, not the code. The status
codes themselves stay fixed (``retired``, ``live``, ``published``): stored rows and other code rely on them.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from .config import PROJECT_ROOT
from .exceptions import ConfigurationError

LIFECYCLE_FILE = PROJECT_ROOT / "config" / "lifecycle.yaml"
CHECKS = {
    "prompt": {"live_agent", "saved_configuration", "running_evaluation"},
    "use_case": {"live_agent", "open_prompt", "running_evaluation"},
    "scorer": {"saved_configuration"},
}
TONES = {"ok", "warn", "bad", "accent", "muted"}  # the brand's badge tones (ui.tsx TONES)
STATUS_CODES = ("live", "active", "draft", "paused", "retired")
FILTER_VALUES = {
    "agents": {"all", "live", "draft", "paused", "retired"},
    "prompts": {"all", "published", "retired"},
    "use_cases": {"all", "active", "paused", "retired"},
}


@dataclass(frozen=True)
class Filter:
    options: tuple[str, ...]
    default: str

    def as_dict(self) -> dict:
        return {"options": list(self.options), "default": self.default}


@dataclass(frozen=True)
class Lifecycle:
    protected_use_cases: frozenset[str] = frozenset({"use_case_studio"})
    protected_prompts: frozenset[str] = frozenset({"studio_scorer_draft", "studio_dataset_draft"})
    protect_default_agent: bool = True
    refuse_while: dict[str, frozenset[str]] = field(
        default_factory=lambda: {k: frozenset(v) for k, v in CHECKS.items()}
    )
    freeze_retired_use_cases: bool = True
    filters: dict[str, Filter] = field(
        default_factory=lambda: {
            "agents": Filter(("all", "live", "retired"), "all"),
            "prompts": Filter(("all", "published", "retired"), "all"),
            "use_cases": Filter(("all", "active", "retired"), "all"),
        }
    )
    releases_enabled: bool = True
    keep_previous: bool = True
    slot_current: str = "current"
    slot_previous: str = "previous"
    sync_actor: str = "lighthouse-sync"
    app_actor: str = "lighthouse-app"
    statuses: dict[str, dict[str, str]] = field(
        default_factory=lambda: {
            "live": {"label": "live", "tone": "ok"},
            "active": {"label": "active", "tone": "ok"},
            "draft": {"label": "draft", "tone": "muted"},
            "paused": {"label": "paused", "tone": "warn"},
            "retired": {"label": "retired", "tone": "bad"},
        }
    )
    use_case_status_column: bool = True

    def display(self) -> dict:
        """What the pages need to show statuses (sent with each list)."""
        return {"statuses": self.statuses, "columns": {"use_cases": {"status": self.use_case_status_column}}}

    def checks(self, kind: str, check: str) -> bool:
        """Is ``check`` one of the things that block retiring a ``kind`` (prompt, use_case, scorer)?"""
        return check in self.refuse_while.get(kind, frozenset())

    def filters_dict(self) -> dict:
        return {k: f.as_dict() for k, f in self.filters.items()}


def _names(raw: Any, where: str) -> frozenset[str]:
    if raw is None:
        return frozenset()
    if not isinstance(raw, list) or not all(isinstance(x, str) and x for x in raw):
        raise ConfigurationError(f"{where} must be a list of names")
    return frozenset(raw)


def _text(raw: Any, default: str, where: str) -> str:
    value = default if raw is None else raw
    if not isinstance(value, str) or not value.strip() or len(value) > 60:
        raise ConfigurationError(f"{where} must be a short text")
    return value.strip()


def parse(data: dict, where: str = "lifecycle.yaml") -> Lifecycle:
    base = Lifecycle()
    retire, releases = data.get("retire") or {}, data.get("releases") or {}
    protected = retire.get("protected") or {}
    refuse = {}
    for kind, allowed in CHECKS.items():
        chosen = (retire.get("refuse_while") or {}).get(kind, sorted(allowed))
        names = _names(chosen, f"{where}: retire.refuse_while.{kind}")
        if names - allowed:
            raise ConfigurationError(
                f"{where}: retire.refuse_while.{kind} knows only {sorted(allowed)}, not {sorted(names - allowed)}"
            )
        refuse[kind] = names
    filters = dict(base.filters)
    for page, raw in (data.get("filters") or {}).items():
        if page not in FILTER_VALUES:
            raise ConfigurationError(f"{where}: filters.{page} is not a list page ({sorted(FILTER_VALUES)})")
        options = tuple(raw.get("options") or ())
        default = raw.get("default", options[0] if options else None)
        if not options or set(options) - FILTER_VALUES[page] or default not in options:
            raise ConfigurationError(
                f"{where}: filters.{page} needs options from {sorted(FILTER_VALUES[page])} and a default among them"
            )
        filters[page] = Filter(options, default)
    statuses = {k: dict(v) for k, v in base.statuses.items()}
    for code, raw in (data.get("statuses") or {}).items():
        if code not in STATUS_CODES or not isinstance(raw, dict):
            raise ConfigurationError(f"{where}: statuses.{code} is not a status ({list(STATUS_CODES)})")
        tone = raw.get("tone", statuses[code]["tone"])
        if tone not in TONES:
            raise ConfigurationError(f"{where}: statuses.{code}.tone must be one of {sorted(TONES)}")
        statuses[code] = {
            "label": _text(raw.get("label"), statuses[code]["label"], f"{where}: statuses.{code}.label"),
            "tone": tone,
        }
    columns = (data.get("columns") or {}).get("use_cases") or {}
    slots = releases.get("slots") or {}
    current = _text(slots.get("current"), base.slot_current, f"{where}: releases.slots.current")
    previous = _text(slots.get("previous"), base.slot_previous, f"{where}: releases.slots.previous")
    if current == previous:
        raise ConfigurationError(f"{where}: releases.slots.current and previous must differ")
    return Lifecycle(
        protected_use_cases=_names(
            protected.get("use_cases", sorted(base.protected_use_cases)), f"{where}: retire.protected.use_cases"
        ),
        protected_prompts=_names(
            protected.get("prompts", sorted(base.protected_prompts)), f"{where}: retire.protected.prompts"
        ),
        protect_default_agent=bool(protected.get("default_agent", True)),
        refuse_while=refuse,
        freeze_retired_use_cases=bool(retire.get("freeze_retired_use_cases", True)),
        filters=filters,
        releases_enabled=bool(releases.get("enabled", True)),
        keep_previous=bool(releases.get("keep_previous", True)),
        slot_current=current,
        slot_previous=previous,
        sync_actor=_text(releases.get("sync_actor"), base.sync_actor, f"{where}: releases.sync_actor"),
        app_actor=_text(releases.get("app_actor"), base.app_actor, f"{where}: releases.app_actor"),
        statuses=statuses,
        use_case_status_column=bool(columns.get("status", True)),
    )


@lru_cache(maxsize=4)
def load_lifecycle(path: Path | None = None) -> Lifecycle:
    """config/lifecycle.yaml (the shipped defaults when the file is missing)."""
    path = Path(path) if path else LIFECYCLE_FILE
    if not path.exists():
        return Lifecycle()
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigurationError(f"Cannot read {path.name}") from exc
    return parse(data, path.name)
