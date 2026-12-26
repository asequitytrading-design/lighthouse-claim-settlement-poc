"""Seed pack: carry one environment's demo state into a new environment (ADR-024, roadmap R10).

``lighthouse platform seed export`` reads a working environment (prompts with every version, review
tags and aliases; evaluation datasets with their version history; evaluation runs and case results;
release decisions; app settings) into a directory of JSON files that ships inside the build.
``lighthouse platform seed import`` writes it into a freshly set-up environment, so the app shows the
same prompts, datasets, evaluations and decisions right after the platform setup.

Portability and hygiene:
- Names are stored with placeholders (``@@CATALOG@@.@@PREFIX@@lighthouse``, ``@@APP@@``) and
  resolved to the target's catalog, prefix and app on import.
- People are never carried: e-mail addresses become ``@@SOURCE_USER@@`` and are imported as
  ``lighthouse-seed``; workspace hosts and IDs are removed. Export fails if anything personal or
  workspace-specific is left (``leaks``).
- MLflow runs are re-created in the target experiment (params, metrics, tags) and every reference to
  a source run ID is rewritten to the new ID; traces stay in the source workspace.
- Import is idempotent: existing prompts, datasets, runs and rows (by primary key) are kept.
- Usage history (model calls, gateway usage, vector queries) belongs to the source environment's
  dashboard and is imported only with ``include_usage``.

All data in a pack is synthetic (the POC never holds real claims data).
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Iterable, Protocol

from ..exceptions import ConfigurationError
from ..prompt_index.changes import changing, changing_experiment
from .dialect import DatabricksDialect, SqlDialect
from .naming import PlatformNames

SEED_FORMAT = 1
SEED_USER = "lighthouse-seed"
CATALOG, PREFIX, APP, USER, EXPERIMENT = "@@CATALOG@@", "@@PREFIX@@", "@@APP@@", "@@SOURCE_USER@@", "@@EXPERIMENT@@"
SCHEMA_SUFFIXES = ("lighthouse", "ai_marketplace", "ai_observability", "ai_knowledge", "ai_claims")
SOURCE_RUN_TAG = "lighthouse_seed_source_run"
# Fields that name a person (reviewers type a plain name, not an e-mail). The repository keeps them;
# the client hand-over zip replaces them with the seed user (scripts/build_handover.py, without_people).
PERSON_FIELDS = frozenset(
    {
        "reviewer",
        "updated_by",
        "changed_by",
        "recorded_by",
        "requester",
        "owner",
        "table_owner",
        "created_by",
        "published_by",
        "decided_by",
        "user",
        # who retired an agent, prompt or use case and who saved a model: e-mails (ADR-037, ADR-041)
        "retired_by",
        "edited_by",
        "lighthouse_approval_reviewer",
        "lighthouse_approval_published_by",
        "lighthouse_approval_decided_by",
        "mlflow.user",
        # who registered a prompt version (shown as "Registered by" / "Created by", ADR-034)
        "lighthouse_registered_by",
        # access control (0010): an IdP issuer can carry the tenant ID; owners are people
        "issuer",
        "owner_principal_id",
        "author_principal_id",
        "reviewer_principal_id",
        "started_by",
    }
)
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_HOST = re.compile(r"https?://[A-Za-z0-9.-]*(?:databricks|azuredatabricks|gcp\.databricks)\.(?:com|net)[^\s\"']*")
_RUN_ID = re.compile(r"^[0-9a-f]{32}$")


@dataclass(frozen=True)
class SeedTable:
    name: str
    keys: tuple[str, ...]
    skip: tuple[str, ...] = ()  # generated columns: never inserted
    local_when: str | None = None  # rows with a value here belong to this workspace only: never exported


# Seed tables that live with the people when ``access.store`` is ``ops`` (PF8, ADR-047): organizations and their group
# mappings. ``org_resource`` stays in the platform store with the prompts and datasets it names.
ACCESS_SEED_TABLES = frozenset({"organization", "idp_group_mapping"})


@dataclass(frozen=True)
class TableHome:
    """Where the ``ACCESS_SEED_TABLES`` are read and written when the access store is not the platform store."""

    query: Callable[[str], list[dict]]
    execute: Callable[[str], Any]
    schema: str
    dialect: SqlDialect

    def table(self, name: str) -> str:
        return f"{self.schema}.{name}"


def access_home(profile: Any, logger: logging.Logger) -> "TableHome | None":
    """None while the access tables are in the platform store; else the operational store's schema (PF8)."""
    if profile.access.store != "ops":
        return None
    from .dialect import PostgresDialect
    from .access_sql import ops_access_sql, ops_store_for_access

    query, execute = ops_access_sql(profile, logger)
    return TableHome(query, execute, ops_store_for_access(profile).schema, PostgresDialect())


