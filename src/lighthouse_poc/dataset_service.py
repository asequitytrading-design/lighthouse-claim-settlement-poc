"""Evaluation datasets (moved from ``api/datasets.py`` for Q9: the worker writes them too; the API re-exports).

Two kinds, both usable by an evaluation run:
  golden set   the use case's reviewed file (config/evals/<use case>.yaml -> dataset.path); the
               default evidence for approvals
  UC dataset   an MLflow evaluation dataset in Unity Catalog (``<catalog>.<schema>.<name>``), created
               and extended from the app; an evaluation uses it with ``--dataset mlflow:<name>``

Versions (DatasetStore port, R13): an edit saved from the app (add / update / delete records + a
required change note) writes a row to ``<mkt>.eval_dataset_change`` (Alembic 0007): logical version
1, 2, ..., the content digest (what evaluation runs record as ``dataset_version``), counts and the
note; and the version's full record set to ``<mkt>.eval_dataset_snapshot`` (Alembic 0008,
``platform/dataset_versions.py``). Compare two versions = the records of both, matched by
``tags.case_id`` (else by inputs). Delta time travel (DESCRIBE HISTORY, VERSION AS OF) is an optional
Databricks extra: versions saved before 0008 and commits made outside the app.

Naming rule: a UC dataset's name starts with its use case's name (``claim_intake_triage_demo``),
so the app can list each use case's datasets from ``information_schema.tables`` (Databricks'
managed-evals API offers no search by name). Records are synthetic only:
``{"inputs": {...the prompt variables...}, "expectations": {...}, "tags": {"case_id": "..."}}``.
"""

from __future__ import annotations

import json
import logging
import re
import time
from typing import Any, Callable

from .dataset_records import dataset_record, record_payload
from .dataset_import import check_inputs, parse_records  # noqa: F401  (parse_records: used by the routes)
from .exceptions import ConfigurationError
from .platform.dataset_versions import DatasetVersionStore, DeltaTimeTravel, NoSnapshots, VersionRef, diff_records
from .platform.dialect import DatabricksDialect, SqlDialect
from .platform.saved_datasets import DatasetChanged, DatasetEditUndone, DatasetNotRestored

_SUFFIX = re.compile(r"^[a-z0-9][a-z0-9_]{0,40}$")
RECORD_TTL = 600.0


def compatibility(variables: list[str], records: list[dict], output_fields: list[str] | None = None) -> dict:
    """Does a dataset fit a prompt / use case? Errors block (the evaluation would fail or be
    meaningless); warnings allow but explain. Shared by the API checks and the UI."""
    errors, warnings = [], []
    if not records:
        errors.append("the golden dataset has no records")
    lacking = {}
    for index, record in enumerate(records, start=1):
        missing = [v for v in variables if v not in (record.get("inputs") or {})]
        if missing:
            lacking[(record.get("tags") or {}).get("case_id") or f"record {index}"] = missing
    if lacking:
        sample = ", ".join(f"{k} lacks {v}" for k, v in list(lacking.items())[:3])
        errors.append(f"{len(lacking)} of {len(records)} records do not provide the prompt variables ({sample})")
    inputs = sorted({k for r in records for k in (r.get("inputs") or {})})
    unused = [k for k in inputs if variables and k not in variables]
    if unused:
        warnings.append(
            f"inputs the prompt does not use: {', '.join(unused)} (they reach the model only when the prompt has no variables)"
        )
    if output_fields:
        unknown = sorted(
            {
                k
                for r in records
                for k in ((r.get("expectations") or {}).get("expected_fields") or {})
                if k not in output_fields
            }
        )
        if unknown:
            warnings.append(
                f"expected_fields name fields the use case's output does not define: {', '.join(unknown)} "
                "(the expected_fields rubric will count them as misses)"
            )
    return {
        "ok": not errors,
        "errors": errors,
        "warnings": warnings,
        "prompt_variables": variables,
        "dataset_inputs": inputs,
        "cases": len(records),
    }


