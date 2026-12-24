"""Feature switches (ADR-027): which parts of the app are visible and mounted.

Defaults come from ``config/features.yaml``; the environment variable ``LIGHTHOUSE_FEATURES``
overrides them with a comma list of ``+feature`` / ``-feature`` (a bare name means ``+``) or ``all``.
A feature that is off is hidden in the UI (the UI reads the map from ``/api/bootstrap``, PF4) and its API
routes answer with a catalogued "turned off" notice. Nothing is deleted: switching it back on
restores everything.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

import yaml

from .config import PROJECT_ROOT
from .exceptions import ConfigurationError

FEATURES_ENV_VAR = "LIGHTHOUSE_FEATURES"
FEATURES_FILE = PROJECT_ROOT / "config" / "features.yaml"

# feature -> API path prefixes it owns. Features without prefixes only show or hide UI.
API_PREFIXES: Mapping[str, tuple[str, ...]] = {
    "home": (),
    "registry": ("/api/prompts",),
    "review": ("/api/review",),
    "evals": ("/api/evals",),
    "datasets": ("/api/datasets",),
    "usecases": ("/api/usecases", "/api/experiments", "/api/scorers"),
    "playground": ("/api/playground",),
    "scorers": ("/api/scorer-library",),
    "observability": ("/api/dashboard", "/api/usage", "/api/traces"),
    "lakebase": (),
    "agents": ("/api/chat", "/api/sessions", "/api/cache"),  # agent chat: conversations and the answer cache
    "agents_old": ("/api/agents",),  # the earlier Agents page ("Agent Registry Old") and its list
    "agent_marketplace": ("/api/agents/marketplace",),  # the Agent Registry: more specific than "agents_old"
    "models": ("/api/platform/models", "/api/platform/model-upgrades"),
    "model_governance": (
        "/api/platform/model-register",
        "/api/platform/model-parameters",
        "/api/platform/model-assessments",
    ),  # MM8; MM9 to MM11 add their routes here
    "gateway": ("/api/platform/gateway",),
    "doctor": ("/api/platform/doctor",),
    "cli_guide": ("/api/cli",),
    "access": ("/api/access",),
    "activity": (
        "/api/jobs",
        "/api/platform/job-limits",  # the Job limits page (X-68)
    ),  # background jobs and their live updates (Q4), the Activity page (Q5); evaluations follow it (Q6)
    "roadmap": (),
}
KNOWN_FEATURES = tuple(API_PREFIXES)


@dataclass(frozen=True)
class Features:
    """The resolved on/off state of every feature."""

    state: Mapping[str, bool]

    def enabled(self, feature: str) -> bool:
        if feature not in self.state:
            raise ConfigurationError(f"Unknown feature '{feature}'. Known: {list(KNOWN_FEATURES)}")
        return self.state[feature]

    def as_dict(self) -> dict[str, bool]:
        return {name: self.state[name] for name in KNOWN_FEATURES}

    def feature_for_path(self, path: str) -> str | None:
        """The feature that owns an API path (the longest matching prefix: /api/agents/marketplace belongs to
        agent_marketplace, /api/agents to agents_old), or None when the path belongs to no switchable feature."""
        owner, longest = None, -1
        for feature, prefixes in API_PREFIXES.items():
            for p in prefixes:
                if (path == p or path.startswith(p + "/")) and len(p) > longest:
                    owner, longest = feature, len(p)
        return owner

    def blocks(self, path: str) -> str | None:
        """The name of the switched-off feature that owns ``path``, else None."""
        feature = self.feature_for_path(path)
        return feature if feature is not None and not self.state[feature] else None


def _defaults(path: Path) -> dict[str, bool]:
    if not path.is_file():
        return {name: True for name in KNOWN_FEATURES}  # no file: everything on (legacy behaviour)
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise ConfigurationError(f"{path.name} is not valid YAML") from exc
    declared = raw.get("features")
    if not isinstance(declared, Mapping):
        raise ConfigurationError(f"{path.name} needs a 'features' mapping")
    unknown = sorted(set(declared) - set(KNOWN_FEATURES))
    if unknown:
        raise ConfigurationError(f"{path.name}: unknown feature(s) {unknown}. Known: {list(KNOWN_FEATURES)}")
    return {name: bool(declared.get(name, False)) for name in KNOWN_FEATURES}


def load_features(env: Mapping[str, str] | None = None, path: Path | None = None) -> Features:
    """Defaults from the YAML file, then the LIGHTHOUSE_FEATURES overrides."""
    env = os.environ if env is None else env
    state = _defaults(path or FEATURES_FILE)
    for token in (t.strip() for t in (env.get(FEATURES_ENV_VAR) or "").split(",")):
        if not token or token.lower() == "default":  # "default": no change (a deploy cannot send an empty value)
            continue
        if token.lower() == "all":
            state = {name: True for name in KNOWN_FEATURES}
            continue
        on = not token.startswith("-")
        name = token.lstrip("+-").strip()
        if name not in state:
            raise ConfigurationError(f"{FEATURES_ENV_VAR}: unknown feature '{name}'. Known: {list(KNOWN_FEATURES)}")
        state[name] = on
    return Features(state)
