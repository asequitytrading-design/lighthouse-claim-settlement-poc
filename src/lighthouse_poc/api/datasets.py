"""Evaluation datasets behind the demo UI.

Two kinds, both usable by an evaluation run:
  golden set   the use case's reviewed file (config/evals/<use case>.yaml -> dataset.path); the
               default evidence for approvals
  UC dataset   an MLflow evaluation dataset in Unity Catalog (``<catalog>.<schema>.<name>``), created
               and extended from the app; an evaluation uses it with ``--dataset mlflow:<name>``

Versions: every edit is a Delta table version (DESCRIBE HISTORY, VERSION AS OF). An edit saved from
the app (add / update / delete records + a required change note) also writes a row to
``<mkt>.eval_dataset_change`` (Alembic 0007): logical version 1, 2, ..., the Delta version, the
content digest (what evaluation runs record as ``dataset_version``), counts and the note. Compare
two versions = the records of both Delta versions, matched by ``tags.case_id`` (else by inputs).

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

from ..exceptions import ConfigurationError

_SUFFIX = re.compile(r"^[a-z0-9][a-z0-9_]{0,40}$")
RECORD_TTL = 600.0
MAX_RECORDS = 500


def parse_records(text: str) -> list[dict]:
    """JSONL (one record per line) or a JSON array -> records; clear errors with line numbers."""
    text = (text or "").strip()
    if not text:
        raise ConfigurationError("No records: paste JSONL (one JSON object per line) or a JSON array")
    if text.startswith("["):
        try:
            raw = json.loads(text)
        except ValueError as exc:
            raise ConfigurationError(f"Not valid JSON: {exc}") from exc
        items = list(enumerate(raw, start=1))
    else:
        items = []
        for number, line in enumerate(text.splitlines(), start=1):
            if not line.strip():
                continue
            try:
                items.append((number, json.loads(line)))
            except ValueError as exc:
                raise ConfigurationError(f"Line {number} is not valid JSON: {exc.msg}") from exc
    if len(items) > MAX_RECORDS:
        raise ConfigurationError(f"At most {MAX_RECORDS} records per upload")
    records = []
    for number, item in items:
        if not isinstance(item, dict) or not isinstance(item.get("inputs"), dict):
            raise ConfigurationError(f"Record {number}: needs an \"inputs\" object")
        if "expectations" in item and not isinstance(item["expectations"], dict):
            raise ConfigurationError(f"Record {number}: \"expectations\" must be an object")
        records.append({"inputs": item["inputs"], "expectations": item.get("expectations") or {},
                        "tags": {str(k): str(v) for k, v in (item.get("tags") or {}).items()}})
    return records


def compatibility(variables: list[str], records: list[dict], output_fields: list[str] | None = None) -> dict:
    """Does a dataset fit a prompt / use case? Errors block (the evaluation would fail or be
    meaningless); warnings allow but explain. Shared by the API checks and the UI."""
    errors, warnings = [], []
    if not records:
        errors.append("the dataset has no records")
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
        warnings.append(f"inputs the prompt does not use: {', '.join(unused)} (they reach the model only when the prompt has no variables)")
    if output_fields:
        unknown = sorted({k for r in records for k in ((r.get("expectations") or {}).get("expected_fields") or {})
                          if k not in output_fields})
        if unknown:
            warnings.append(f"expected_fields name fields the use case's output does not define: {', '.join(unknown)} "
                            "(the expected_fields rubric will count them as misses)")
    return {"ok": not errors, "errors": errors, "warnings": warnings, "prompt_variables": variables,
            "dataset_inputs": inputs, "cases": len(records)}


def check_inputs(records: list[dict], variables: list[str]) -> None:
    """Every record must provide the variables the use case's prompts use."""
    for number, record in enumerate(records, start=1):
        missing = [v for v in variables if v not in record["inputs"]]
        if missing:
            raise ConfigurationError(f"Record {number} ({record['tags'].get('case_id', 'no case_id')}): "
                                     f"missing inputs {missing}; the use case's prompts need {variables}")


