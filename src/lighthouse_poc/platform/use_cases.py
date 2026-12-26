"""Use cases are MLflow experiments (ADR-030, US2; docs/spec-use-case-studio.md).

Three kinds of experiment:
  spec      a use case of config/evals, found by name (``tracking.use_case_experiment``); no table row.
            One use case can have several prompts, each with its own spec (`use_case:`, ADR-033)
  system    the shared experiment and those MLflow makes for its own gateway: listed, never assigned
  external  made outside the platform. Belongs to Platform Team until an administrator assigns it to
            an organization; from then on it is a managed use case of that organization

``use_case`` (revision 0012) holds what MLflow does not: label, organization, managed or not. Which
organization may see a use case is enforced from ``org_resource``, like prompts and datasets; the two are
written together, ``org_resource`` first, so a failure in between never widens access.
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Protocol

from ..access.model import DEFAULT_ORG_ID
from ..prompt_index.changes import changing_experiment
from ..exceptions import LighthouseError
from .scd2 import new_row, retire_values

CREATED_TAG = "lighthouse.use_case"  # on experiments made by the app: lets a failed creation be repeated
MAX_EXPERIMENTS = 5000  # read from MLflow at most; the page says when the list was cut


class ExperimentNotFound(LighthouseError):
    """No such experiment, or the person may not see it (the answer is the same)."""


class ExperimentNotAssignable(LighthouseError):
    """A system experiment, or the experiment of a use case from config/evals."""


class UseCaseNotFound(LighthouseError):
    """No use case with this name."""


class UseCaseNameTaken(LighthouseError):
    """Another use case or experiment has this name."""


class UseCaseHasScorers(LighthouseError):
    """Scorers and datasets belong to the organization that made them: the use case stays with them."""


def same_path(name: str) -> str:
    """Databricks may return /Shared/x for an experiment created as /Workspace/Shared/x."""
    return name[len("/Workspace") :] if name.startswith("/Workspace/") else name


@dataclass(frozen=True)
class Experiment:
    experiment_id: str
    name: str
    tags: dict[str, str]
    updated_ms: int | None = None


class ExperimentSource(Protocol):
    def list(self, limit: int) -> list[Experiment]: ...

    def create(self, name: str, tags: dict[str, str]) -> str: ...

    def rename(self, experiment_id: str, name: str) -> None: ...


class MlflowExperiments:
    """Active experiments of the tracking server, newest first."""

    def list(self, limit: int) -> list[Experiment]:
        import mlflow

        found = mlflow.search_experiments(max_results=limit, order_by=["last_update_time DESC"])
        return [Experiment(str(e.experiment_id), e.name, dict(e.tags or {}), e.last_update_time) for e in found]

    def create(self, name: str, tags: dict[str, str]) -> str:
        import mlflow

        with changing_experiment():
            return str(mlflow.MlflowClient().create_experiment(name, tags=tags))

    def rename(self, experiment_id: str, name: str) -> None:
        import mlflow

        with changing_experiment(experiment_id):
            mlflow.MlflowClient().rename_experiment(experiment_id, name)


@dataclass(frozen=True)
class UseCaseExperiment:
    experiment_id: str
    name: str  # the experiment's name in MLflow
    kind: str  # spec | system | external
    updated_ms: int | None = None
    use_case_id: str | None = None  # set once labelled or assigned (or the spec's name)
    label: str | None = None
    managed: bool = False
    org_id: str = DEFAULT_ORG_ID

    @property
    def assignable(self) -> bool:
        return self.kind == "external"

    def as_dict(self) -> dict[str, Any]:
        return {**self.__dict__, "assignable": self.assignable}


def slug_for(name: str, experiment_id: str, taken: Iterable[str]) -> str:
    """A stable identifier from the experiment's last path segment: safe in a URL and as a usage tag."""
    leaf = name.rstrip("/").rsplit("/", 1)[-1]
    slug = re.sub(r"[^a-z0-9]+", "_", leaf.lower()).strip("_")[:60] or "experiment"
    return slug if slug not in set(taken) else f"{slug}_{experiment_id}"


def build_use_case_experiments(profile, logger: logging.Logger, query, execute, queries) -> "UseCaseExperiments":
    from ..rubric import SPEC_DIR, use_case_of
    from ..tracking import use_case_experiment

    return UseCaseExperiments(
        MlflowExperiments(),
        query,
        execute,
        queries,
        profile.experiment,
        lambda: {p.stem: use_case_experiment(profile, p.stem) for p in SPEC_DIR.glob("*.yaml")},
        logger,
        use_case_of=use_case_of,
    )


