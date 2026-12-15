"""Use cases are MLflow experiments (ADR-030, US2; docs/spec-use-case-studio.md).

Three kinds of experiment:
  spec      a use case of config/evals, found by name (``tracking.use_case_experiment``); no table row
  system    the shared experiment and those MLflow makes for its own gateway: listed, never assigned
  external  made outside the platform. Belongs to AgenticPlatform until an administrator assigns it to
            an organization; from then on it is a managed use case of that organization

``use_case`` (revision 0012) holds what MLflow does not: label, organization, managed or not. Which
organization may see a use case is enforced from ``org_resource``, like prompts and datasets; the two are
written together, ``org_resource`` first, so a failure in between never widens access.
"""
from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Protocol

from ..access.model import DEFAULT_ORG_ID
from ..exceptions import LighthouseError

MAX_EXPERIMENTS = 5000           # read from MLflow at most; the page says when the list was cut


class ExperimentNotFound(LighthouseError):
    """No such experiment, or the person may not see it (the answer is the same)."""


class ExperimentNotAssignable(LighthouseError):
    """A system experiment, or the experiment of a use case from config/evals."""


@dataclass(frozen=True)
class Experiment:
    experiment_id: str
    name: str
    tags: dict[str, str]
    updated_ms: int | None = None


class ExperimentSource(Protocol):
    def list(self, limit: int) -> list[Experiment]:
        ...


class MlflowExperiments:
    """Active experiments of the tracking server, newest first."""

    def list(self, limit: int) -> list[Experiment]:
        import mlflow
        found = mlflow.search_experiments(max_results=limit, order_by=["last_update_time DESC"])
        return [Experiment(str(e.experiment_id), e.name, dict(e.tags or {}), e.last_update_time) for e in found]


@dataclass(frozen=True)
class UseCaseExperiment:
    experiment_id: str
    name: str                                # the experiment's name in MLflow
    kind: str                                # spec | system | external
    updated_ms: int | None = None
    use_case_id: str | None = None           # set once labelled or assigned (or the spec's name)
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


class UseCaseExperiments:
    def __init__(self, source: ExperimentSource, query: Callable[[str], list[dict]], execute: Callable[[str], Any],
                 queries: Callable[[], Any], shared: str, spec_experiments: Callable[[], dict[str, str]],
                 logger: logging.Logger, ttl: float = 30.0):
        self._source, self._query, self._execute = source, query, execute
        self._queries, self._shared, self._specs, self.logger = queries, shared, spec_experiments, logger
        self._ttl, self._cached = ttl, None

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
        specs = {experiment: use_case for use_case, experiment in self._specs().items() if experiment != self._shared}
        out = []
        for e in self._experiments():
            if e.name in specs:
                out.append(UseCaseExperiment(e.experiment_id, e.name, "spec", e.updated_ms, specs[e.name], managed=True))
            elif e.name == self._shared or e.tags.get("mlflow.experiment.isGateway") == "true":
                out.append(UseCaseExperiment(e.experiment_id, e.name, "system", e.updated_ms))
            else:
                row = rows.get(e.experiment_id) or {}
                out.append(UseCaseExperiment(
                    e.experiment_id, e.name, "external", e.updated_ms, row.get("use_case_id"), row.get("label"),
                    bool(row.get("managed")), (row.get("org_id") or DEFAULT_ORG_ID) if row.get("managed") else DEFAULT_ORG_ID))
        return out

    def managed(self) -> list[UseCaseExperiment]:
        """External experiments that are use cases of an organization."""
        return [e for e in self.all() if e.kind == "external" and e.managed]

    def spec_ids(self) -> dict[str, str]:
        """use case of config/evals -> experiment ID, where the experiment exists already."""
        by_name = {e.name: e.experiment_id for e in self._experiments()}
        return {use_case: by_name[name] for use_case, name in self._specs().items() if name in by_name}

    def get(self, experiment_id: str) -> UseCaseExperiment:
        found = next((e for e in self.all() if e.experiment_id == str(experiment_id)), None)
        if found is None:
            raise ExperimentNotFound(f"experiment {experiment_id}")
        return found

    # ----------------------------------------------------------------- changes
    def set_label(self, experiment_id: str, label: str | None) -> UseCaseExperiment:
        found = self._external(experiment_id)
        return self._save(found, label=(label or "").strip() or None)

    def assign(self, experiment_id: str, org_id: str, move: Callable[[str, str], None]) -> UseCaseExperiment:
        """Make the experiment a managed use case of ``org_id``. ``move(use_case_id, org_id)`` records
        the organization where access is enforced."""
        found = self._external(experiment_id)
        use_case_id = found.use_case_id or self._new_id(found)
        move(use_case_id, org_id)
        return self._save(replace(found, use_case_id=use_case_id), managed=True, org_id=org_id)

    def unassign(self, experiment_id: str, move: Callable[[str, str], None]) -> UseCaseExperiment:
        """Back to an unmanaged experiment (AgenticPlatform, administrators only); the label stays."""
        found = self._external(experiment_id)
        if found.use_case_id is None:
            return found
        move(found.use_case_id, DEFAULT_ORG_ID)
        return self._save(found, managed=False, org_id=DEFAULT_ORG_ID)

    def _external(self, experiment_id: str) -> UseCaseExperiment:
        found = self.get(experiment_id)
        if not found.assignable:
            raise ExperimentNotAssignable(f"experiment {experiment_id} is a {found.kind} experiment")
        return found

    def _new_id(self, found: UseCaseExperiment) -> str:
        taken = {r["use_case_id"] for r in self._query(self._queries().use_case_ids())} | set(self._specs())
        return slug_for(found.name, found.experiment_id, taken)

    def _save(self, found: UseCaseExperiment, **changes: Any) -> UseCaseExperiment:
        now = datetime.now(timezone.utc)
        if any(str(r["experiment_id"]) == found.experiment_id for r in self._query(self._queries().linked_use_cases())):
            self._execute(self._queries().update_use_case(found.use_case_id, {**changes, "updated_at": now}))
            return replace(found, **changes)
        new = replace(found, use_case_id=found.use_case_id or self._new_id(found), **changes)
        self._execute(self._queries().insert_row("use_case", {
            "use_case_id": new.use_case_id, "name": new.use_case_id, "label": new.label, "experiment_id": new.experiment_id,
            "managed": new.managed, "org_id": new.org_id, "status": "active", "created_at": now, "updated_at": now}))
        return new