class DatasetService:
    def __init__(self, catalog: str, schema: str, logger: logging.Logger,
                 query: Callable[[str], list[dict]], experiment_id: Callable[[], str],
                 datasets_api: Any = None, execute: Callable[[str], None] | None = None,
                 change_table: str | None = None, clock: Callable[[], Any] | None = None):
        self.catalog, self.schema, self.logger = catalog, schema, logger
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
            raise ConfigurationError("Dataset name: lowercase letters, digits and _ (e.g. demo or march_review)")
        return f"{self.catalog}.{self.schema}.{use_case}_{suffix}"

    def list(self, use_cases: list[str]) -> list[dict]:
        """UC evaluation datasets of these use cases (by the naming rule)."""
        if not use_cases:
            return []
        likes = " OR ".join(f"table_name LIKE '{_ident(u)}\\_%'" for u in use_cases)
        try:
            rows = self._query(f"""
                SELECT table_name, last_altered, created, table_owner FROM {self.catalog}.information_schema.tables
                WHERE table_schema = '{_ident(self.schema)}' AND ({likes}) ORDER BY table_name""")
        except Exception as exc:
            self.logger.warning("dataset_list_failed", extra={"error_type": type(exc).__name__})
            return []
        summary = self._summaries()
        out = []
        for row in rows:
            table = row["table_name"]
            use_case = max((u for u in use_cases if table.startswith(f"{u}_")), key=len)
            out.append({"name": f"{self.catalog}.{self.schema}.{table}", "short_name": table, "use_case": use_case,
                        "source": "unity_catalog", "updated": row.get("last_altered") or row.get("created"),
                        "owner": row.get("table_owner"),
                        # <use case>_golden: the use case's golden set (owned in the app once adopted)
                        "golden": table == f"{use_case}_golden",
                        "adopted": f"{self.catalog}.{self.schema}.{table}" in summary,
                        **summary.get(f"{self.catalog}.{self.schema}.{table}", {})})
        return out

    def _summaries(self) -> dict[str, dict]:
        """Current version, record count and last change per dataset, from the change log (one query)."""
        if not self.change_table:
            return {}
        try:
            rows = self._query(f"""SELECT dataset_name, max(dataset_version) AS version,
                       max_by(record_count, dataset_version) AS records, max(changed_at) AS changed_at,
                       max_by(changed_by, dataset_version) AS changed_by
                FROM {self.change_table} GROUP BY dataset_name""")
        except Exception:
            return {}
        return {r["dataset_name"]: {"version": f"v{int(r['version'])}", "records": r.get("records"),
                                    "updated": r.get("changed_at"), "changed_by": r.get("changed_by")} for r in rows}

    def golden_name(self, use_case: str) -> str:
        return f"{self.catalog}.{self.schema}.{_ident(use_case)}_golden"

    def golden_status(self, use_case: str) -> dict:
        found = next((d for d in self.list([use_case]) if d.get("golden")), None)
        return {"name": self.golden_name(use_case), "exists": bool(found), "adopted": bool(found and found.get("adopted")),
                "version": (found or {}).get("version"), "records": (found or {}).get("records")}

    def adopt_golden(self, use_case: str, seed_records: list[dict], seed_label: str, variables: list[str],
                     user: str | None = None) -> dict:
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
                [_payload(r) for r in seed_records])
            note = f"Adopted as the owned golden set: imported {len(seed_records)} cases from {seed_label}"
            added = len(seed_records)
        self._records.pop(name, None)
        version = self._log_change(name, use_case, note, added, 0, 0, user)
        self.logger.info("golden_set_adopted", extra={"dataset": name, "use_case_id": use_case, "requested_by": user,
                                                      "kpi_name": "golden_sets_owned_in_app", "kpi_value": 1})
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

    def create(self, use_case: str, suffix: str, records: list[dict], variables: list[str],
               user: str | None = None) -> dict:
        name = self.full_name(use_case, suffix)
        check_inputs(records, variables)
        if self.exists(name, use_case):
            raise ConfigurationError(f"A dataset named {suffix!r} already exists for {use_case}; choose another name "
                                     "or add records to the existing one")
        self._require_change_log()
        dataset = self.api.create_dataset(name=name, experiment_id=self._experiment_id())
        dataset.merge_records([_payload(r) for r in records])
        self._records.pop(name, None)
        self._log_change(name, use_case, "Created", len(records), 0, 0, user)
        self.logger.info("eval_dataset_created_from_app", extra={
            "dataset": name, "records": len(records), "use_case_id": use_case, "requested_by": user,
            "kpi_name": "eval_datasets_created_from_app", "kpi_value": 1})
        return {"name": name, "records": len(records), "use_case": use_case}

    def add(self, name: str, records: list[dict], variables: list[str], user: str | None = None,
            note: str | None = None) -> dict:
        result = self.edit(name, records, [], [], note or f"Added {len(records)} records", variables, user)
        return {"name": name, "added": len(records), "version": result["version"]}

    # ------------------------------------------------------------ edits and versions
    def edit(self, name: str, add: list[dict], update: list[dict], delete: list[str], note: str,
             variables: list[str], user: str | None = None) -> dict:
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
        dataset = self.api.get_dataset(name=name)
        removed = list(dict.fromkeys(list(delete) + [u["dataset_record_id"] for u in update]))
        if removed:
            dataset.delete_records(removed)
            dataset = self.api.get_dataset(name=name)      # fresh handle after the delete commit
        if add or update:
            dataset.merge_records([_payload(r) for r in add + update])
        self._records.pop(name, None)
        use_case = name.rsplit(".", 1)[-1]
        version = self._log_change(name, use_case, note, len(add), len(update), len(delete), user)
        self.logger.info("eval_dataset_changed_from_app", extra={
            "dataset": name, "dataset_version": version, "records_added": len(add), "records_updated": len(update),
            "records_removed": len(delete), "requested_by": user, "kpi_name": "eval_dataset_versions_from_app", "kpi_value": 1})
        return {"name": name, "version": version, "added": len(add), "updated": len(update), "removed": len(delete)}

    def _require_change_log(self) -> None:
        if not (self._execute and self.change_table):
            raise ConfigurationError("Dataset versions need the change log table: no writer configured")
        try:
            self._query(f"SELECT 1 FROM {self.change_table} LIMIT 1")
        except Exception as exc:
            raise ConfigurationError("Dataset versions need migration 0007 (eval_dataset_change): run "
                                     "`lighthouse platform db upgrade` for this platform prefix") from exc

    def change_log(self, name: str) -> list[dict]:
        from ..platform.sql import literal
        try:
            return self._query(f"""SELECT dataset_version, delta_version, content_digest, change_note, records_added,
                       records_updated, records_removed, record_count, changed_by, changed_at
                FROM {self.change_table} WHERE dataset_name = {literal(name)} ORDER BY dataset_version""")
        except Exception:
            return []

    def history(self, name: str) -> list[dict]:
        rows = self._query(f"DESCRIBE HISTORY {self._fq(name)}")
        return [{"delta_version": int(r["version"]), "timestamp": r.get("timestamp"), "operation": r.get("operation"),
                 "user": r.get("userName")} for r in rows]

    def versions(self, name: str) -> list[dict]:
        """Versions newest first: the app's logged changes (v1, v2, ... with notes) plus Delta commits
        made elsewhere (e.g. a notebook), which have no note. One app change can produce several
        Delta commits (delete, then merge): commits up to a logged one belong to that change."""
        logged = {int(r["delta_version"]): r for r in self.change_log(name) if r.get("delta_version") is not None}
        last_logged = max(logged, default=-1)
        out = []
        for h in self.history(name):
            entry = logged.get(h["delta_version"])
            if entry:
                out.append({"version": int(entry["dataset_version"]), "delta_version": h["delta_version"],
                            "note": entry["change_note"], "by": entry.get("changed_by") or h["user"],
                            "at": entry.get("changed_at") or h["timestamp"], "added": entry.get("records_added"),
                            "updated": entry.get("records_updated"), "removed": entry.get("records_removed"),
                            "records": entry.get("record_count"), "digest": entry.get("content_digest"), "source": "app"})
            elif h["delta_version"] > last_logged and h["operation"] not in ("CREATE TABLE", "CREATE OR REPLACE TABLE"):
                out.append({"version": None, "delta_version": h["delta_version"], "note": f"{h['operation']} (outside the app)",
                            "by": h["user"], "at": h["timestamp"], "source": "delta"})
        return sorted(out, key=lambda v: v["delta_version"], reverse=True)

    def snapshot(self, name: str, delta_version: int) -> list[dict]:
        rows = self._query(f"SELECT dataset_record_id, inputs, expectations, tags FROM {self._fq(name)} "
                           f"VERSION AS OF {int(delta_version)}")
        return [_record(r) for r in rows]

    def diff(self, name: str, from_version: int, to_version: int) -> dict:
        """Records added, removed and changed between two Delta versions (matched by case_id)."""
        before = {_key(r): r for r in self.snapshot(name, from_version)}
        after = {_key(r): r for r in self.snapshot(name, to_version)}
        strip = lambda r: {k: r[k] for k in ("inputs", "expectations", "tags")}
        changed = [{"key": k, "before": strip(before[k]), "after": strip(after[k])}
                   for k in before.keys() & after.keys() if strip(before[k]) != strip(after[k])]
        return {"from": from_version, "to": to_version,
                "added": [dict(strip(after[k]), key=k) for k in sorted(after.keys() - before.keys())],
                "removed": [dict(strip(before[k]), key=k) for k in sorted(before.keys() - after.keys())],
                "changed": sorted(changed, key=lambda c: c["key"]),
                "unchanged": len([k for k in before.keys() & after.keys() if strip(before[k]) == strip(after[k])])}

    def _log_change(self, name: str, use_case: str, note: str, added: int, updated: int, removed: int,
                    user: str | None) -> int:
        import uuid
        from ..platform.sql import literal
        latest = max((int(r["dataset_version"]) for r in self.change_log(name)), default=0)
        version = latest + 1
        try:
            delta = max(h["delta_version"] for h in self.history(name))
        except Exception:
            delta = None
        try:
            fresh = self.api.get_dataset(name=name)
            digest = str(getattr(fresh, "digest", "") or "")[:8] or None
            count = len(fresh.to_df().to_dict("records"))
        except Exception:
            digest, count = None, None
        values = [uuid.uuid4().hex, name, use_case, version, delta, digest, note, added, updated, removed, count,
                  user, self._clock()]
        self._execute(f"INSERT INTO {self.change_table} (change_id, dataset_name, use_case_id, dataset_version, "
                      f"delta_version, content_digest, change_note, records_added, records_updated, records_removed, "
                      f"record_count, changed_by, changed_at) VALUES ({', '.join(literal(v) for v in values)})")
        return version

    def _fq(self, name: str) -> str:
        parts = name.split(".")
        if len(parts) != 3 or parts[0] != self.catalog or parts[1] != self.schema:
            raise ConfigurationError(f"{name} is not a dataset of {self.catalog}.{self.schema}")
        return ".".join(_ident(p) for p in parts)