CORE_TABLES = (
    SeedTable("use_case", ("use_case_id",), local_when="experiment_id"),  # linked experiments stay here (0012)
    SeedTable("app_config", ("app_name", "config_key")),
    SeedTable("release_decision", ("decision_id",)),
    SeedTable("eval_run", ("run_id",)),
    SeedTable("eval_case_result", ("run_id", "case_id", "criterion")),
    SeedTable("eval_dataset_change", ("change_id",)),
    SeedTable("eval_dataset_snapshot", ("dataset_name", "dataset_version", "record_key")),
    SeedTable("agent", ("agent_id",)),  # Agent Registry (0009, ADR-026)
    SeedTable("agent_version", ("agent_id", "version")),
    SeedTable("agent_tool", ("agent_id", "version", "tool_name")),
    SeedTable("prompt_release", ("agent_id", "prompt_name", "slot", "valid_from")),  # 0020 (ADR-038), SCD2
    # Access control (0010, ADR-028): organizations and their group mappings and resources. People
    # (principal, principal_identity, role_binding), sessions and the audit are never seeded: demo
    # personas come from the dev login and the local Keycloak realm.
    SeedTable("organization", ("org_id",)),
    SeedTable("idp_group_mapping", ("mapping_id",)),
    SeedTable("org_resource", ("resource_type", "resource_name")),
    # Not seeded: model_notice (0038, MM1) records what a provider announced about the client's own models, entered by
    # a person; a demo pack must not pretend a provider announced anything.
)
# Tables with an org_id column (0010): rows from a pack exported before it belong to Platform Team.
ORG_SCOPED = frozenset(
    {
        "use_case",
        "release_decision",
        "eval_run",
        "eval_dataset_change",
        "agent",
        "agent_version",
        "model_invocation",
        "gateway_usage",
    }
)
# Main tables that keep SCD2 history (revision 0019, ADR-037): a pack carries every version of their rows
SCD2_TABLES = frozenset({"agent", "org_resource"})
USAGE_TABLES = (
    SeedTable("model_invocation", ("event_id",), ("event_date",)),
    SeedTable("vector_query", ("event_id",), ("event_date",)),
    SeedTable("gateway_usage", ("gateway_request_id",), ("event_date",)),
)


# ---------------------------------------------------------------- placeholders and hygiene
class Placeholders:
    """Environment-specific names <-> placeholders, applied to every string in a pack."""

    def __init__(self, catalog: str, prefix: str, app_name: str | None = None):
        self.catalog, self.prefix, self.app_name = catalog, prefix or "", app_name

    def tokenize(self, text: str) -> str:
        for suffix in SCHEMA_SUFFIXES:
            text = text.replace(f"{self.catalog}.{self.prefix}{suffix}", f"{CATALOG}.{PREFIX}{suffix}")
            if self.prefix:
                text = text.replace(f"{self.prefix}{suffix}", f"{PREFIX}{suffix}")
        if self.app_name:
            text = text.replace(self.app_name, APP)
        if self.prefix:  # e.g. a Genie space title "... (dev_x_)"
            text = text.replace(self.prefix, PREFIX)
        text = _HOST.sub("", text)
        return _EMAIL.sub(USER, text)

    def resolve(self, text: str) -> str:
        return (
            text.replace(CATALOG, self.catalog)
            .replace(PREFIX, self.prefix)
            .replace(APP, self.app_name or APP)
            .replace(USER, SEED_USER)
        )


def leaks(text: str, source_prefix: str = "", extra: Iterable[str] = ()) -> list[str]:
    """Personal or workspace-specific values left in exported text (must be empty to ship)."""
    found = [f"e-mail {m}" for m in sorted(set(_EMAIL.findall(text)))]
    found += [f"workspace URL {m[:40]}" for m in sorted(set(_HOST.findall(text)))]
    if source_prefix and source_prefix in text:
        found.append(f"source prefix {source_prefix!r}")
    found += [f"workspace value {v!r}" for v in extra if v and v in text]
    return found


def walk(value: Any, fn: Callable[[str], str]) -> Any:
    """Apply ``fn`` to every string (keys included) of a JSON-like value."""
    if isinstance(value, str):
        return fn(value)
    if isinstance(value, dict):
        return {walk(k, fn): walk(v, fn) for k, v in value.items()}
    if isinstance(value, list):
        return [walk(v, fn) for v in value]
    return value