class DatasetService:
    def __init__(
        self,
        catalog: str,
        schema: str,
        logger: logging.Logger,
        query: Callable[[str], list[dict]],
        experiment_id: Callable[[], str],
        datasets_api: Any = None,
        execute: Callable[[str], None] | None = None,
        change_table: str | None = None,
        clock: Callable[[], Any] | None = None,
        snapshots: DatasetVersionStore | None = None,
        dialect: SqlDialect | None = None,
        time_travel: DeltaTimeTravel | None = None,
    ):
        self.catalog, self.schema, self.logger = catalog, schema, logger
        self.dialect = dialect or DatabricksDialect()
        self.snapshots = snapshots or NoSnapshots()
        # Delta time travel is a Databricks-only extra (older versions, commits outside the app)
        self.time_travel = (
            time_travel
            if time_travel is not None
            else (DeltaTimeTravel(query) if self.dialect.name == "databricks" else None)
        )
        self._query, self._experiment_id = query, experiment_id
        self._execute = execute
        self.change_table = change_table
        from datetime import datetime, timezone

        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._api = datasets_api
        self._records: dict[str, tuple[float, list[dict]]] = {}

    @property
    def api(self):
        if self._api is None:
            from mlflow.genai import datasets

            self._api = datasets
        return self._api

    def full_name(self, use_case: str, suffix: str) -> str:
        if not _SUFFIX.match(suffix or ""):
            raise ConfigurationError("Golden dataset name: lowercase letters, digits and _ (e.g. demo or march_review)")
        return f"{self.catalog}.{self.schema}.{use_case}_{suffix}"

    @staticmethod
    def use_case_of(name: str, use_cases: list[str]) -> str | None:
        """By the naming rule; "intake_triage_x" belongs to intake_triage, not to intake."""
        return max((u for u in use_cases if name.rsplit(".", 1)[-1].startswith(f"{u}_")), key=len, default=None)

    def list(self, use_cases: list[str], strict: bool = False) -> list[dict]:
        """UC evaluation datasets of these use cases (by the naming rule). ``strict`` re-raises a
        failed listing (pages that show the list must say it is incomplete, not show it empty)."""
        if not use_cases:
            return []
        likes = " OR ".join(f"table_name LIKE {self.dialect.like_escape(_ident(u))}" for u in use_cases)
        try:
            rows = self._query(f"""
                SELECT table_name, last_altered, created, table_owner FROM {self.dialect.tables_relation(self.catalog)}
                WHERE table_schema = {self.dialect.string(_ident(self.schema))} AND ({likes}) ORDER BY table_name""")
        except Exception as exc:
            self.logger.warning("dataset_list_failed", extra={"error_type": type(exc).__name__})
            if strict:
                raise
            return []
        summary = self._summaries()
        out = []
        for row in rows:
            table = row["table_name"]
            use_case = max((u for u in use_cases if table.startswith(f"{u}_")), key=len)
            out.append(
                {
                    "name": f"{self.catalog}.{self.schema}.{table}",
                    "short_name": table,
                    "use_case": use_case,
                    "source": "unity_catalog",
                    "updated": row.get("last_altered") or row.get("created"),
                    "owner": row.get("table_owner"),
                    # <use case>_golden: the use case's golden set (owned in the app once adopted)
                    "golden": table == f"{use_case}_golden",
                    "adopted": f"{self.catalog}.{self.schema}.{table}" in summary,
                    **summary.get(f"{self.catalog}.{self.schema}.{table}", {}),
                }
            )
        return out

    def _summaries(self) -> dict[str, dict]:
        """Current version, record count and last change per dataset, from the change log (one query)."""
        if not self.change_table:
            return {}
        try:
            d = self.dialect
            rows = self._query(f"""SELECT dataset_name, max(dataset_version) AS version,
                       {d.arg_max("record_count", "dataset_version")} AS records, max(changed_at) AS changed_at,
                       {d.arg_max("changed_by", "dataset_version")} AS changed_by
                FROM {self.change_table} GROUP BY dataset_name""")
        except Exception:
            return {}
        return {
            r["dataset_name"]: {
                "version": f"v{int(r['version'])}",
                "records": r.get("records"),
                "updated": r.get("changed_at"),
                "changed_by": r.get("changed_by"),
            }
            for r in rows
        }

    def forget(self, name: str | None = None) -> None:
        """Drop the kept records of ``name`` (every dataset when None): a worker wrote them (Q9)."""
        if name is None:
            self._records.clear()
        else:
            self._records.pop(name, None)

    def golden_name(self, use_case: str) -> str:
        return f"{self.catalog}.{self.schema}.{_ident(use_case)}_golden"

    def golden_status(self, use_case: str) -> dict:
        found = next((d for d in self.list([use_case]) if d.get("golden")), None)
        return {
            "name": self.golden_name(use_case),
            "exists": bool(found),
            "adopted": bool(found and found.get("adopted")),
            "version": (found or {}).get("version"),
            "records": (found or {}).get("records"),
        }

    def adopt_golden(
        self, use_case: str, seed_records: list[dict], seed_label: str, variables: list[str], user: str | None = None
    ) -> dict:
        """Make the use case's golden set an owned, versioned UC dataset (v1). It reuses the table the
        evaluations already keep (``<use case>_golden``) or creates it from the seed file; from then
        on it is edited in the app and evaluations default to it."""
        name = self.golden_name(use_case)
        status = self.golden_status(use_case)
        if status["adopted"]:
            raise ConfigurationError(f"The golden set of {use_case} is already owned in the app ({status['version']})")
        self._require_change_log()
        if status["exists"]:
            records = self.records(name)
            check_inputs(records, variables)
            note = f"Adopted as the owned golden set ({len(records)} cases; seeded from {seed_label})"
            added = len(records)
        else:
            check_inputs(seed_records, variables)
            self.api.create_dataset(name=name, experiment_id=self._experiment_id()).merge_records(
                [_payload(r) for r in seed_records]
            )
            note = f"Adopted as the owned golden set: imported {len(seed_records)} cases from {seed_label}"
            added = len(seed_records)
        self._records.pop(name, None)
        version = self._log_change(name, use_case, note, added, 0, 0, user)
        self.logger.info(
            "golden_set_adopted",
            extra={
                "dataset": name,
                "use_case_id": use_case,
                "requested_by": user,
                "kpi_name": "golden_sets_owned_in_app",
                "kpi_value": 1,
            },
        )
        return {"name": name, "version": version, "records": added}

    def exists(self, name: str, use_case: str) -> bool:
        """Unique per use case, case-insensitive: Unity Catalog's table list, then the MLflow API."""
        short = name.rsplit(".", 1)[-1].lower()
        if any(d["short_name"].lower() == short for d in self.list([use_case])):
            return True
        try:
            self.api.get_dataset(name=name)
            return True
        except Exception:
            return False

    def records(self, name: str) -> list[dict]:
        hit = self._records.get(name)
        if hit and hit[0] > time.monotonic():
            return hit[1]
        frame = self.api.get_dataset(name=name).to_df()
        records = [_record(row) for row in frame.to_dict("records")]
        self._records[name] = (time.monotonic() + RECORD_TTL, records)
        return records

    def create(
        self,
        use_case: str,
        suffix: str,
        records: list[dict],
        variables: list[str],
        user: str | None = None,
        note: str | None = None,
    ) -> dict:
        name = self.full_name(use_case, suffix)
        check_inputs(records, variables)
        if self.exists(name, use_case):
            raise ConfigurationError(
                f"A golden dataset named {suffix!r} already exists for {use_case}; choose another name "
                "or add records to the existing one"
            )
        self._require_change_log()
        dataset = self.api.create_dataset(name=name, experiment_id=self._experiment_id())
        dataset.merge_records([_payload(r) for r in records])
        self._records.pop(name, None)
        self._log_change(name, use_case, (note or "").strip() or "Created", len(records), 0, 0, user)
        self.logger.info(
            "eval_dataset_created_from_app",
            extra={
                "dataset": name,
                "records": len(records),
                "use_case_id": use_case,
                "requested_by": user,
                "kpi_name": "eval_datasets_created_from_app",
                "kpi_value": 1,
            },
        )
        return {"name": name, "records": len(records), "use_case": use_case}

    def add(
        self,
        name: str,
        records: list[dict],
        variables: list[str],
        user: str | None = None,
        note: str | None = None,
        base: str | None = None,
    ) -> dict:
        result = self.edit(name, records, [], [], note or f"Added {len(records)} records", variables, user, base)
        return {"name": name, "added": len(records), "version": result["version"]}

    # ------------------------------------------------------------ edits and versions
    def edit(
        self,
        name: str,
        add: list[dict],
        update: list[dict],
        delete: list[str],
        note: str,
        variables: list[str],
        user: str | None = None,
        base: str | None = None,
    ) -> dict:
        """One saved change: delete records, replace updated ones (delete + insert, so removed
        expectation keys really go), add new ones; then log the version with its note."""
        note = (note or "").strip()
        if len(note) < 5:
            raise ConfigurationError("Describe the change (at least 5 characters); it is the version's note")
        if not (add or update or delete):
            raise ConfigurationError("Nothing to save: add, edit or delete records first")
        check_inputs(add + update, variables)
        missing_ids = [u for u in update if not u.get("dataset_record_id")]
        if missing_ids:
            raise ConfigurationError("Updated records need their dataset_record_id")
        self._require_change_log()
        latest = max((int(r["dataset_version"]) for r in self.change_log(name)), default=0) if base else 0
        if base and latest and base != f"v{latest}":
            raise DatasetChanged(f"{name} is at v{latest}, not {base}")
        removed = list(dict.fromkeys(list(delete) + [u["dataset_record_id"] for u in update]))
        self._write(name, removed, add + update)
        use_case = name.rsplit(".", 1)[-1]
        version = self._log_change(name, use_case, note, len(add), len(update), len(delete), user)
        self.logger.info(
            "eval_dataset_changed_from_app",
            extra={
                "dataset": name,
                "dataset_version": version,
                "records_added": len(add),
                "records_updated": len(update),
                "records_removed": len(delete),
                "requested_by": user,
                "kpi_name": "eval_dataset_versions_from_app",
                "kpi_value": 1,
            },
        )
        return {"name": name, "version": version, "added": len(add), "updated": len(update), "removed": len(delete)}

    def _write(self, name: str, removed: list[str], records: list[dict]) -> None:
        """Delete, then merge; a failure puts the records back (X-81). Merging first is not possible: the store
        merges records with the same inputs, so the delete would take the new record with it."""
        dataset = self.api.get_dataset(name=name)
        before = dataset.to_df().to_dict("records")
        # deleting an ID that is gone is no error to the store, so the change would look saved and not be applied
        if set(removed) - {r.get("dataset_record_id") for r in before}:
            raise DatasetChanged(f"{name}: a record of this change is no longer there")
        try:
            if removed:
                dataset.delete_records(removed)
                dataset = self.api.get_dataset(name=name)  # fresh handle after the delete commit
            if records:
                dataset.merge_records([_payload(r) for r in records])
        except Exception as exc:
            self._restore(name, before, removed, records)
            raise DatasetEditUndone(f"{name}: the change failed and the records are as before") from exc
        finally:
            self._records.pop(name, None)

    def _restore(self, name: str, before: list[dict], removed: list[str], records: list[dict]) -> None:
        """Undo only what this edit touched, so that records someone else saved meanwhile stay."""

        def inputs(row: dict) -> str:
            return json.dumps(_record(row)["inputs"], sort_keys=True, default=str)

        def content(row: dict) -> str:
            return json.dumps(_payload(_record(row)), sort_keys=True, default=str)

        try:
            dataset = self.api.get_dataset(name=name)
            now = dataset.to_df().to_dict("records")
            had = {r["dataset_record_id"]: content(r) for r in before}
            written = {inputs(r) for r in records}
            ours = {
                r["dataset_record_id"]
                for r in now
                if inputs(r) in written and had.get(r["dataset_record_id"]) != content(r)
            }
            if ours:
                dataset.delete_records(sorted(ours))
                dataset = self.api.get_dataset(name=name)
            kept = {r["dataset_record_id"] for r in now} - ours
            lost = [
                r
                for r in before
                if r["dataset_record_id"] in set(removed) | ours and r["dataset_record_id"] not in kept
            ]
            if lost:
                dataset.merge_records([_payload(_record(r)) for r in lost])
        except Exception as exc:
            self.logger.error(
                "dataset_edit_not_restored",
                exc_info=True,
                extra={"dataset": name, "records_at_risk": len(removed), "error_type": type(exc).__name__},
            )
            raise DatasetNotRestored(f"{name}: a failed change could not be undone") from exc

    def _require_change_log(self) -> None:
        if not (self._execute and self.change_table):
            raise ConfigurationError("Dataset versions need the change log table: no writer configured")
        try:
            self._query(f"SELECT 1 FROM {self.change_table} LIMIT 1")
        except Exception as exc:
            raise ConfigurationError(
                "Dataset versions need migration 0007 (eval_dataset_change): run "
                "`lighthouse platform db upgrade` for this platform prefix"
            ) from exc

    def change_log(self, name: str) -> list[dict]:
        try:
            return self._query(f"""SELECT dataset_version, delta_version, content_digest, change_note, records_added,
                       records_updated, records_removed, record_count, changed_by, changed_at
                FROM {self.change_table} WHERE dataset_name = {self.dialect.string(name)} ORDER BY dataset_version""")
        except Exception:
            return []

    def history(self, name: str) -> list[dict]:
        """Delta commits of the dataset table (Databricks only; empty elsewhere or when unavailable)."""
        if self.time_travel is None:
            return []
        try:
            return self.time_travel.history(self._fq(name))
        except ConfigurationError:
            raise
        except Exception as exc:
            self.logger.warning(
                "dataset_history_unavailable", extra={"dataset": name, "error_type": type(exc).__name__}
            )
            return []

    def versions(self, name: str) -> list[dict]:
        """Versions newest first, each with a ``ref`` to read it by. The app's logged changes (v1, v2,
        ... with notes) come from our tables; a version with an own snapshot has ref ``v<n>``, an older
        one is read through Delta time travel (``d<n>``) where available. On Databricks, Delta commits
        made outside the app are listed too (no note). One app change can produce several Delta commits
        (delete, then merge): commits up to a logged one belong to that change."""
        log = self.change_log(name)
        snapped = self.snapshots.versions(name)
        history = self.history(name)

        def app_entry(entry: dict, delta: int | None, h: dict | None = None) -> dict:
            version = int(entry["dataset_version"])
            ref = f"v{version}" if version in snapped else (f"d{delta}" if delta is not None and history else None)
            return {
                "version": version,
                "delta_version": delta,
                "ref": ref,
                "note": entry["change_note"],
                "by": entry.get("changed_by") or (h or {}).get("user"),
                "at": entry.get("changed_at") or (h or {}).get("timestamp"),
                "added": entry.get("records_added"),
                "updated": entry.get("records_updated"),
                "removed": entry.get("records_removed"),
                "records": entry.get("record_count"),
                "digest": entry.get("content_digest"),
                "source": "app",
                "snapshot": version in snapped,
            }

        if not history:  # portable path: our tables only
            out = [app_entry(e, int(e["delta_version"]) if e.get("delta_version") is not None else None) for e in log]
            return sorted(out, key=lambda v: v["version"], reverse=True)
        logged = {int(r["delta_version"]): r for r in log if r.get("delta_version") is not None}
        unplaced = [r for r in log if r.get("delta_version") is None]
        last_logged = max(logged, default=-1)
        out = [app_entry(e, None) for e in unplaced]
        for h in history:
            entry = logged.get(h["delta_version"])
            if entry:
                out.append(app_entry(entry, h["delta_version"], h))
            elif h["delta_version"] > last_logged and h["operation"] not in ("CREATE TABLE", "CREATE OR REPLACE TABLE"):
                out.append(
                    {
                        "version": None,
                        "delta_version": h["delta_version"],
                        "ref": f"d{h['delta_version']}",
                        "note": f"{h['operation']} (outside the app)",
                        "by": h["user"],
                        "at": h["timestamp"],
                        "source": "delta",
                        "snapshot": False,
                    }
                )
        return sorted(
            out,
            key=lambda v: (v["delta_version"] if v["delta_version"] is not None else -1, v["version"] or 0),
            reverse=True,
        )

    def snapshot(self, name: str, ref) -> list[dict]:
        """Records of one version: ``v<n>`` from our snapshot table, ``d<n>`` (or a bare integer) through
        Delta time travel (Databricks only)."""
        parsed = ref if isinstance(ref, VersionRef) else VersionRef.parse(ref)
        if parsed.kind == "app":
            records = self.snapshots.load(name, parsed.number)
            if records is None:
                raise ConfigurationError(
                    f"No snapshot of {name} version {parsed.number}: it was saved before "
                    "snapshots existed (migration 0008); compare it by its Delta version"
                )
            return records
        if self.time_travel is None:
            raise ConfigurationError(
                "Delta versions are a Databricks feature; this platform compares own snapshots only (v<n>)"
            )
        return [_record(r) for r in self.time_travel.rows_at(self._fq(name), parsed.number)]

    def diff(self, name: str, from_ref, to_ref) -> dict:
        """Records added, removed and changed between two versions (matched by case_id)."""
        a, b = VersionRef.parse(from_ref), VersionRef.parse(to_ref)
        result = diff_records(self.snapshot(name, a), self.snapshot(name, b))
        plain = lambda r: r.number if r.kind == "delta" else str(r)  # earlier contract: Delta versions as ints
        return {"from": plain(a), "to": plain(b), "from_ref": str(a), "to_ref": str(b), **result}

    def _log_change(
        self, name: str, use_case: str, note: str, added: int, updated: int, removed: int, user: str | None
    ) -> int:
        import uuid

        literal = self.dialect.literal
        latest = max((int(r["dataset_version"]) for r in self.change_log(name)), default=0)
        version = latest + 1
        try:  # Delta version: optional context, never blocks the log row
            delta = max((h["delta_version"] for h in self.history(name)), default=None)
        except ConfigurationError:
            delta = None
        records: list[dict] | None = None
        try:
            fresh = self.api.get_dataset(name=name)
            digest = str(getattr(fresh, "digest", "") or "")[:8] or None
            records = [_record(row) for row in fresh.to_df().to_dict("records")]
            count = len(records)
        except Exception as exc:
            self.logger.warning("dataset_state_unavailable", extra={"dataset": name, "error_type": type(exc).__name__})
            digest, count = None, None
        values = [
            uuid.uuid4().hex,
            name,
            use_case,
            version,
            delta,
            digest,
            note,
            added,
            updated,
            removed,
            count,
            user,
            self._clock(),
        ]
        self._execute(
            f"INSERT INTO {self.change_table} (change_id, dataset_name, use_case_id, dataset_version, "
            f"delta_version, content_digest, change_note, records_added, records_updated, records_removed, "
            f"record_count, changed_by, changed_at) VALUES ({', '.join(literal(v) for v in values)})"
        )
        # own snapshot of this version (DatasetStore port): best effort, the change is already saved
        status = self.snapshots.save(name, version, records) if records is not None else "skipped: dataset not readable"
        if status != "written":
            self.logger.info(
                "dataset_snapshot_status", extra={"dataset": name, "dataset_version": version, "status": status}
            )
        return version

    def _fq(self, name: str) -> str:
        parts = name.split(".")
        if len(parts) != 3 or parts[0] != self.catalog or parts[1] != self.schema:
            raise ConfigurationError(f"{name} is not a dataset of {self.catalog}.{self.schema}")
        return ".".join(_ident(p) for p in parts)