def _record(row: dict) -> dict:
    """A dataset row (MLflow DataFrame or SQL; JSON strings or dicts) -> record."""
    from ..prompt_eval import unwrap_expectations
    inputs = row.get("inputs")
    if isinstance(inputs, str):
        try:
            inputs = json.loads(inputs)
        except ValueError:
            inputs = {"input": inputs}
    tags = row.get("tags") or {}
    if isinstance(tags, str):
        try:
            tags = json.loads(tags)
        except ValueError:
            tags = {}
    return {"dataset_record_id": row.get("dataset_record_id"), "inputs": inputs or {},
            "expectations": unwrap_expectations(row.get("expectations") or {}),
            "tags": {str(k): str(v) for k, v in dict(tags).items() if not str(k).startswith("mlflow.")}}


def _payload(record: dict) -> dict:
    out = {"inputs": record["inputs"], "expectations": record.get("expectations") or {}}
    if record.get("tags"):
        out["tags"] = record["tags"]
    return out


def _key(record: dict) -> str:
    return record["tags"].get("case_id") or json.dumps(record["inputs"], sort_keys=True)


def _ident(value: str) -> str:
    if not re.match(r"^[A-Za-z0-9_]+$", value or ""):
        raise ConfigurationError(f"invalid identifier {value!r}")
    return value
