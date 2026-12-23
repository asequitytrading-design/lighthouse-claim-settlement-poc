"""Evaluation datasets kept in the platform's own tables (DatasetStore port, US6, ADR-030).

Used where MLflow has no dataset versions (open-source MLflow). Every save is a new version: one row in
``eval_dataset_change`` (0007) and the full record set in ``eval_dataset_snapshot`` (0008). These tables
are the source of truth; MLflow only gets a copy of the current version for its own pages, and a copy that
could not be written never undoes a save.

The change row is written first and its ID follows from name and version, so of two people saving at the
same moment one is refused. All records go in with one statement; a version whose records are not all there
was interrupted, is never shown or used, and its number is skipped.

Same interface as ``api/datasets.DatasetService`` (Unity Catalog datasets); ``platform.dataset_store`` chooses.
"""

from __future__ import annotations

import hashlib
import logging
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Callable

from ..access.model import DEFAULT_ORG_ID
from ..dataset_import import check_inputs, check_unique
from ..eval_config import records_digest
from ..exceptions import ConfigurationError, LighthouseError
from .dataset_versions import SqlSnapshotStore, VersionRef, diff_records

MAX_DATASET_RECORDS = 2000
_SUFFIX = re.compile(r"^[a-z0-9][a-z0-9_]{0,40}$")


class DatasetChanged(LighthouseError):
    """Someone saved another version since this one was opened."""


class DatasetNotSaved(LighthouseError):
    """The records could not be written; the started version is not used."""


class DatasetEditUndone(DatasetNotSaved):
    """A change failed and was undone: the records are as before, under new IDs (X-81)."""


class DatasetNotRestored(LighthouseError):
    """A change failed part way and the records it touched could not be put back (X-81)."""


class MlflowCopy:
    """The current records as an MLflow evaluation dataset in the use case's experiment. Best effort."""

    def __init__(self, experiment_id: Callable[[str], str | None], logger: logging.Logger, api: Any = None):
        self._experiment_id, self._logger, self._api = experiment_id, logger, api

    def write(self, name: str, use_case: str, records: list[dict]) -> str:
        """ "written" or "skipped: <reason>"."""
        try:
            experiment_id = self._experiment_id(use_case)
            if experiment_id is None:
                return "skipped: the use case has no experiment yet"
            api = self._api
            if api is None:
                from mlflow.genai import datasets as api
            # search first: open-source MLflow accepts a second dataset with the same name
            found = [d for d in api.search_datasets(experiment_ids=[experiment_id]) if d.name == name]
            dataset = (
                api.get_dataset(dataset_id=found[0].dataset_id)
                if found
                else api.create_dataset(name=name, experiment_id=experiment_id)
            )
            old = [r["dataset_record_id"] for r in dataset.to_df().to_dict("records")] if found else []
            if old:
                dataset.delete_records(old)  # merging keeps expectations that were removed
            dataset.merge_records([{k: r[k] for k in ("inputs", "expectations", "tags") if r.get(k)} for r in records])
            return "written"
        except Exception as exc:
            self._logger.warning(
                "dataset_mlflow_copy_failed", extra={"dataset": name, "error_type": type(exc).__name__}
            )
            return "skipped: MLflow did not accept it"


