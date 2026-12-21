"""Evaluation dataset records as the API, the seed pack and the stores exchange them (core; Q12 moved them out of
the API so core never imports it)."""

from __future__ import annotations

import json


def dataset_record(row: dict) -> dict:
    """A dataset row (MLflow DataFrame or SQL; JSON strings or dicts) -> record."""
    from .prompt_eval import unwrap_expectations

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
    return {
        "dataset_record_id": row.get("dataset_record_id"),
        "inputs": inputs or {},
        "expectations": unwrap_expectations(row.get("expectations") or {}),
        "tags": {str(k): str(v) for k, v in dict(tags).items() if not str(k).startswith("mlflow.")},
    }


def record_payload(record: dict) -> dict:
    """A record as written back to a dataset: inputs, expectations and tags when there are any."""
    out = {"inputs": record["inputs"], "expectations": record.get("expectations") or {}}
    if record.get("tags"):
        out["tags"] = record["tags"]
    return out