def without_people(value: Any) -> Any:
    """Every value of a PERSON_FIELDS key (at any depth) becomes the seed user placeholder."""
    if isinstance(value, dict):
        return {
            k: (USER if k in PERSON_FIELDS and v not in (None, "") else without_people(v)) for k, v in value.items()
        }
    if isinstance(value, list):
        return [without_people(v) for v in value]
    return value


def encode(value: Any) -> Any:
    """SQL row values -> JSON (timestamps and dates keep their type)."""
    if isinstance(value, datetime):
        return {"$ts": value.isoformat()}
    if isinstance(value, date):
        return {"$date": value.isoformat()}
    if isinstance(value, Decimal):
        return float(value)
    return value


def decode(value: Any) -> Any:
    if isinstance(value, dict) and "$ts" in value:
        return datetime.fromisoformat(value["$ts"])
    if isinstance(value, dict) and "$date" in value:
        return date.fromisoformat(value["$date"])
    return value


# ---------------------------------------------------------------- the pack on disk
@dataclass
class SeedPack:
    prompts: list[dict] = field(default_factory=list)  # {name, versions: [...], aliases: {alias: version}}
    datasets: list[dict] = field(default_factory=list)  # {name, use_case, records: [...]}
    runs: list[dict] = field(
        default_factory=list
    )  # {run_id, run_name, status, params, metrics, tags, start_ms, end_ms}
    tables: dict[str, list[dict]] = field(default_factory=dict)
    manifest: dict = field(default_factory=dict)

    def write(self, directory: Path) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "tables").mkdir(exist_ok=True)
        for old in (directory / "tables").glob("*.jsonl"):
            old.unlink()
        dump = lambda value: json.dumps(value, indent=1, sort_keys=True, ensure_ascii=False) + "\n"
        (directory / "manifest.json").write_text(dump(self.manifest))
        (directory / "prompts.json").write_text(dump(self.prompts))
        (directory / "datasets.json").write_text(dump(self.datasets))
        (directory / "runs.json").write_text(dump(self.runs))
        for table, rows in sorted(self.tables.items()):
            (directory / "tables" / f"{table}.jsonl").write_text(
                "".join(json.dumps(r, sort_keys=True, ensure_ascii=False) + "\n" for r in rows)
            )

    @classmethod
    def read(cls, directory: Path) -> "SeedPack":
        if not (directory / "manifest.json").exists():
            raise ConfigurationError(
                f"{directory} is not a seed pack (manifest.json missing); create one with "
                "`lighthouse platform seed export`"
            )
        manifest = json.loads((directory / "manifest.json").read_text())
        if manifest.get("format") != SEED_FORMAT:
            raise ConfigurationError(
                f"Seed pack format {manifest.get('format')} is not supported (expected {SEED_FORMAT})"
            )
        load = lambda name: json.loads((directory / name).read_text()) if (directory / name).exists() else []
        tables = {
            p.stem: [json.loads(line) for line in p.read_text().splitlines() if line.strip()]
            for p in sorted((directory / "tables").glob("*.jsonl"))
        }
        return cls(load("prompts.json"), load("datasets.json"), load("runs.json"), tables, manifest)

    def text(self) -> str:
        return json.dumps([self.prompts, self.datasets, self.runs, self.tables, self.manifest], default=str)


# ---------------------------------------------------------------- MLflow port (injectable)
class MlflowPort(Protocol):
    def prompt_names(self, catalog: str, schema: str) -> list[str]: ...
    def prompt_versions(self, name: str) -> list[dict]: ...
    def register_prompt(self, name: str, version: dict) -> str: ...
    def set_alias(self, name: str, alias: str, version: str) -> None: ...
    def delete_prompt_version(self, name: str, version: str) -> None: ...
    def get_run(self, run_id: str) -> dict | None: ...
    def find_imported_run(self, experiment_id: str, source_run_id: str) -> str | None: ...
    def create_run(self, experiment_id: str, run: dict) -> str: ...
    def dataset_records(self, name: str) -> list[dict] | None: ...
    def create_dataset(self, name: str, experiment_id: str, records: list[dict]) -> None: ...
    def experiment_id(self, name: str) -> str: ...