class SavedDatasets:
    def __init__(
        self,
        query: Callable[[str], list[dict]],
        execute: Callable[[str], Any],
        queries: Callable[[], Any],
        snapshots: SqlSnapshotStore,
        logger: logging.Logger,
        copy: MlflowCopy | None = None,
        org_of: Callable[[str], str] = lambda use_case: DEFAULT_ORG_ID,
    ):
        self._query, self._execute, self._queries = query, execute, queries
        self._snapshots, self._logger, self._copy, self._org_of = snapshots, logger, copy, org_of

    # ----------------------------------------------------------------------- read
    def _saves(self, name: str) -> list[dict]:
        """Every started version, newest first."""
        return self._query(self._queries().dataset_saves("dataset_name", [name]))

    @staticmethod
    def _complete(rows: list[dict]) -> list[dict]:
        return [r for r in rows if r.get("saved") is not None and int(r["saved"]) == int(r["record_count"] or -1)]

    def list(self, use_cases: list[str], strict: bool = False) -> list[dict]:
        if not use_cases:
            return []
        try:
            rows = self._complete(self._query(self._queries().dataset_saves("use_case_id", use_cases)))
        except Exception as exc:
            self._logger.warning("dataset_list_failed", extra={"error_type": type(exc).__name__})
            if strict:
                raise
            return []
        newest: dict[str, dict] = {}
        for row in rows:
            newest.setdefault(row["dataset_name"], row)
        return [
            {
                "name": name,
                "short_name": name,
                "use_case": r["use_case_id"],
                "source": "platform",
                "updated": r["changed_at"],
                "changed_by": r["changed_by"],
                "golden": name == self.golden_name(r["use_case_id"]),
                "adopted": True,
                "version": f"v{r['dataset_version']}",
                "records": r["record_count"],
            }
            for name, r in sorted(newest.items())
        ]

    def use_case_of(self, name: str, use_cases: list[str]) -> str | None:
        rows = self._complete(self._saves(name))
        return rows[0]["use_case_id"] if rows and rows[0]["use_case_id"] in use_cases else None

    @staticmethod
    def golden_name(use_case: str) -> str:
        return f"{use_case}_golden"

    def golden_status(self, use_case: str) -> dict:
        found = next((d for d in self.list([use_case]) if d["golden"]), None)
        return {
            "name": self.golden_name(use_case),
            "exists": bool(found),
            "adopted": bool(found),
            "version": (found or {}).get("version"),
            "records": (found or {}).get("records"),
        }

    def change_log(self, name: str) -> list[dict]:
        """Complete versions, oldest first."""
        return self._complete(self._saves(name))[::-1]

    def versions(self, name: str) -> list[dict]:
        return [
            {
                "version": int(r["dataset_version"]),
                "delta_version": None,
                "ref": f"v{r['dataset_version']}",
                "note": r["change_note"],
                "by": r["changed_by"],
                "at": r["changed_at"],
                "added": r["records_added"],
                "updated": r["records_updated"],
                "removed": r["records_removed"],
                "records": r["record_count"],
                "digest": r["content_digest"],
                "source": "app",
                "snapshot": True,
            }
            for r in self._complete(self._saves(name))
        ]

    def snapshot(self, name: str, ref) -> list[dict]:
        parsed = VersionRef.parse(ref)
        if parsed.kind != "app" or parsed.number not in {v["version"] for v in self.versions(name)}:
            raise ConfigurationError(f"{name} has no version {ref}")
        return self._load(name, parsed.number)

    def _load(self, name: str, version: int) -> list[dict]:
        records = self._snapshots.load(name, version)
        if not records:
            raise DatasetNotSaved(f"records of {name} v{version} are not readable")
        return records

    def records(self, name: str) -> list[dict]:
        return self._load(name, self._current(name)["dataset_version"])

    def current(self, name: str, use_case: str | None = None) -> tuple[list[dict], str] | None:
        """(records, digest) for an evaluation; None when there is no such dataset (of that use case)."""
        rows = self._complete(self._saves(name))
        if not rows or (use_case and rows[0]["use_case_id"] != use_case):
            return None
        return self._load(name, rows[0]["dataset_version"]), rows[0]["content_digest"]

    def _current(self, name: str) -> dict:
        rows = self._complete(self._saves(name))
        if not rows:
            raise ConfigurationError(f"There is no golden dataset {name}")
        return rows[0]

    def diff(self, name: str, from_ref, to_ref) -> dict:
        return {
            "from": str(from_ref),
            "to": str(to_ref),
            "from_ref": str(from_ref),
            "to_ref": str(to_ref),
            **diff_records(self.snapshot(name, from_ref), self.snapshot(name, to_ref)),
        }

    # ----------------------------------------------------------------------- save
    def exists(self, name: str, use_case: str) -> bool:
        """A complete save of ``name`` is kept (the check ``create`` makes, asked before a job is queued, Q9)."""
        return bool(self._complete(self._saves(name)))

    def create(
        self,
        use_case: str,
        suffix: str,
        records: list[dict],
        variables: list[str],
        user: str | None = None,
        note: str | None = None,
    ) -> dict:
        if not _SUFFIX.match(suffix or ""):
            raise ConfigurationError(
                "Golden dataset name: lowercase letters, digits and _ (e.g. golden or march_review)"
            )
        name = f"{use_case}_{suffix}"
        if self._complete(self._saves(name)):
            raise ConfigurationError(
                f"A golden dataset named {suffix!r} already exists for {use_case}; choose another name "
                "or add records to the existing one"
            )
        check_inputs(records, variables)
        saved = self._save(
            name,
            use_case,
            records,
            (note or "").strip() or f"Created with {len(records)} records",
            (len(records), 0, 0),
            user,
        )
        return {**saved, "records": len(records), "use_case": use_case}

    def adopt_golden(
        self, use_case: str, seed_records: list[dict], seed_label: str, variables: list[str], user: str | None = None
    ) -> dict:
        """The reviewed seed file becomes version 1 of the golden set, owned in the app."""
        return self.create(
            use_case,
            "golden",
            seed_records,
            variables,
            user,
            f"Adopted as the owned golden set: {len(seed_records)} cases from {seed_label}",
        )

    def add(
        self,
        name: str,
        records: list[dict],
        variables: list[str],
        user: str | None = None,
        note: str | None = None,
        base: str | None = None,
    ) -> dict:
        saved = self.edit(name, records, [], [], note or f"Added {len(records)} records", variables, user, base)
        return {"name": name, "added": len(records), "version": saved["version"], "mlflow_copy": saved["mlflow_copy"]}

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
        """One saved change -> the next version. ``base``: the version the person was looking at."""
        note = (note or "").strip()
        if len(note) < 5:
            raise ConfigurationError("Describe the change (at least 5 characters); it is the version's note")
        if not (add or update or delete):
            raise ConfigurationError("Nothing to save: add, edit or delete records first")
        check_inputs(add + update, variables)
        current = self._current(name)
        if base and base != f"v{current['dataset_version']}":
            raise DatasetChanged(f"{name} is at v{current['dataset_version']}, not {base}")
        records = {r["dataset_record_id"]: r for r in self._load(name, current["dataset_version"])}
        changed = {u.get("dataset_record_id"): u for u in update}
        if (set(changed) | set(delete)) - set(records):
            raise DatasetChanged(f"{name}: a changed record is not in v{current['dataset_version']}")
        kept = [changed.get(i, r) for i, r in records.items() if i not in set(delete)]
        saved = self._save(
            name, current["use_case_id"], kept + add, note, (len(add), len(changed), len(set(delete))), user
        )
        return {**saved, "added": len(add), "updated": len(changed), "removed": len(set(delete))}

    def _save(
        self, name: str, use_case: str, records: list[dict], note: str, counts: tuple[int, int, int], user: str | None
    ) -> dict:
        if not 1 <= len(records) <= MAX_DATASET_RECORDS:
            raise ConfigurationError(
                f"A golden dataset has 1 to {MAX_DATASET_RECORDS} records; this would have {len(records)}"
            )
        check_unique(records)
        records = [
            {
                "dataset_record_id": r.get("dataset_record_id") or uuid.uuid4().hex,
                "inputs": r["inputs"],
                "expectations": r.get("expectations") or {},
                "tags": r.get("tags") or {},
            }
            for r in records
        ]
        version = max((int(r["dataset_version"]) for r in self._saves(name)), default=0) + 1
        digest = records_digest(records)[:8]
        try:
            self._execute(
                self._queries().insert_row(
                    "eval_dataset_change",
                    {
                        "change_id": hashlib.sha256(f"{name}|{version}".encode()).hexdigest()[:32],
                        "dataset_name": name,
                        "use_case_id": use_case,
                        "org_id": self._org_of(use_case),
                        "dataset_version": version,
                        "content_digest": digest,
                        "change_note": note,
                        "records_added": counts[0],
                        "records_updated": counts[1],
                        "records_removed": counts[2],
                        "record_count": len(records),
                        "changed_by": user,
                        "changed_at": datetime.now(timezone.utc),
                    },
                )
            )
        except Exception as exc:
            if any(int(r["dataset_version"]) == version for r in self._saves(name)):
                raise DatasetChanged(f"{name} v{version} was saved by someone else") from exc
            raise
        status = self._snapshots.save(name, version, records)
        if status != "written":
            raise DatasetNotSaved(f"{name} v{version}: {status}")
        copy = self._copy.write(name, use_case, records) if self._copy else "skipped: not set up"
        self._logger.info(
            "eval_dataset_saved",
            extra={
                "dataset": name,
                "dataset_version": version,
                "use_case_id": use_case,
                "records": len(records),
                "status": copy,
                "kpi_name": "eval_dataset_versions_from_app",
                "kpi_value": 1,
            },
        )
        return {"name": name, "version": version, "mlflow_copy": copy}


def keeps_datasets(profile) -> bool:
    """Whether the profile keeps datasets in the platform's own tables."""
    store = profile.platform.dataset_store if profile.platform else "unity_catalog"
    if store not in ("unity_catalog", "platform"):
        raise ConfigurationError(f"platform.dataset_store must be unity_catalog or platform, not {store!r}")
    return store == "platform"


def build_saved_datasets(
    profile,
    logger: logging.Logger,
    query,
    execute,
    copy: MlflowCopy | None = None,
    org_of: Callable[[str], str] = lambda use_case: DEFAULT_ORG_ID,
) -> SavedDatasets:
    from .queries import queries_for
    from .runtime import platform_names

    queries = queries_for(profile)
    snapshots = SqlSnapshotStore(
        platform_names(profile).table("eval_dataset_snapshot"),
        query,
        execute,
        logger,
        queries.dialect,
        batch_size=MAX_DATASET_RECORDS,
    )
    return SavedDatasets(query, execute, lambda: queries, snapshots, logger, copy, org_of)
