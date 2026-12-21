"""Saved evaluation configurations (US5, ADR-030): what may be chosen, saving, and turning one back into
the spec and records of a run. The model itself is ``eval_config.py``.

Everything a configuration pins is verified again before each run: the records and the scorer files against
their SHA-256, the gates against the version they had, and that every scorer is still approved. If something
differs the run stops (``EvalConfigOutdated``) instead of quietly measuring something else. The same test
decides whether a run of it still counts as evidence for approving a prompt (``current_version``).
"""

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable

from ..builtin_gates import BUILTIN_JUDGES, GateSettings
from ..eval_config import (
    CONFIG_ID,
    CUSTOM,
    MAX_RUNS,
    MIN_THRESHOLD,
    PROMPT_REF,
    SPEC,
    EvalConfig,
    EvalConfigInvalid,
    EvalConfigNotFound,
    EvalConfigOutdated,
    ScorerPin,
    base_spec,
    records_digest,
    settings_version,
    spec_for,
)
from ..exceptions import ConfigurationError, LighthouseError
from ..rubric import EvalSpec, Scoring, load_spec
from ..scorer_format import ScorerFile, parse
from .scorer_review import APPROVED


@dataclass(frozen=True)
class Selection:
    """What a person chose; nothing in it is trusted."""

    name: str
    prompt_name: str
    prompts: tuple[str, ...]
    models: tuple[str, ...]
    dataset_name: str
    dataset_version: str
    scorers: tuple[tuple[str, str, str], ...]  # (source, kind, name)
    scoring: Scoring


@dataclass(frozen=True)
class ReadyConfig:
    config: EvalConfig
    spec: EvalSpec
    records: list[dict]
    dataset_label: str


def seed_dataset(use_case_id: str) -> str:
    return f"golden:{use_case_id}"