class MlflowWorkspace:
    """The real MlflowPort (MLflow 3 client; Unity Catalog prompts and evaluation datasets)."""

    def __init__(self, logger: logging.Logger):
        import mlflow

        self.mlflow, self.client, self.logger = mlflow, mlflow.MlflowClient(), logger

    def prompt_names(self, catalog: str, schema: str) -> list[str]:
        names, token = [], None
        while True:
            page = self.client.search_prompts(
                filter_string=f"catalog = '{catalog}' AND schema = '{schema}'", page_token=token
            )
            names += [p.name for p in page]
            token = getattr(page, "token", None)
            if not token:
                return sorted(set(names))

    def prompt_versions(self, name: str) -> list[dict]:
        from ..prompt_registry import MLflowPromptRegistry

        out = []
        for v in sorted(MLflowPromptRegistry(self.logger).versions(name), key=lambda v: int(v.version)):
            out.append(
                {
                    "version": str(v.version),
                    "template": v.template,
                    "commit_message": getattr(v, "commit_message", None),
                    "tags": {
                        k: val for k, val in (getattr(v, "tags", None) or {}).items() if not k.startswith("mlflow.")
                    },
                    "aliases": sorted(getattr(v, "aliases", None) or []),
                    "model_config": _jsonable(getattr(v, "model_config", None)),
                    "response_format": _jsonable(getattr(v, "response_format", None)),
                }
            )
        # Unity Catalog leaves aliases out of version listings: ask for the ones this platform uses
        wanted = {"champion", "candidate"} | {v["tags"].get("lighthouse_approval_alias") for v in out} - {None, ""}
        for alias in sorted(wanted):
            try:
                target = str(self.client.get_prompt_version_by_alias(name, alias).version)
            except Exception:
                continue
            for v in out:
                if v["version"] == target and alias not in v["aliases"]:
                    v["aliases"] = sorted([*v["aliases"], alias])
        return out

    def register_prompt(self, name: str, version: dict) -> str:
        kwargs = {
            "name": name,
            "template": version["template"],
            "commit_message": version.get("commit_message"),
            "tags": version.get("tags") or {},
        }
        if version.get("model_config"):
            kwargs["model_config"] = version["model_config"]
        if version.get("response_format"):
            kwargs["response_format"] = version["response_format"]
        with changing(name):
            return str(self.mlflow.genai.register_prompt(**kwargs).version)

    def set_alias(self, name: str, alias: str, version: str) -> None:
        with changing(name):
            self.mlflow.genai.set_prompt_alias(name=name, alias=alias, version=int(version))

    def delete_prompt_version(self, name: str, version: str) -> None:
        with changing(name):
            self.client.delete_prompt_version(name, str(version))

    def get_run(self, run_id: str) -> dict | None:
        try:
            run = self.client.get_run(run_id)
        except Exception:
            return None
        return {
            "run_id": run_id,
            "run_name": run.info.run_name,
            "status": run.info.status,
            "params": dict(run.data.params),
            "metrics": dict(run.data.metrics),
            "tags": {
                k: v
                for k, v in run.data.tags.items()
                if not k.startswith("mlflow.") or k in ("mlflow.runName", "mlflow.note.content")
            },
            "start_ms": run.info.start_time,
            "end_ms": run.info.end_time,
        }

    def find_imported_run(self, experiment_id: str, source_run_id: str) -> str | None:
        found = self.client.search_runs([experiment_id], f"tags.{SOURCE_RUN_TAG} = '{source_run_id}'", max_results=1)
        return found[0].info.run_id if found else None

    def create_run(self, experiment_id: str, run: dict) -> str:
        from mlflow.entities import Metric, Param, RunTag

        tags = {**run.get("tags", {}), SOURCE_RUN_TAG: run["run_id"]}
        created = self.client.create_run(
            experiment_id, start_time=run.get("start_ms"), tags=tags, run_name=run.get("run_name")
        )
        new_id = created.info.run_id
        stamp = run.get("end_ms") or run.get("start_ms") or 0
        self.client.log_batch(
            new_id,
            metrics=[Metric(k, float(v), stamp, 0) for k, v in run.get("metrics", {}).items()],
            params=[Param(k, str(v)[:6000]) for k, v in run.get("params", {}).items()],
            tags=[RunTag(k, str(v)) for k, v in tags.items()],
        )
        self.client.set_terminated(new_id, status=run.get("status") or "FINISHED", end_time=run.get("end_ms"))
        return new_id

    def dataset_records(self, name: str) -> list[dict] | None:
        from ..dataset_records import dataset_record as _record
        from mlflow.genai import datasets

        try:
            frame = datasets.get_dataset(name=name).to_df()
        except Exception:
            return None
        return [_record(row) for row in frame.to_dict("records")]

    def create_dataset(self, name: str, experiment_id: str, records: list[dict]) -> None:
        from ..dataset_records import record_payload as _payload
        from mlflow.genai import datasets

        datasets.create_dataset(name=name, experiment_id=experiment_id).merge_records([_payload(r) for r in records])

    def experiment_id(self, name: str) -> str:
        found = self.mlflow.get_experiment_by_name(name)
        if found:
            return found.experiment_id
        with changing_experiment():
            return self.mlflow.create_experiment(name)


