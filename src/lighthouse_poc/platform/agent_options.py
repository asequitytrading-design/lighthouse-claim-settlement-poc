"""Choices of the Agent Registry Marketplace form and of `agent:` blocks (config/agent_options.yaml).

Agent types, risk tiers (with how to choose one) and the interface an agent needs to open in this app
are configuration: another organization edits the file, not the code. Agent statuses keep fixed codes
(the registry's ``runnable`` rule needs "live"); the file gives their wording only.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml

from ..config import PROJECT_ROOT
from ..exceptions import ConfigurationError

OPTIONS_FILE = PROJECT_ROOT / "config" / "agent_options.yaml"
FIXED_STATUSES = ("draft", "live", "paused", "retired")
_CODE_CHARS = set("abcdefghijklmnopqrstuvwxyz0123456789_")


@dataclass(frozen=True)
class Choice:
    code: str
    label: str
    description: str

    def as_dict(self) -> dict:
        return {"code": self.code, "label": self.label, "description": self.description}


@dataclass(frozen=True)
class RiskFactor:
    name: str
    low: str
    medium: str
    high: str


@dataclass(frozen=True)
class AgentOptions:
    types: tuple[Choice, ...]
    statuses: tuple[Choice, ...]
    tiers: tuple[Choice, ...]
    how_to_choose: str
    factors: tuple[RiskFactor, ...]
    app_interfaces: tuple[str, ...]

    @property
    def type_codes(self) -> tuple[str, ...]:
        return tuple(c.code for c in self.types)

    @property
    def tier_codes(self) -> tuple[str, ...]:
        return tuple(c.code for c in self.tiers)

    def as_dict(self) -> dict:
        return {
            "types": [c.as_dict() for c in self.types],
            "statuses": [c.as_dict() for c in self.statuses if c.code != "retired"],  # the form; Retire retires
            "risk_tiers": {
                "tiers": [c.as_dict() for c in self.tiers],
                "how_to_choose": self.how_to_choose,
                "factors": [vars(f) for f in self.factors],
            },
            "app_interfaces": list(self.app_interfaces),
        }


def _choices(raw: object, key: str, where: str) -> tuple[Choice, ...]:
    if not isinstance(raw, list) or not raw:
        raise ConfigurationError(f"{where}: '{key}' must be a non-empty list")
    out = []
    for i, item in enumerate(raw, start=1):
        if not isinstance(item, dict) or not all(
            isinstance(item.get(k), str) and item[k].strip() for k in ("code", "label", "description")
        ):
            raise ConfigurationError(f"{where}: {key} entry {i} needs code, label and description")
        code = item["code"].strip()
        if not set(code) <= _CODE_CHARS or len(code) > 40:
            raise ConfigurationError(f"{where}: {key} code {code!r} must be [a-z0-9_] (at most 40)")
        out.append(Choice(code, item["label"].strip(), " ".join(item["description"].split())))
    codes = [c.code for c in out]
    if len(codes) != len(set(codes)):
        raise ConfigurationError(f"{where}: {key} codes must be unique ({codes})")
    return tuple(out)


def load_agent_options(path: Path | None = None) -> AgentOptions:
    """Read and check the file; every problem names the file and the key."""
    path = Path(path or OPTIONS_FILE)
    where = f"config/{path.name}"
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigurationError(f"Cannot read {where}") from exc
    if not isinstance(raw, dict):
        raise ConfigurationError(f"{where}: must be a mapping")
    statuses = _choices(raw.get("statuses"), "statuses", where)
    if tuple(c.code for c in statuses) != FIXED_STATUSES:
        raise ConfigurationError(
            f"{where}: statuses must be exactly {list(FIXED_STATUSES)} in this order "
            "(the codes are the registry's; change only labels and descriptions)"
        )
    risk = raw.get("risk_tiers")
    if not isinstance(risk, dict):
        raise ConfigurationError(f"{where}: 'risk_tiers' must be a mapping with tiers, how_to_choose and factors")
    factors = []
    for i, f in enumerate(risk.get("factors") or [], start=1):
        if not isinstance(f, dict) or not all(
            isinstance(f.get(k), str) and f[k].strip() for k in ("name", "low", "medium", "high")
        ):
            raise ConfigurationError(f"{where}: risk factor {i} needs name, low, medium and high")
        factors.append(RiskFactor(*(" ".join(f[k].split()) for k in ("name", "low", "medium", "high"))))
    how = risk.get("how_to_choose")
    if not isinstance(how, str) or not how.strip():
        raise ConfigurationError(f"{where}: risk_tiers.how_to_choose is required")
    interfaces = raw.get("app_interfaces")
    if (
        not isinstance(interfaces, list)
        or not interfaces
        or not all(isinstance(x, str) and x and set(x) <= _CODE_CHARS for x in interfaces)
    ):
        raise ConfigurationError(f"{where}: 'app_interfaces' must be a non-empty list of [a-z0-9_] names")
    return AgentOptions(
        types=_choices(raw.get("types"), "types", where),
        statuses=statuses,
        tiers=_choices(risk.get("tiers"), "risk_tiers.tiers", where),
        how_to_choose=" ".join(how.split()),
        factors=tuple(factors),
        app_interfaces=tuple(interfaces),
    )


_cache: dict[tuple[str, float], AgentOptions] = {}


def agent_options(path: Path | None = None) -> AgentOptions:
    """The options, read again when the file changes (kept per path and modification time)."""
    path = Path(path or OPTIONS_FILE)
    try:
        key = (str(path), path.stat().st_mtime)
    except OSError as exc:
        raise ConfigurationError(f"Cannot read config/{path.name}") from exc
    if key not in _cache:
        _cache.clear()
        _cache[key] = load_agent_options(path)
    return _cache[key]