class EvalConfigs:
    def __init__(
        self,
        query: Callable[[str], list[dict]],
        execute: Callable[[str], Any],
        queries: Callable[[], Any],
        experiments,
        scorers,
        snapshots,
        models: dict,
        judge_model: str,
        logger: logging.Logger,
    ):
        self._query, self._execute, self._queries = query, execute, queries
        self.experiments, self._scorers, self._snapshots = experiments, scorers, snapshots
        self._models, self._judge_model, self._logger = models, judge_model, logger

    # --------------------------------------------------------------- always-on part
    def _settings(self, use_case_id: str) -> GateSettings | None:
        """None: the use case is defined in config/evals."""
        self.experiments.require_use_case(use_case_id)
        row = self.experiments.use_case_row(use_case_id)
        return None if row is None else GateSettings(tuple(row["output_fields"]), row["decision_field"])

    def base(self, use_case_id: str, prompt_name: str = "") -> tuple[EvalSpec, str]:
        """(the spec with every gate, its version)"""
        settings = self._settings(use_case_id)
        if settings is None:
            spec = load_spec(use_case_id)
            return spec, spec.scorer_version
        return base_spec(use_case_id, prompt_name, settings), settings_version(settings)

    def records(self, use_case_id: str, name: str, version: str) -> list[dict]:
        if name == seed_dataset(use_case_id):
            spec, _ = self.base(use_case_id)
            if spec.dataset_path is None or version != spec.dataset_version:
                raise EvalConfigOutdated([f"golden dataset: {name} is no longer at {version}"])
            from ..evaluation import load_golden_records

            return load_golden_records(spec.dataset_path)
        number = version[1:] if version.startswith("v") else ""
        found = self._snapshots.load(name, int(number)) if number.isdigit() else None
        if not found:
            raise EvalConfigOutdated([f"golden dataset: no saved copy of {name} {version}"])
        return found

    # --------------------------------------------------------------------- choose
    def options(self, org_id: str, use_case_id: str, prompts: list[dict], datasets: list[dict]) -> dict[str, Any]:
        """Everything that may be chosen. ``prompts`` [{name, versions}] and ``datasets`` [{name, label,
        versions: [{version, records}]}] are those of the organization; the seed file is added here."""
        base, _ = self.base(use_case_id)
        if base.dataset_path is not None:
            seed = {
                "name": seed_dataset(use_case_id),
                "label": "golden set (seed file)",
                "versions": [
                    {
                        "version": base.dataset_version,
                        "records": len(self.records(use_case_id, seed_dataset(use_case_id), base.dataset_version)),
                    }
                ],
            }
            datasets = [seed, *datasets]
        scorers = [{"source": SPEC, "kind": "rubric", "name": c.name, "weight": c.weight} for c in base.rubric]
        scorers += [
            {"source": SPEC, "kind": "judge", "name": k, "weight": 1.0}
            for k in base.judge_kinds()
            if k not in BUILTIN_JUDGES
        ]
        scorers += [
            {"source": CUSTOM, "kind": s["kind"], "name": s["name"], "version": int(s["approved_version"])}
            for s in self._scorers.list(org_id, use_case_id)
            if s.get("approved_version")
        ]
        return {
            "prompts": prompts,
            "datasets": datasets,
            "scorers": scorers,
            "always": [g.name for g in base.hard_gates] + list(BUILTIN_JUDGES),
            "models": sorted(
                k for k, m in self._models.items() if m.kind == "gateway"
            ),  # canned answers are no evidence
            "judge_model": self._judge_model,
            "scoring": {
                "rubric_weight": base.scoring.rubric_weight,
                "judge_weight": base.scoring.judge_weight,
                "pass_threshold": base.scoring.pass_threshold,
            },
            "min_threshold": self._min_threshold(base),
            "max_runs": MAX_RUNS,
        }

    @staticmethod
    def _min_threshold(base: EvalSpec) -> float:
        """A reviewed spec's threshold cannot be lowered by a configuration."""
        return MIN_THRESHOLD if base.source == "platform" else base.scoring.pass_threshold

    def create(
        self, org_id: str, use_case_id: str, choice: Selection, options: dict[str, Any], created_by: str | None
    ) -> EvalConfig:
        """EvalConfigInvalid lists everything that is wrong with the choice."""
        errors = self._errors(org_id, use_case_id, choice, options)
        if errors:
            raise EvalConfigInvalid(errors)
        offered = {(s["source"], s["kind"], s["name"]): s for s in options["scorers"]}
        pins = tuple(sorted(self._pin(org_id, use_case_id, offered[key]) for key in dict.fromkeys(choice.scorers)))
        records = self.records(use_case_id, choice.dataset_name, choice.dataset_version)
        _, base_version = self.base(use_case_id, choice.prompt_name)
        config = EvalConfig(
            uuid.uuid4().hex[:12],
            org_id,
            use_case_id,
            choice.name.strip(),
            choice.prompt_name,
            tuple(dict.fromkeys(choice.prompts)),
            tuple(dict.fromkeys(choice.models)),
            self._judge_model,
            choice.dataset_name,
            choice.dataset_version,
            records_digest(records),
            pins,
            base_version,
            choice.scoring,
            created_by,
            datetime.now(timezone.utc),
        )
        self._execute(self._queries().insert_row("eval_config", config.row()))
        self._logger.info(
            "eval_config_saved",
            extra={"reason": f"{use_case_id}/{config.config_id}", "kpi_name": "eval_configs_saved", "kpi_value": 1},
        )
        return config

    def _errors(self, org_id: str, use_case_id: str, c: Selection, options: dict[str, Any]) -> list[str]:
        errors = []
        if not 3 <= len(c.name.strip()) <= 80:
            errors.append("name: needs 3 to 80 characters")
        elif any(e.name.lower() == c.name.strip().lower() for e in self.list(org_id, use_case_id)):
            errors.append("name: another configuration of this use case has it")
        prompt = next((p for p in options["prompts"] if p["name"] == c.prompt_name), None)
        if prompt is None:
            errors.append("prompt: choose one of the listed prompts")
        elif not c.prompts:
            errors.append("prompt: choose at least one version")
        else:
            unknown = [p for p in c.prompts if not PROMPT_REF.match(p) or (p.isdigit() and p not in prompt["versions"])]
            if unknown:
                errors.append(f"prompt: no version {', '.join(unknown)}")
        if not c.models or set(c.models) - set(options["models"]):
            errors.append("models: choose at least one of the listed models")
        if len(set(c.prompts)) * len(set(c.models)) > MAX_RUNS:
            errors.append(f"prompts and models: at most {MAX_RUNS} runs (versions x models) in one configuration")
        dataset = next((d for d in options["datasets"] if d["name"] == c.dataset_name), None)
        if dataset is None or c.dataset_version not in {v["version"] for v in dataset["versions"]}:
            errors.append("golden dataset: choose one and one of its versions")
        offered = {(s["source"], s["kind"], s["name"]) for s in options["scorers"]}
        if not c.scorers or set(c.scorers) - offered:
            errors.append("prompt scorers: choose at least one of the listed ones")
        rubric = [name for _, kind, name in set(c.scorers) if kind == "rubric"]
        for name in sorted({n for n in rubric if rubric.count(n) > 1}):
            errors.append(f"prompt scorers: two rubric criteria are called {name}; choose one of them")
        s = c.scoring
        if min(s.rubric_weight, s.judge_weight) < 0 or s.rubric_weight + s.judge_weight <= 0:
            errors.append("weights: must be 0 or more, and not both 0")
        elif (rubric and s.rubric_weight == 0) or (
            any(kind == "judge" for _, kind, _ in c.scorers) and s.judge_weight == 0
        ):
            errors.append("weights: a chosen prompt scorer would count for nothing; raise its weight or leave it out")
        if not options["min_threshold"] <= s.pass_threshold <= 1:
            errors.append(f"pass threshold: between {options['min_threshold']:.0%} and 100%")
        if not options["judge_model"]:
            errors.append("judge model: none is set up in this environment")
        return errors

    def _pin(self, org_id: str, use_case_id: str, offered: dict) -> ScorerPin:
        if offered["source"] == SPEC:
            return ScorerPin(SPEC, offered["kind"], offered["name"])
        pin = ScorerPin(
            CUSTOM,
            offered["kind"],
            offered["name"],
            offered["version"],
            self._approved(org_id, use_case_id, offered["name"], offered["version"]).sha256,
        )
        self._scorers.load(org_id, use_case_id, pin.name, pin.version)  # the file is there and unchanged
        return pin

    def _approved(self, org_id: str, use_case_id: str, name: str, version: int):
        found = next((v for v in self._scorers.versions(org_id, use_case_id, name) if v.version == version), None)
        if found is None or found.status != APPROVED:
            raise EvalConfigOutdated([f"prompt scorer: {name} v{version} is not approved"])
        return found

    # ----------------------------------------------------------------------- read
    def list(self, org_id: str, use_case_id: str) -> list[EvalConfig]:
        """Newest first, without archived ones."""
        return [EvalConfig.from_row(r) for r in self._query(self._queries().eval_configs(org_id, use_case_id))]

    def using(self, prompt_name: str) -> list[str]:
        """Names of every configuration (not archived) of the prompt, whatever versions it chose."""
        return [
            f"{r['name']} ({r['use_case_id']})"
            for r in self._query(self._queries().eval_configs_of_prompt(prompt_name))
        ]

    def pinning(self, prompt_name: str, version: str) -> list[str]:
        """Names of the configurations (not archived) that pin this exact version number; ``latest`` and
        ``@champion`` float to another version, so they do not keep it."""
        found = []
        for row in self._query(self._queries().eval_configs_of_prompt(prompt_name)):
            try:
                refs = [str(p) for p in json.loads(row["prompts"] or "[]")]
            except ValueError:
                refs = []
            if str(version) in refs:
                found.append(f"{row['name']} ({row['use_case_id']})")
        return found

    def using_scorer(self, org_id: str, use_case_id: str, name: str, version: int) -> list[str]:
        """Names of the use case's configurations (not archived) that chose this version of a custom scorer."""
        return [
            c.name
            for c in self.list(org_id, use_case_id)
            if any((p.source, p.name, p.version) == (CUSTOM, name, version) for p in c.scorers)
        ]

    def using_model(self, key: str) -> int:
        """How many configurations (not archived), in every organization, run or judge with this model."""
        found = 0
        for row in self._query(self._queries().eval_config_models()):
            try:
                models = json.loads(row["models"] or "[]")
            except ValueError:
                models = []
            found += key == row["judge_model"] or key in models
        return found

    def runs(self, config_ids: list[str]) -> list[dict]:
        """Their evaluation runs, newest first."""
        return self._query(self._queries().runs_of_configs(config_ids)) if config_ids else []

    def by_id(self, config_id: str) -> EvalConfig:
        rows = self._query(self._queries().eval_config(config_id)) if CONFIG_ID.match(config_id or "") else []
        if not rows:
            raise EvalConfigNotFound(str(config_id)[:20])
        return EvalConfig.from_row(rows[0])

    def get(self, org_id: str, use_case_id: str, config_id: str) -> EvalConfig:
        found = self.by_id(config_id)
        if (found.org_id, found.use_case_id) != (org_id, use_case_id):
            raise EvalConfigNotFound(config_id)
        return found

    def archive(self, config: EvalConfig, archived_by: str | None) -> None:
        self._execute(self._queries().archive_eval_config(config.config_id, archived_by, datetime.now(timezone.utc)))

    # ------------------------------------------------------------------------ run
    def _verified(self, config: EvalConfig) -> tuple[EvalSpec, dict[str, ScorerFile]]:
        if config.archived_at is not None:
            raise EvalConfigOutdated(["the configuration was archived"])
        base, version = self.base(config.use_case_id, config.prompt_name)
        if version != config.base_version:
            raise EvalConfigOutdated(["the always-on rules or the evaluation spec of this use case changed"])
        files = {}
        for pin in (p for p in config.scorers if p.source == CUSTOM):
            if self._approved(config.org_id, config.use_case_id, pin.name, pin.version).sha256 != pin.sha256:
                raise EvalConfigOutdated([f"prompt scorer: {pin} is not the file that was chosen"])
            files[pin.name] = parse(self._scorers.load(config.org_id, config.use_case_id, pin.name, pin.version))
        return base, files

    def prepare(self, config: EvalConfig) -> ReadyConfig:
        """The spec and records of a run, verified against what was pinned."""
        base, files = self._verified(config)
        if config.judge_model not in self._models or set(config.models) - set(self._models):
            raise EvalConfigOutdated(["models: one of them is not set up in this environment any more"])
        records = self.records(config.use_case_id, config.dataset_name, config.dataset_version)
        if records_digest(records) != config.dataset_digest:
            raise EvalConfigOutdated(
                [f"golden dataset: the records of {config.dataset_name} {config.dataset_version} changed"]
            )
        seed = config.dataset_name == seed_dataset(config.use_case_id)
        label = base.dataset_path.name if seed else f"mlflow:{config.dataset_name}"
        return ReadyConfig(config, spec_for(config, base, files), records, label)

    def current_version(self, config_id: str) -> str | None:
        """Its scorer version while a run of it still counts as evidence, else None."""
        try:
            config = self.by_id(config_id)
            self._verified(config)
        except LighthouseError as exc:
            self._logger.info("eval_config_not_current", extra={"reason": f"{config_id}: {exc}"})
            return None
        return config.scorer_version

    def experiment_name(self, config: EvalConfig) -> str | None:
        """The MLflow experiment of a use case made in the app; None: found by the spec's name."""
        if self._settings(config.use_case_id) is None:
            return None
        experiment_id = self.experiments.experiment_id_of(config.use_case_id)
        return self.experiments.get(experiment_id).name


