"""The governed model list: config/model_catalog.yaml -> <mkt>.model_catalog (type-2 history).

Reference data changes often (a model approved, retired, re-verified); structure changes rarely.
So the list is not an Alembic migration: it is synced. A changed entry closes its current row
(valid_to, is_current = false) and opens a new one, so every evaluation run and invocation can be
traced to the catalog entry that was in force at the time. A model saved in the app (``edited_by``, ADR-041) is left as it is.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import asdict, dataclass, field, replace
from datetime import date
from pathlib import Path
from typing import Any

import yaml

from ..config import PROJECT_ROOT
from ..exceptions import ConfigurationError
from .naming import PlatformNames
from .sql import literal

CATALOG_FILE = PROJECT_ROOT / "config" / "model_catalog.yaml"
TASKS = {"chat", "embeddings"}
ROLES = {"app", "judge", "embedding"}
STATUSES = {"approved", "candidate", "unavailable", "retired"}


@dataclass(frozen=True)
class ModelEntry:
    key: str
    model_service: str
    task: str
    status: str
    roles: tuple[str, ...] = field(default_factory=tuple)
    family: str | None = None
    provider: str | None = None
    embedding_dimensions: int | None = None
    verified: str | None = None
    notes: str | None = None
    gateway_route: str | None = None  # given in the app only (ADR-041); None: the profile's route
    gateway_model: str | None = None
    register_id: str | None = None  # the register entry that allows this model (MM8); given in the app only
    model_version: str | None = None
    platform: str | None = None

    def record_hash(self) -> str:
        values = asdict(self)
        for name in (
            "gateway_route",
            "gateway_model",
            "register_id",
            "model_version",
            "platform",
        ):  # left out when empty: the files' hashes stay the same
            if values[name] is None:
                del values[name]
        payload = json.dumps(values, sort_keys=True, default=list)
        return hashlib.sha256(payload.encode()).hexdigest()[:16]

    def allows(self, role: str) -> bool:
        return self.status == "approved" and role in self.roles


def _entry(raw: dict, index: int) -> ModelEntry:
    where = f"models[{index}] ({raw.get('key', '?')})"
    for required in ("key", "model_service", "task", "status"):
        if not raw.get(required):
            raise ConfigurationError(f"{where}: '{required}' is required")
    if raw["task"] not in TASKS:
        raise ConfigurationError(f"{where}: task must be one of {sorted(TASKS)}")
    if raw["status"] not in STATUSES:
        raise ConfigurationError(f"{where}: status must be one of {sorted(STATUSES)}")
    roles = tuple(raw.get("roles") or ())
    if not roles or set(roles) - ROLES:
        raise ConfigurationError(f"{where}: roles must be a non-empty subset of {sorted(ROLES)}")
    if not str(raw["model_service"]).count(".") == 2:
        raise ConfigurationError(f"{where}: model_service must be catalog.schema.model")
    dims = raw.get("embedding_dimensions")
    if raw["task"] == "embeddings":
        if not isinstance(dims, int) or dims <= 0:
            raise ConfigurationError(f"{where}: embeddings need a positive embedding_dimensions")
        if set(roles) != {"embedding"}:
            raise ConfigurationError(f"{where}: an embeddings model has the role 'embedding' only")
    elif dims is not None or "embedding" in roles:
        raise ConfigurationError(f"{where}: chat models have no embedding role or dimensions")
    verified = raw.get("verified")
    if verified is not None:
        try:
            date.fromisoformat(str(verified))
        except ValueError:
            raise ConfigurationError(f"{where}: verified must be YYYY-MM-DD") from None
    return ModelEntry(
        key=str(raw["key"]),
        model_service=str(raw["model_service"]),
        task=raw["task"],
        status=raw["status"],
        roles=roles,
        family=raw.get("family"),
        provider=raw.get("provider"),
        embedding_dimensions=dims,
        verified=str(verified) if verified else None,
        notes=raw.get("notes"),
    )


def load_model_catalog(path: Path | None = None, workspace_file: Path | None = None) -> list[ModelEntry]:
    """The governed model list. The default catalog also takes this workspace's model routes from
    ``config/workspace.yaml`` (D-7); a catalog file given explicitly is read as it is unless a
    ``workspace_file`` is passed too. Placeholder routes are ignored."""
    use_workspace = path is None or workspace_file is not None
    path = Path(path) if path else CATALOG_FILE
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigurationError(f"Cannot read model catalog {path}") from exc
    entries = [_entry(raw, i) for i, raw in enumerate(data.get("models") or [])]
    if use_workspace:
        from .workspace_config import filled_model_routes, load_optional_workspace_config

        workspace = load_optional_workspace_config(workspace_file)
        routes = filled_model_routes(workspace) if workspace else {}
        entries = [replace(e, model_service=routes[e.key]) if e.key in routes else e for e in entries]
    keys = [e.key for e in entries]
    duplicates = sorted({k for k in keys if keys.count(k) > 1})
    if duplicates:
        raise ConfigurationError(f"Duplicate model keys in {path.name}: {duplicates}")
    if not entries:
        raise ConfigurationError(f"{path.name} lists no models")
    return entries


class ModelCatalogSync:
    """Builds and runs the type-2 merge of the YAML list into the catalog table."""

    def __init__(self, names: PlatformNames, logger: logging.Logger, dialect: Any = None):
        from .dialect import DatabricksDialect

        self._table = names.table("model_catalog")
        self._logger = logger
        self._dialect = dialect or DatabricksDialect()

    def _incoming(self, entries: list[ModelEntry]) -> str:
        lit = self._dialect.literal if self._dialect.name != "databricks" else literal
        rows = []
        for e in entries:
            rows.append(
                "("
                + ", ".join(
                    [
                        lit(e.key),
                        lit(e.model_service),
                        lit(e.task),
                        lit(e.family),
                        lit(e.provider),
                        lit(list(e.roles)),
                        lit(e.status),
                        f"CAST({lit(e.embedding_dimensions)} AS INT)",
                        f"CAST({lit(e.verified)} AS DATE)",
                        lit(e.notes),
                        lit(e.record_hash()),
                    ]
                )
                + ")"
            )
        return self._dialect.values(
            rows,
            "s(model_key, model_service, task, family, provider, roles, "
            "status, embedding_dimensions, verified_on, notes, record_hash)",
        )

    def statements(self, entries: list[ModelEntry]) -> list[str]:
        incoming = self._incoming(entries)
        if self._dialect.name != "databricks":
            return self._portable_statements(entries, incoming)
        keys = ", ".join(literal(e.key) for e in entries)
        return [
            # 1. close current rows whose attributes changed
            f"MERGE INTO {self._table} t USING ({incoming}) s "
            "ON t.model_key = s.model_key AND t.is_current "
            "WHEN MATCHED AND t.record_hash <> s.record_hash AND t.edited_by IS NULL THEN "
            "UPDATE SET is_current = false, valid_to = current_timestamp()",
            # 2. close keys removed from the YAML (kept as history)
            f"UPDATE {self._table} SET is_current = false, valid_to = current_timestamp() "
            f"WHERE is_current AND edited_by IS NULL AND model_key NOT IN ({keys})",
            # 3. open a row for new and changed keys
            f"INSERT INTO {self._table} (model_key, model_service, task, family, provider, roles, "
            "status, embedding_dimensions, verified_on, notes, record_hash, valid_from, valid_to, "
            f"is_current, synced_by) SELECT s.*, current_timestamp(), NULL, true, current_user() "
            f"FROM ({incoming}) s LEFT ANTI JOIN {self._table} t "
            "ON t.model_key = s.model_key AND t.is_current",
        ]

    def _portable_statements(self, entries: list[ModelEntry], incoming: str) -> list[str]:
        """The same three steps in ANSI SQL (UPDATE ... FROM, NOT EXISTS) for other dialects."""
        d = self._dialect
        keys = ", ".join(d.literal(e.key) for e in entries)
        return [
            f"UPDATE {self._table} t SET is_current = false, valid_to = {d.now()} FROM ({incoming}) s "
            "WHERE t.model_key = s.model_key AND t.is_current AND t.record_hash <> s.record_hash "
            "AND t.edited_by IS NULL",
            f"UPDATE {self._table} SET is_current = false, valid_to = {d.now()} "
            f"WHERE is_current AND edited_by IS NULL AND model_key NOT IN ({keys})",
            f"INSERT INTO {self._table} (model_key, model_service, task, family, provider, roles, "
            "status, embedding_dimensions, verified_on, notes, record_hash, valid_from, valid_to, "
            f"is_current, synced_by) SELECT s.*, {d.now()}, NULL, true, {d.current_user()} "
            f"FROM ({incoming}) s WHERE NOT EXISTS (SELECT 1 FROM {self._table} t "
            "WHERE t.model_key = s.model_key AND t.is_current)",
        ]

    def sync(self, engine: Any, entries: list[ModelEntry]) -> dict[str, int]:
        from sqlalchemy import text

        counts = {}
        with engine.connect() as connection:
            for label, statement in zip(("closed_changed", "closed_removed", "opened"), self.statements(entries)):
                result = connection.execute(text(statement.replace(":", "\\:")))
                counts[label] = max(int(getattr(result, "rowcount", 0) or 0), 0)
        self._logger.info(
            "model_catalog_synced",
            extra={
                "table": self._table,
                "models": len(entries),
                **counts,
                "kpi_name": "model_catalog_changes",
                "kpi_value": counts.get("opened", 0),
            },
        )
        return counts


def approved_models(entries: list[ModelEntry], role: str) -> list[ModelEntry]:
    return [e for e in entries if e.allows(role)]


def as_rows(entries: list[ModelEntry]) -> list[dict[str, Any]]:
    return [{**asdict(e), "roles": ",".join(e.roles)} for e in entries]