_record, _payload = dataset_record, record_payload  # in core since Q12 (lighthouse_poc.dataset_records)


def _ident(value: str) -> str:
    if not re.match(r"^[A-Za-z0-9_]+$", value or ""):
        raise ConfigurationError(f"invalid identifier {value!r}")
    return value


def build_dataset_store(
    profile,
    logger: logging.Logger,
    query: Callable[[str], list[dict]],
    execute: Callable[[str], Any],
    experiment_of: Callable[[str], str | None],
    org_of: Callable[[str], str],
    default_experiment: Callable[[], str],
    queries=None,
):
    """The profile's dataset store (DatasetStore port, R13), the same for the API and the worker (Q9).

    ``platform.dataset_store: platform``: the platform's own tables with a copy in MLflow (US6); otherwise MLflow
    managed-evals datasets in Unity Catalog next to the prompts, with versions in our tables. ``query`` may cache
    reads (the API passes a short-lived cache); ``execute`` writes. ``experiment_of(use_case)`` names the use case's
    experiment for the MLflow copy, ``default_experiment()`` the profile's one."""
    from .exceptions import DatasetStoreUnavailable
    from .platform.dataset_versions import SqlSnapshotStore
    from .platform.queries import queries_for
    from .platform.runtime import platform_names
    from .platform.saved_datasets import MlflowCopy, build_saved_datasets, keeps_datasets

    if keeps_datasets(profile):  # our own tables; MLflow only gets a copy (US6)
        return build_saved_datasets(
            profile, logger, query, execute, copy=MlflowCopy(experiment_of, logger), org_of=org_of
        )
    parts = (profile.prompt_name or "workspace.lighthouse.x").split(".")
    if len(parts) < 3:  # datasets are named next to the UC prompts
        raise DatasetStoreUnavailable(
            f"Evaluation datasets need a Unity Catalog prompt name (catalog.schema.name); profile "
            f"'{profile.name}' uses '{profile.prompt_name}'. Datasets on an open-source "
            "MLflow registry are not supported yet (docs/portability.md, DatasetStore)."
        )
    catalog, schema = parts[:2]
    names = platform_names(profile)
    mkt = f"{names.catalog}.{names.marketplace}"
    dialect = (queries() if queries else queries_for(profile)).dialect  # read only here: it needs the platform
    return DatasetService(
        catalog,
        schema,
        logger,
        query,
        default_experiment,
        execute=execute,
        change_table=f"{mkt}.eval_dataset_change",
        dialect=dialect,
        snapshots=SqlSnapshotStore(f"{mkt}.eval_dataset_snapshot", query, execute, logger, dialect),
    )