def _jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool, list, dict)):
        return value
    schema = getattr(value, "model_json_schema", None)
    if callable(schema):
        return schema()
    to_dict = getattr(value, "to_dict", None) or getattr(value, "model_dump", None)
    return to_dict() if callable(to_dict) else None


# ---------------------------------------------------------------- export
@dataclass
class StepReport:
    rows: list[tuple[str, str, str]] = field(default_factory=list)

    def add(self, step: str, status: str, detail: str) -> None:
        self.rows.append((step, status, detail))

    @property
    def passed(self) -> bool:
        return all(status != "FAIL" for _, status, _ in self.rows)


class SeedExporter:
    """Reads one environment into a SeedPack (prompts, datasets, runs, platform rows)."""

    def __init__(
        self,
        names: PlatformNames,
        prompt_schema: str,
        query: Callable[[str], list[dict]],
        mlflow_port: MlflowPort,
        logger: logging.Logger,
        app_name: str | None = None,
        dialect: SqlDialect | None = None,
        use_cases: Iterable[str] = (),
        workspace_values: Iterable[str] = (),
        clock: Callable[[], datetime] | None = None,
        access_home: TableHome | None = None,
    ):
        self.access_home = access_home
        self.names, self.prompt_schema, self._query, self.mlflow = names, prompt_schema, query, mlflow_port
        self.logger, self.app_name, self.dialect = logger, app_name, dialect or DatabricksDialect()
        self.use_cases, self.workspace_values = list(use_cases), [str(v) for v in workspace_values if v]
        self.placeholders = Placeholders(names.catalog, names.prefix, app_name)
        from datetime import timezone

        self._clock = clock or (lambda: datetime.now(timezone.utc))

    def export(self, include_usage: bool = True) -> tuple[SeedPack, StepReport]:
        report, pack = StepReport(), SeedPack()
        tables = CORE_TABLES + (USAGE_TABLES if include_usage else ())
        for table in tables:
            home = self.access_home if table.name in ACCESS_SEED_TABLES else None
            try:
                rows = (
                    home.query(f"SELECT * FROM {home.table(table.name)}")
                    if home
                    else self._query(f"SELECT * FROM {self.names.table(table.name)}")
                )
            except Exception as exc:
                report.add(f"table {table.name}", "SKIP", f"not readable ({type(exc).__name__})")
                continue
            if table.local_when:
                rows = [r for r in rows if r.get(table.local_when) is None]
            pack.tables[table.name] = [{k: encode(v) for k, v in r.items() if k not in table.skip} for r in rows]
            report.add(f"table {table.name}", "OK", f"{len(rows)} rows")
        self._add_missing_snapshots(pack, report)
        catalog, schema = self.names.catalog, self.prompt_schema
        for name in self.mlflow.prompt_names(catalog, schema):
            versions = self.mlflow.prompt_versions(name)
            aliases = {a: v["version"] for v in versions for a in v.get("aliases", [])}
            pack.prompts.append(
                {
                    "name": name.rsplit(".", 1)[-1],
                    "versions": [{k: v for k, v in ver.items() if k != "aliases"} for ver in versions],
                    "aliases": aliases,
                }
            )
            report.add(
                f"prompt {name.rsplit('.', 1)[-1]}",
                "OK",
                f"{len(versions)} versions; aliases {', '.join(f'@{a}->v{v}' for a, v in sorted(aliases.items())) or 'none'}",
            )
        for dataset in self._dataset_names(pack):
            records = self.mlflow.dataset_records(dataset)
            if records is None:
                report.add(f"dataset {dataset.rsplit('.', 1)[-1]}", "SKIP", "not readable")
                continue
            short = dataset.rsplit(".", 1)[-1]
            use_case = max((u for u in self.use_cases if short.startswith(f"{u}_")), key=len, default=None)
            pack.datasets.append(
                {
                    "name": short,
                    "use_case": use_case,
                    "records": [{k: r.get(k) for k in ("inputs", "expectations", "tags")} for r in records],
                }
            )
            report.add(f"dataset {short}", "OK", f"{len(records)} records")
        for run_id in sorted({str(r["run_id"]) for r in pack.tables.get("eval_run", [])}):
            run = self.mlflow.get_run(run_id)
            if run is None:
                report.add(f"run {run_id[:8]}", "SKIP", "MLflow run not readable; table rows kept")
                continue
            pack.runs.append(run)
        report.add("mlflow runs", "OK", f"{len(pack.runs)} evaluation runs")
        for row in pack.tables.get("eval_run", []):
            row["experiment_id"] = EXPERIMENT
        tokenized = SeedPack(
            *(walk(part, self.placeholders.tokenize) for part in (pack.prompts, pack.datasets, pack.runs, pack.tables))
        )
        tokenized.manifest = {
            "format": SEED_FORMAT,
            "exported_at": self._clock().isoformat(timespec="seconds"),
            "usage_included": include_usage,
            "data": "synthetic only",
            "counts": {
                "prompts": len(pack.prompts),
                "datasets": len(pack.datasets),
                "runs": len(pack.runs),
                **{t: len(rows) for t, rows in sorted(pack.tables.items())},
            },
        }
        found = leaks(tokenized.text(), self.names.prefix, self.workspace_values)
        if found:
            raise ConfigurationError(
                "Seed pack would contain personal or workspace-specific values: " + "; ".join(found[:10])
            )
        return tokenized, report

    def _dataset_names(self, pack: SeedPack) -> list[str]:
        """Datasets with a change log or an evaluation run, plus every use case's UC datasets."""
        names = {str(r["dataset_name"]) for r in pack.tables.get("eval_dataset_change", [])}
        names |= {
            str(r["dataset_name"])
            for r in pack.tables.get("eval_run", [])
            if str(r.get("dataset_name") or "").count(".") == 2
        }
        if self.use_cases:
            likes = " OR ".join(f"table_name LIKE {self.dialect.like_escape(u)}" for u in self.use_cases)
            try:
                rows = self._query(
                    f"SELECT table_name FROM {self.dialect.tables_relation(self.names.catalog)} "
                    f"WHERE table_schema = {self.dialect.string(self.prompt_schema)} AND ({likes})"
                )
                names |= {f"{self.names.catalog}.{self.prompt_schema}.{r['table_name']}" for r in rows}
            except Exception as exc:
                self.logger.warning("seed_dataset_listing_failed", extra={"error_type": type(exc).__name__})
        prefix = f"{self.names.catalog}.{self.prompt_schema}."
        return sorted(n for n in names if n.startswith(prefix))

    def _add_missing_snapshots(self, pack: SeedPack, report: StepReport) -> None:
        """Versions saved before snapshots existed (migration 0008) are read once through Delta time
        travel here, so the target can compare every version without the source's table history."""
        if not self.dialect.supports_time_travel:
            return
        from ..dataset_records import dataset_record as _record
        from .dataset_versions import DeltaTimeTravel, record_key

        snapshots = pack.tables.setdefault("eval_dataset_snapshot", [])
        have = {(r["dataset_name"], int(r["dataset_version"])) for r in snapshots}
        added = 0
        for change in pack.tables.get("eval_dataset_change", []):
            key = (change["dataset_name"], int(change["dataset_version"]))
            if key in have or change.get("delta_version") is None:
                continue
            try:
                rows = DeltaTimeTravel(self._query).rows_at(change["dataset_name"], int(change["delta_version"]))
            except Exception as exc:
                report.add(
                    f"snapshot {key[0].rsplit('.', 1)[-1]} v{key[1]}",
                    "SKIP",
                    f"Delta version not readable ({type(exc).__name__})",
                )
                continue
            captured = encode(self._clock())
            for record in (_record(r) for r in rows):
                snapshots.append(
                    {
                        "dataset_name": key[0],
                        "dataset_version": key[1],
                        "record_key": record_key(record),
                        "dataset_record_id": record.get("dataset_record_id"),
                        "inputs_json": json.dumps(record["inputs"], sort_keys=True),
                        "expectations_json": json.dumps(record.get("expectations") or {}, sort_keys=True),
                        "tags_json": json.dumps(record.get("tags") or {}, sort_keys=True),
                        "captured_at": captured,
                    }
                )
            have.add(key)
            added += 1
        if added:
            report.add("dataset snapshots", "OK", f"{added} older versions captured from Delta history")