def current_scorer_version(params: dict[str, str], configs: Callable[[], EvalConfigs | None]) -> str | None:
    """What ``scorer_version`` of a run must be for its evidence to count today: that of its configuration,
    or of its evaluation spec. None when that no longer exists."""
    if params.get("eval_config"):
        found = configs()
        return found.current_version(params["eval_config"]) if found is not None else None
    try:
        return load_spec(params.get("eval_spec", "")).scorer_version
    except ConfigurationError:
        return None


def build_eval_configs(profile, logger: logging.Logger, query, execute, experiments=None, scorers=None) -> EvalConfigs:
    from .dataset_versions import SqlSnapshotStore
    from .model_admin import OfferedModels
    from .queries import queries_for
    from .runtime import platform_names
    from .scorer_repository import ScorerRepository
    from .scorer_store import build_scorer_store
    from .use_cases import build_use_case_experiments

    queries, names = queries_for(profile), platform_names(profile)
    return EvalConfigs(
        query,
        execute,
        lambda: queries,
        experiments or build_use_case_experiments(profile, logger, query, execute, lambda: queries),
        scorers or ScorerRepository(build_scorer_store(profile.platform), query, execute, lambda: queries, logger),
        SqlSnapshotStore(names.table("eval_dataset_snapshot"), query, execute, logger, queries.dialect),
        OfferedModels(profile),
        profile.default_judge_model,
        logger,
    )
