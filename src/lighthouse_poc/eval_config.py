"""An evaluation configuration: exactly what a run uses (US5, US-D9, ADR-030).

It pins one dataset version (by content), the chosen scorers with their versions, the prompts, the models and
the scoring rules. It is never changed after saving: another selection is another configuration, so two runs
of the same configuration can be compared. The built-in gates (or, for a use case of config/evals, the gates
of its spec) and the safety judge are always added; nobody can leave them out.

A prompt is a version number, or ``latest`` / ``@champion``: then the configuration says "the same test for
whatever version that is", and the run records the version it found.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from typing import Any, Iterable

from .builtin_gates import BUILTIN_JUDGES, GateSettings, builtin_gates
from .exceptions import LighthouseError
from .model_names import current_model_name
from .rubric import EvalSpec, Scoring
from .scorer_format import ScorerFile

CONFIG_ID = re.compile(r"^[0-9a-f]{12}$")
PROMPT_REF = re.compile(r"^([1-9]\d{0,5}|latest|@champion)$")
FLOATING = ("latest", "@champion")
MAX_RUNS = 12  # prompts x models of one configuration
MIN_THRESHOLD = 0.5  # below this "ready for human review" would say nothing
SPEC, CUSTOM = "spec", "custom"


class _WithPoints(LighthouseError):
    """``errors``: the points shown to the person, one sentence each."""

    def __init__(self, errors: Iterable[str]):
        self.errors = list(errors)
        super().__init__("; ".join(self.errors))


class EvalConfigInvalid(_WithPoints):
    """The selection cannot be evaluated."""


class EvalConfigOutdated(_WithPoints):
    """Something it pins is no longer what it was (or it was archived)."""


class EvalConfigNotFound(LighthouseError):
    """No such configuration in this organization and use case."""


@dataclass(frozen=True, order=True)
class ScorerPin:
    source: str  # spec: a criterion or judge of config/evals | custom: a scorer version
    kind: str  # rubric | judge
    name: str
    version: int | None = None  # custom only
    sha256: str | None = None  # custom only: the file this version had

    def as_dict(self) -> dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if v is not None}

    def __str__(self) -> str:
        return f"{self.name} v{self.version}" if self.version else self.name


@dataclass(frozen=True)
class EvalConfig:
    config_id: str
    org_id: str
    use_case_id: str
    name: str
    prompt_name: str
    prompts: tuple[str, ...]
    models: tuple[str, ...]
    judge_model: str
    dataset_name: str  # golden:<use case> (the spec's seed file) or a dataset's full name
    dataset_version: str
    dataset_digest: str  # of the records themselves, see records_digest
    scorers: tuple[ScorerPin, ...]
    base_version: str  # the spec's version, or a digest of the use case's gate settings
    scoring: Scoring
    created_by: str | None = None
    created_at: datetime | None = None
    archived_at: datetime | None = None

    @property
    def digest(self) -> str:
        """Of everything that decides the result; not the name or who saved it."""
        pinned = {
            "prompt_name": self.prompt_name,
            "prompts": self.prompts,
            "models": self.models,
            "judge_model": self.judge_model,
            "dataset": [self.dataset_name, self.dataset_version, self.dataset_digest],
            "scorers": [s.as_dict() for s in self.scorers],
            "base": self.base_version,
            "scoring": asdict(self.scoring),
        }
        return hashlib.sha256(json.dumps(pinned, sort_keys=True).encode()).hexdigest()[:8]

    @property
    def scorer_version(self) -> str:
        return f"config:{self.config_id}:{self.digest}"

    @property
    def floating(self) -> bool:
        return any(p in FLOATING for p in self.prompts)

    def run_params(self) -> dict[str, str]:
        """What the MLflow run records next to the usual manifest."""
        return {
            "eval_config": self.config_id,
            "eval_config_name": self.name,
            "scorers": ", ".join(str(s) for s in self.scorers)[:500],
        }

    # ------------------------------------------------------------------ table row
    def row(self) -> dict[str, Any]:
        row = {
            k: getattr(self, k)
            for k in (
                "config_id",
                "org_id",
                "use_case_id",
                "name",
                "prompt_name",
                "judge_model",
                "dataset_name",
                "dataset_version",
                "dataset_digest",
                "base_version",
                "created_by",
                "created_at",
            )
        }
        return {
            **row,
            **asdict(self.scoring),
            "prompts": json.dumps(self.prompts),
            "models": json.dumps(self.models),
            "scorers": json.dumps([s.as_dict() for s in self.scorers]),
        }

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> "EvalConfig":
        plain = {
            k: row.get(k)
            for k in (
                "config_id",
                "org_id",
                "use_case_id",
                "name",
                "prompt_name",
                "judge_model",
                "dataset_name",
                "dataset_version",
                "dataset_digest",
                "base_version",
                "created_by",
                "created_at",
                "archived_at",
            )
        }
        plain["judge_model"] = current_model_name(plain["judge_model"])  # saved before X-22
        return cls(
            **plain,
            prompts=tuple(json.loads(row["prompts"])),
            models=tuple(current_model_name(m) for m in json.loads(row["models"])),
            scorers=tuple(ScorerPin(**s) for s in json.loads(row["scorers"])),
            scoring=Scoring(float(row["rubric_weight"]), float(row["judge_weight"]), float(row["pass_threshold"])),
        )


def records_digest(records: list[dict]) -> str:
    """The same for the same records in any order; IDs given by the store do not count."""
    lines = sorted(
        json.dumps({k: r.get(k) or {} for k in ("inputs", "expectations", "tags")}, sort_keys=True, default=str)
        for r in records
    )
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()


def settings_version(settings: GateSettings) -> str:
    """Pins the built-in gates of a use case made in the app."""
    body = json.dumps([list(settings.output_fields), settings.decision_field])
    return f"settings:{hashlib.sha256(body.encode()).hexdigest()[:8]}"


def base_spec(use_case_id: str, prompt_name: str, settings: GateSettings) -> EvalSpec:
    """The always-on part for a use case made in the app; scorers come from the configuration."""
    return EvalSpec(
        name=use_case_id,
        adapter="chat_prompt",
        prompt_name=prompt_name,
        dataset_path=None,
        dataset_name=None,
        dataset_version="unversioned",
        hard_gates=builtin_gates(settings),
        rubric=(),
        judges={},
        scoring=Scoring(),
        digest=settings_version(settings).split(":")[1],
        source="platform",
    )


def spec_for(config: EvalConfig, base: EvalSpec, files: dict[str, ScorerFile]) -> EvalSpec:
    """The spec a run of ``config`` is scored with: every gate of ``base`` and only the chosen scorers.
    ``files``: the custom scorers by name, already loaded and verified."""
    chosen = {(s.kind, s.name) for s in config.scorers if s.source == SPEC}
    custom = [files[s.name] for s in config.scorers if s.source == CUSTOM]
    rubric = tuple(c for c in base.rubric if ("rubric", c.name) in chosen) + tuple(
        f.as_criterion() for f in custom if f.kind == "rubric"
    )
    judges = {k: v for k, v in base.judges.items() if ("judge", k) in chosen}
    return replace(
        base,
        rubric=rubric,
        judges={**judges, **{j: True for j in BUILTIN_JUDGES}},
        custom_judges=tuple(f for f in custom if f.kind == "judge"),
        scoring=config.scoring,
        dataset_version=config.dataset_version,
        pinned_by=config.scorer_version,
    )