# ---------------------------------------------------------------- import
class SeedImporter:
    """Writes a SeedPack into a set-up environment (schemas at head). Idempotent."""

    def __init__(
        self,
        names: PlatformNames,
        prompt_schema: str,
        query: Callable[[str], list[dict]],
        execute: Callable[[str], None],
        mlflow_port: MlflowPort,
        logger: logging.Logger,
        experiment: str,
        app_name: str | None = None,
        dialect: SqlDialect | None = None,
        batch_size: int = 200,
        access_home: TableHome | None = None,
    ):
        self.access_home = access_home
        self.names, self.prompt_schema, self._query, self._execute = names, prompt_schema, query, execute
        self.mlflow, self.logger, self.experiment = mlflow_port, logger, experiment
        self.dialect, self.batch_size = dialect or DatabricksDialect(), batch_size
        self.placeholders = Placeholders(names.catalog, names.prefix, app_name)

    def run(self, pack: SeedPack, include_usage: bool = False) -> StepReport:
        report = StepReport()
        resolved = SeedPack(
            *(walk(part, self.placeholders.resolve) for part in (pack.prompts, pack.datasets, pack.runs, pack.tables))
        )
        experiment_id = self.mlflow.experiment_id(self.experiment)
        run_map = self._runs(resolved.runs, experiment_id, report)  # first: prompt tags name runs
        version_map = self._prompts(resolved.prompts, run_map, report)
        self._datasets(resolved.datasets, experiment_id, report)
        tables = CORE_TABLES + (USAGE_TABLES if include_usage else ())
        for table in tables:
            rows = resolved.tables.get(table.name)
            if rows is None:
                continue
            rows = [self._rewrite(table.name, r, run_map, version_map, experiment_id) for r in rows]
            try:
                written = self._insert(table, rows)
            except Exception as exc:
                self.logger.exception("seed_table_failed", extra={"table": table.name})
                report.add(f"table {table.name}", "FAIL", f"{type(exc).__name__}: {str(exc)[:160]}")
                continue
            report.add(f"table {table.name}", "OK", f"{written} new of {len(rows)} rows")
        skipped = [t.name for t in USAGE_TABLES if t.name in resolved.tables and not include_usage]
        if skipped:
            report.add("usage history", "SKIP", "source environment's usage not imported (use --include-usage)")
        self._place_dataset_versions(resolved.datasets, report)
        self.logger.info(
            "seed_imported",
            extra={"kpi_name": "seed_import_steps_ok", "kpi_value": sum(1 for r in report.rows if r[1] == "OK")},
        )
        return report

    # -------------------------------------------------------- prompts
    def _prompts(self, prompts: list[dict], run_map: dict[str, str], report: StepReport) -> dict[tuple[str, str], str]:
        version_map: dict[tuple[str, str], str] = {}
        for prompt in prompts:
            name = f"{self.names.catalog}.{self.prompt_schema}.{prompt['name']}"
            source = sorted(prompt["versions"], key=lambda v: int(v["version"]))
            existing = sorted(self.mlflow.prompt_versions(name), key=lambda v: int(v["version"]))
            if existing:
                if len(existing) >= len(source):
                    version_map.update({(name, s["version"]): e["version"] for s, e in zip(source, existing)})
                report.add(f"prompt {prompt['name']}", "OK", f"exists ({len(existing)} versions); kept")
                continue
            fillers = 0
            for version in source:
                tags = {
                    k: run_map.get(v, v) if isinstance(v, str) else v for k, v in (version.get("tags") or {}).items()
                }
                number = self._register_at(name, int(version["version"]), {**version, "tags": tags})
                fillers += number[1]
                version_map[(name, version["version"])] = number[0]
            for alias, version in sorted(prompt.get("aliases", {}).items()):
                if (name, str(version)) in version_map:
                    self.mlflow.set_alias(name, alias, version_map[(name, str(version))])
            kept = all(version_map[(name, v["version"])] == v["version"] for v in source)
            report.add(
                f"prompt {prompt['name']}",
                "OK",
                f"{len(source)} versions registered ({'same numbers' if kept else 'renumbered'}"
                f"{f', {fillers} gaps kept' if fillers else ''}); aliases "
                f"{', '.join(f'@{a}' for a in sorted(prompt.get('aliases', {}))) or 'none'}",
            )
        return version_map

    def _register_at(self, name: str, number: int, version: dict) -> tuple[str, int]:
        """Register ``version`` as version ``number`` where possible: versions deleted in the source
        (gaps) are reproduced by registering and deleting a placeholder, so runs, decisions and tags
        that name a version number stay right. Returns (registered version, placeholders used)."""
        fillers, previous = 0, 0
        while True:
            registered = self.mlflow.register_prompt(name, version)
            if int(registered) >= number or int(registered) <= previous or fillers >= 50:
                return registered, fillers  # reached, or the registry reuses numbers
            previous = int(registered)
            try:  # a gap: this number was deleted in the source too
                self.mlflow.delete_prompt_version(name, registered)
            except Exception as exc:
                self.logger.warning(
                    "seed_prompt_gap_kept",
                    extra={"prompt_name": name, "prompt_version": registered, "error_type": type(exc).__name__},
                )
                return registered, fillers
            fillers += 1

    # -------------------------------------------------------- datasets
    def _datasets(self, datasets: list[dict], experiment_id: str, report: StepReport) -> None:
        for dataset in datasets:
            name = f"{self.names.catalog}.{self.prompt_schema}.{dataset['name']}"
            if self.mlflow.dataset_records(name) is not None:
                report.add(f"dataset {dataset['name']}", "OK", "exists; kept")
                continue
            self.mlflow.create_dataset(name, experiment_id, dataset["records"])
            report.add(f"dataset {dataset['name']}", "OK", f"created with {len(dataset['records'])} records")

    def _place_dataset_versions(self, datasets: list[dict], report: StepReport) -> None:
        """The latest logged version of each imported dataset points at the target table's current Delta
        version, so the app does not list the import's own commits as changes made outside the app."""
        if not self.dialect.supports_time_travel or not datasets:
            return
        from .dataset_versions import DeltaTimeTravel

        table = self.names.table("eval_dataset_change")
        for dataset in datasets:
            name = f"{self.names.catalog}.{self.prompt_schema}.{dataset['name']}"
            lit = self.dialect.literal
            try:
                delta = max((h["delta_version"] for h in DeltaTimeTravel(self._query).history(name)), default=None)
                if delta is None:
                    continue
                self._execute(f"UPDATE {table} SET delta_version = NULL WHERE dataset_name = {lit(name)}")
                self._execute(
                    f"UPDATE {table} SET delta_version = {lit(int(delta))} WHERE dataset_name = {lit(name)} "
                    f"AND dataset_version = (SELECT max(dataset_version) FROM {table} "
                    f"WHERE dataset_name = {lit(name)})"
                )
            except Exception as exc:
                report.add(
                    f"dataset {dataset['name']} versions", "SKIP", f"Delta history unavailable ({type(exc).__name__})"
                )

    # -------------------------------------------------------- runs and rows
    def _runs(self, runs: list[dict], experiment_id: str, report: StepReport) -> dict[str, str]:
        run_map: dict[str, str] = {}
        created = 0
        for run in runs:
            found = self.mlflow.find_imported_run(experiment_id, run["run_id"])
            if found is None:
                found = self.mlflow.create_run(experiment_id, run)
                created += 1
            run_map[run["run_id"]] = found
        report.add(
            "mlflow runs",
            "OK",
            f"{created} created, {len(runs) - created} existing (traces stay in the source workspace)",
        )
        return run_map

    @staticmethod
    def _rewrite(
        table: str, row: dict, run_map: dict[str, str], version_map: dict[tuple[str, str], str], experiment_id: str
    ) -> dict:
        out = {}
        for key, value in row.items():
            value = decode(value)
            if isinstance(value, str):
                if _RUN_ID.match(value) and value in run_map:
                    value = run_map[value]
                elif value == EXPERIMENT:
                    value = experiment_id
            out[key] = value
        if out.get("prompt_name") and out.get("prompt_version") is not None:
            out["prompt_version"] = version_map.get(
                (out["prompt_name"], str(out["prompt_version"])), out["prompt_version"]
            )
        if table == "eval_dataset_change":
            out["delta_version"] = None  # source table history does not exist here
        if table in ORG_SCOPED and out.get("org_id") is None:
            from ..access.model import DEFAULT_ORG_ID

            out["org_id"] = DEFAULT_ORG_ID  # packs from before revision 0010 (ADR-028)
        if table in SCD2_TABLES and out.get("valid_from") is None:  # packs from before revision 0019 (ADR-037)
            retired = out.get("status") == "retired"
            out.update(
                {
                    "valid_from": out.get("created_at"),
                    "valid_to": None,
                    "is_current": True,
                    "is_active": not retired,
                    "retired_at": out.get("updated_at") if retired else None,
                    "retired_by": None,
                }
            )
            if table == "org_resource":
                out.setdefault("status", "active")
                out.setdefault("updated_at", out.get("created_at"))
        return out

    def _insert(self, table: SeedTable, rows: list[dict]) -> int:
        if not rows:
            return 0
        home = self.access_home if table.name in ACCESS_SEED_TABLES else None
        fq = home.table(table.name) if home else self.names.table(table.name)
        query, execute = (home.query, home.execute) if home else (self._query, self._execute)
        keys = ", ".join(table.keys)
        existing = {tuple(str(r[k]) for k in table.keys) for r in query(f"SELECT {keys} FROM {fq}")}
        new = [r for r in rows if tuple(str(r.get(k)) for k in table.keys) not in existing]
        if not new:
            return 0
        columns = sorted({c for r in new for c in r if c not in table.skip})
        lit = (home.dialect if home else self.dialect).literal
        values = [f"({', '.join(lit(r.get(c)) for c in columns)})" for r in new]
        for start in range(0, len(values), self.batch_size):
            execute(
                f"INSERT INTO {fq} ({', '.join(columns)}) VALUES " + ", ".join(values[start : start + self.batch_size])
            )
        return len(new)