class UseCaseExperiments:
    def __init__(
        self,
        source: ExperimentSource,
        query: Callable[[str], list[dict]],
        execute: Callable[[str], Any],
        queries: Callable[[], Any],
        shared: str,
        spec_experiments: Callable[[], dict[str, str]],
        logger: logging.Logger,
        ttl: float = 30.0,
        use_case_of: Callable[[str], str] = lambda spec: spec,
    ):
        self._source, self._query, self._execute = source, query, execute
        self._queries, self._shared, self._specs, self.logger = queries, shared, spec_experiments, logger
        self._ttl, self._cached = ttl, None
        self._use_case_of = use_case_of

    def _experiments(self) -> list[Experiment]:
        if self._cached is None or time.monotonic() - self._cached[0] > self._ttl:
            self._cached = (time.monotonic(), self._source.list(MAX_EXPERIMENTS))
        return self._cached[1]

    @property
    def truncated(self) -> bool:
        return len(self._experiments()) >= MAX_EXPERIMENTS

    def all(self) -> list[UseCaseExperiment]:
        """Every experiment with what the platform knows about it."""
        rows = {str(r["experiment_id"]): r for r in self._query(self._queries().linked_use_cases())}
        shared = same_path(self._shared)
        specs = {
            same_path(experiment): self._use_case_of(spec)
            for spec, experiment in self._specs().items()
            if experiment != self._shared
        }
        out = []
        for e in self._experiments():
            if same_path(e.name) in specs:
                out.append(
                    UseCaseExperiment(
                        e.experiment_id, e.name, "spec", e.updated_ms, specs[same_path(e.name)], managed=True
                    )
                )
            elif same_path(e.name) == shared or e.tags.get("mlflow.experiment.isGateway") == "true":
                out.append(UseCaseExperiment(e.experiment_id, e.name, "system", e.updated_ms))
            else:
                row = rows.get(e.experiment_id) or {}
                out.append(
                    UseCaseExperiment(
                        e.experiment_id,
                        e.name,
                        "external",
                        e.updated_ms,
                        row.get("use_case_id"),
                        row.get("label"),
                        bool(row.get("managed")),
                        (row.get("org_id") or DEFAULT_ORG_ID) if row.get("managed") else DEFAULT_ORG_ID,
                    )
                )
        return out

    def managed(self) -> list[UseCaseExperiment]:
        """External experiments that are use cases of an organization."""
        return [e for e in self.all() if e.kind == "external" and e.managed]

    def spec_ids(self) -> dict[str, str]:
        """use case of config/evals -> experiment ID, where the experiment exists already."""
        by_name = {same_path(e.name): e.experiment_id for e in self._experiments()}
        return {
            use_case: by_name[same_path(name)] for use_case, name in self._specs().items() if same_path(name) in by_name
        }

    def _spec_use_cases(self) -> set[str]:
        """Names taken by config/evals: the specs and their use cases."""
        return {name for spec in self._specs() for name in (spec, self._use_case_of(spec))}

    def all_names(self) -> set[str]:
        """Every use case name: of config/evals (specs and their use cases) and made or assigned in the app."""
        return self.names() | self._spec_use_cases()

    def spec_names(self) -> list[str]:
        return sorted(self._specs())

    def specs_of(self, use_case: str) -> list[str]:
        """The evaluation specs of a use case, one per prompt; also by the name of one of them."""
        wanted = self._use_case_of(use_case) if use_case in self._specs() else use_case
        return [s for s in self.spec_names() if self._use_case_of(s) == wanted]

    def adopt_earlier(self, spec: str) -> str | None:
        """A spec that joined a use case had an experiment of its own. The newest of those becomes the use case's
        experiment, with its runs; the others stay as they are (MLflow cannot move runs). Its earlier name, or None."""
        wanted = self._specs()[spec]
        members = self.specs_of(spec)
        by_name = {same_path(e.name): e for e in self._experiments()}
        if wanted == self._shared or self._use_case_of(spec) == spec or same_path(wanted) in by_name:
            return None
        earlier = [by_name[n] for n in (same_path(f"{self._shared.rstrip('/')}-{m}") for m in members) if n in by_name]
        if not earlier:
            return None
        newest = max(earlier, key=lambda e: e.updated_ms or 0)
        self._source.rename(newest.experiment_id, wanted)
        self.forget()
        self.logger.info("use_case_experiment_renamed", extra={"reason": f"experiment {newest.experiment_id}"})
        return newest.name

    def is_shared(self, experiment_id: str) -> bool:
        """The experiment that use cases without one of their own log to."""
        return any(
            same_path(e.name) == same_path(self._shared)
            for e in self._experiments()
            if e.experiment_id == str(experiment_id)
        )

    def forget(self) -> None:
        """Read the experiments again: one was made elsewhere."""
        self._cached = None

    def get(self, experiment_id: str) -> UseCaseExperiment:
        found = next((e for e in self.all() if e.experiment_id == str(experiment_id)), None)
        if found is None:
            raise ExperimentNotFound(f"experiment {experiment_id}")
        return found

    # --------------------------------------------------------------- use cases
    def _row(self, use_case_id: str) -> dict | None:
        return next(
            (
                r
                for r in self._query(self._queries().linked_use_cases())
                if r["use_case_id"] == use_case_id and r.get("managed")
            ),
            None,
        )

    def names(self) -> set[str]:
        """Every use case: of config/evals and made or assigned in the app."""
        return set(self._specs()) | {
            r["use_case_id"] for r in self._query(self._queries().linked_use_cases()) if r.get("managed")
        }

    def require_use_case(self, use_case_id: str) -> None:
        if use_case_id not in self._specs() and self._row(use_case_id) is None:
            raise UseCaseNotFound(use_case_id)

    def in_app(self) -> list[dict]:
        """Use cases made or assigned in the app, with their settings."""
        specs = self._specs()
        return [
            {"name": r["use_case_id"], "label": r.get("label"), **self._settings_of(r)}
            for r in self._query(self._queries().linked_use_cases())
            if r.get("managed") and r["use_case_id"] not in specs
        ]

    def use_case_row(self, use_case_id: str) -> dict | None:
        """Settings of a use case kept in the table; None for one of config/evals (its spec holds them)."""
        return None if use_case_id in self._specs() else self._settings_of(self._row(use_case_id) or {})

    @staticmethod
    def _settings_of(row: dict) -> dict:
        load = lambda column, empty: json.loads(row[column]) if row.get(column) else empty
        return {
            "variables": load("variables", []),
            "output_fields": load("output_fields", []),
            "decision_field": load("gate_settings", {}).get("decision_field"),
            "field_meanings": load("gate_settings", {}).get("field_meanings") or {},
        }

    def experiment_id_of(self, use_case_id: str) -> str | None:
        row = None if use_case_id in self._specs() else self._row(use_case_id)
        return str(row["experiment_id"]) if row else self.spec_ids().get(use_case_id)

    @staticmethod
    def _setting_columns(settings: dict[str, Any]) -> dict[str, Any]:
        return {
            "variables": json.dumps(settings["variables"]),
            "output_fields": json.dumps(settings["output_fields"]),
            "gate_settings": json.dumps(
                {"decision_field": settings["decision_field"], "field_meanings": settings.get("field_meanings") or {}}
            ),
        }

    def set_settings(self, use_case_id: str, settings: dict[str, Any]) -> dict:
        if self._row(use_case_id) is None or use_case_id in self._specs():
            raise UseCaseNotFound(use_case_id)  # a spec's settings change in its file
        for sql in self._queries().update_use_case(
            use_case_id, {**self._setting_columns(settings), "updated_at": datetime.now(timezone.utc)}
        ):
            self._execute(sql)
        return self.use_case_row(use_case_id)

    def create(
        self, name: str, label: str, org_id: str, claim: Callable[[str], None], settings: dict[str, Any]
    ) -> UseCaseExperiment:
        """A new use case and its experiment. ``claim(use_case_id)`` gives it to the organization; it runs
        before the row is written. After a failure the same name can be used again."""
        experiment = f"{self._shared.rstrip('/')}-{name}"
        self._cached = None  # names are checked against the live list
        taken = {r["use_case_id"] for r in self._query(self._queries().use_case_ids())} | self._spec_use_cases()
        existing = next((e for e in self._experiments() if same_path(e.name) == same_path(experiment)), None)
        if name in taken or (existing is not None and existing.tags.get(CREATED_TAG) != name):
            raise UseCaseNameTaken(name)
        experiment_id = existing.experiment_id if existing else self._source.create(experiment, {CREATED_TAG: name})
        self._cached = None
        claim(name)
        return self._save(
            UseCaseExperiment(experiment_id, experiment, "external", use_case_id=name),
            label=label.strip() or None,
            managed=True,
            org_id=org_id,
            extra=self._setting_columns(settings),
        )

    # ----------------------------------------------------------------- changes
    def set_label(self, experiment_id: str, label: str | None) -> UseCaseExperiment:
        found = self._external(experiment_id)
        return self._save(found, label=(label or "").strip() or None)

    def assign(self, experiment_id: str, org_id: str, move: Callable[[str, str], None]) -> UseCaseExperiment:
        """Make the experiment a managed use case of ``org_id``. ``move(use_case_id, org_id)`` records
        the organization where access is enforced."""
        found = self._external(experiment_id)
        use_case_id = found.use_case_id or self._new_id(found)
        if found.managed and found.org_id != org_id:
            self._refuse_with_scorers(use_case_id)
        move(use_case_id, org_id)
        return self._save(replace(found, use_case_id=use_case_id), managed=True, org_id=org_id)

    def unassign(self, experiment_id: str, move: Callable[[str, str], None]) -> UseCaseExperiment:
        """Back to an unmanaged experiment (Platform Team, administrators only); the label stays."""
        found = self._external(experiment_id)
        if found.use_case_id is None:
            return found
        self._refuse_with_scorers(found.use_case_id)
        move(found.use_case_id, DEFAULT_ORG_ID)
        return self._save(found, managed=False, org_id=DEFAULT_ORG_ID)

    def _refuse_with_scorers(self, use_case_id: str) -> None:
        queries = self._queries()
        left_behind = (queries.scorers_of_use_case, queries.datasets_of_use_case, queries.prompts_of_use_case)
        if any(self._query(query(use_case_id)) for query in left_behind):
            raise UseCaseHasScorers(use_case_id)

    def _external(self, experiment_id: str) -> UseCaseExperiment:
        found = self.get(experiment_id)
        if not found.assignable:
            raise ExperimentNotAssignable(f"experiment {experiment_id} is a {found.kind} experiment")
        return found

    def _new_id(self, found: UseCaseExperiment) -> str:
        taken = {r["use_case_id"] for r in self._query(self._queries().use_case_ids())} | self._spec_use_cases()
        return slug_for(found.name, found.experiment_id, taken)

    def _save(self, found: UseCaseExperiment, extra: dict[str, Any] | None = None, **changes: Any) -> UseCaseExperiment:
        now = datetime.now(timezone.utc)
        if any(str(r["experiment_id"]) == found.experiment_id for r in self._query(self._queries().linked_use_cases())):
            for sql in self._queries().update_use_case(found.use_case_id, {**changes, "updated_at": now}):
                self._execute(sql)
            return replace(found, **changes)
        new = replace(found, use_case_id=found.use_case_id or self._new_id(found), **changes)
        self._execute(
            self._queries().insert_row(
                "use_case",
                {
                    "use_case_id": new.use_case_id,
                    "name": new.use_case_id,
                    "label": new.label,
                    "experiment_id": new.experiment_id,
                    "managed": new.managed,
                    "org_id": new.org_id,
                    "status": "active",
                    "created_at": now,
                    "updated_at": now,
                    **new_row(now, "active"),
                    **(extra or {}),
                },
            )
        )
        return new

    # ----------------------------------------------------------------- retire (ADR-037)
    def states(self) -> dict[str, dict]:
        """use case -> {status, retired_at, retired_by} for every use case with a row; others are active."""
        try:
            rows = self._query(self._queries().use_case_states())
        except Exception:  # schema behind 0021: nothing is retired yet
            return {}
        return {
            r["use_case_id"]: {
                "status": r.get("status") or "active",
                "retired_at": r.get("retired_at"),
                "retired_by": r.get("retired_by"),
            }
            for r in rows
        }

    def is_retired(self, use_case_id: str) -> bool:
        return (self.states().get(use_case_id) or {}).get("status") == "retired"

    def retire(self, use_case_id: str, actor: str | None) -> None:
        """Retire a use case in its main row: status retired, is_active FALSE, retired_at (SCD2, nothing deleted).
        A use case of config/evals gets its first row here, retired, so the retirement is recorded too."""
        now = datetime.now(timezone.utc)
        if use_case_id in self.states():
            for sql in self._queries().update_use_case(
                use_case_id, retire_values(actor, now), only_if="status <> 'retired'"
            ):
                self._execute(sql)
        else:
            self._execute(
                self._queries().insert_row(
                    "use_case",
                    {
                        "use_case_id": use_case_id,
                        "name": use_case_id,
                        "experiment_id": self.spec_ids().get(use_case_id),
                        "managed": False,
                        "org_id": DEFAULT_ORG_ID,
                        "created_at": now,
                        **retire_values(actor, now),
                        **{k: v for k, v in new_row(now, "retired").items() if k not in ("retired_at", "retired_by")},
                    },
                )
            )
        self.logger.info(
            "use_case_retired", extra={"use_case_id": use_case_id, "kpi_name": "use_cases_retired", "kpi_value": 1}
        )
