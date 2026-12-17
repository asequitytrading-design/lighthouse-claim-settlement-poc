"""Model aliases (ADR-040): the table <mkt>.model_alias (SCD2, revision 0027) kept in step with config/model_aliases.yaml.

An alias is a stable name for a model of config/model_catalog.yaml; agents, the Playground, evaluations and settings
may use it, and ``Profile.model`` resolves it at run time (``config.register_model_resolver``). Only the alias, a
display name and a description are set here; role, status, route and prices stay with the catalog and rate card.

Edits on the Model catalog page write the table (a new SCD2 version, who and when) and then the YAML file; an edit
of the file is applied to the table by ``sync_from_file`` (``lighthouse platform models sync``). The newest change is
in both places. A deployed app cannot write the file: the table still changes and ``export`` writes the file later.
"""
from __future__ import annotations

import logging
import re
import time
from pathlib import Path
from typing import Any, Callable, Iterable

import yaml

from ..config import PROJECT_ROOT
from ..exceptions import ConfigurationError, LighthouseError
from .scd2 import Scd2Change, change_time, new_row

TABLE = "model_alias"
ALIAS_FILE = PROJECT_ROOT / "config" / "model_aliases.yaml"
FIELDS = ("alias", "display_name", "description")
META = ("updated_by", "updated_at")          # written to the file so it shows who last changed each model (read on sync)
COLUMNS = ["model_key", "alias", "display_name", "description", "created_by", "created_at", "updated_by", "updated_at",
           "is_active", "retired_at", "retired_by", "valid_from", "valid_to", "is_current"]
LIMITS = {"alias": 60, "display_name": 120, "description": 1000}
DEFAULT_PATTERN = r"^[a-z][a-z0-9_]{2,59}$"
SYNC_ACTOR = "config sync"


class AliasInvalid(LighthouseError):
    """The edit has errors; ``fields`` maps each field to what is wrong with it."""

    def __init__(self, fields: dict[str, str]):
        super().__init__("; ".join(f"{k}: {v}" for k, v in fields.items()))
        self.fields = fields


# ------------------------------------------------------------------ the YAML file
def load_alias_file(path: Path | None = None) -> tuple[str, dict[str, dict[str, str | None]]]:
    """(alias pattern, model key -> {alias, display_name, description}) of config/model_aliases.yaml."""
    path = Path(path) if path else ALIAS_FILE
    if not path.exists():
        return DEFAULT_PATTERN, {}
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigurationError(f"Cannot read {path.name}") from exc
    pattern = str((data.get("rules") or {}).get("pattern") or DEFAULT_PATTERN)
    try:
        re.compile(pattern)
    except re.error as exc:
        raise ConfigurationError(f"{path.name}: rules.pattern is not a valid pattern") from exc
    raw = data.get("aliases") or {}
    if not isinstance(raw, dict):
        raise ConfigurationError(f"{path.name}: aliases must be a mapping of model key -> fields")
    entries = {}
    for key, fields in raw.items():
        if not isinstance(fields, dict) or set(fields) - set(FIELDS) - set(META):
            raise ConfigurationError(f"{path.name}: aliases.{key} may only set {list(FIELDS) + list(META)}")
        entries[str(key)] = {f: (str(fields[f]).strip() or None) if fields.get(f) is not None else None
                             for f in (*FIELDS, *META)}
    return pattern, entries


def write_changed_by(path: Path | None = None) -> bool:
    """rules.write_changed_by: write who last changed a model (an e-mail) into the file? Off by default: the file is
    committed to the repository, which must hold no e-mails (CLAUDE.md); the table always keeps it."""
    path = Path(path) if path else ALIAS_FILE
    if not path.exists():
        return False
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigurationError(f"Cannot read {path.name}") from exc
    return bool((data.get("rules") or {}).get("write_changed_by", False))


def write_alias_file(entries: dict[str, dict[str, Any]], path: Path | None = None, include_meta: bool = False) -> None:
    """Rewrite the ``aliases:`` section; the header and rules above it stay as they are. ``include_meta`` adds
    updated_by and updated_at to each entry."""
    path = Path(path) if path else ALIAS_FILE
    text = path.read_text(encoding="utf-8") if path.exists() else "rules:\n  pattern: \"" + DEFAULT_PATTERN + "\"\n\n"
    head = re.split(r"(?m)^aliases:.*$", text, maxsplit=1)[0].rstrip() + "\n\n"
    columns = (*FIELDS, *META) if include_meta else FIELDS
    kept = {k: {f: str(v[f]) for f in columns if v.get(f)}
            for k, v in sorted(entries.items()) if any(v.get(f) for f in FIELDS)}
    body = "aliases: {}\n" if not kept else "aliases:\n" + "".join(
        f"  {k}:\n" + "".join(f"    {f}: {yaml.safe_dump(v, default_flow_style=True, width=1000).strip().removesuffix('...').strip()}\n"
                              for f, v in fields.items())
        for k, fields in kept.items())
    path.write_text(head + body, encoding="utf-8")


# ------------------------------------------------------------------ the table
class ModelAliasStore:
    """Reads and writes <mkt>.model_alias through the platform's named queries and dialect."""

    def __init__(self, query: Callable[[str], list[dict]], execute_all: Callable[[list[str]], Any], queries,
                 logger: logging.Logger, ttl: float = 30.0, path: Path | None = None,
                 clock: Callable[[], Any] = change_time):
        self._query, self._execute_all, self._queries, self.logger = query, execute_all, queries, logger
        self._ttl, self._path, self._clock = ttl, path, clock
        self._cached: tuple[float, dict[str, dict]] | None = None

    @property
    def _table(self) -> str:
        return f"{self._queries.mkt}.{TABLE}"

    def forget(self) -> None:
        self._cached = None

    def current(self) -> dict[str, dict]:
        """model key -> its current row (alias, display name, description, who and when)."""
        if self._cached is None or time.monotonic() - self._cached[0] > self._ttl:
            rows = self._query(self._queries.model_aliases_current())
            self._cached = (time.monotonic(), {r["model_key"]: r for r in rows})
        return self._cached[1]

    def resolve(self, name: str | None) -> str | None:
        """The model key an alias stands for, else None."""
        if not name:
            return None
        return next((key for key, row in self.current().items() if row.get("alias") == name and row.get("is_active", True)), None)

    def history(self, model_key: str) -> list[dict]:
        return self._query(self._queries.model_alias_history(model_key))

    def validate(self, model_key: str, values: dict[str, Any], known_keys: Iterable[str]) -> dict[str, str | None]:
        pattern, _ = load_alias_file(self._path)
        keys = set(known_keys)
        errors: dict[str, str] = {}
        if model_key not in keys:
            raise AliasInvalid({"model_key": f"{model_key} is not in config/model_catalog.yaml"})
        clean = {}
        for field in FIELDS:
            value = values.get(field)
            value = None if value is None else str(value).strip() or None
            if value is not None and (len(value) > LIMITS[field] or any(ord(c) < 32 and c not in "\n\t" for c in value)):
                errors[field] = f"at most {LIMITS[field]} characters, no control characters"
            clean[field] = value
        alias = clean["alias"]
        if alias is not None:
            if not re.fullmatch(pattern, alias):
                errors["alias"] = f"must match {pattern} (config/model_aliases.yaml)"
            elif alias in keys:
                errors["alias"] = "is the key of a model; choose another name"
            else:
                taken = next((k for k, r in self.current().items() if r.get("alias") == alias and k != model_key), None)
                if taken:
                    errors["alias"] = f"is already the alias of {taken}"
        if errors:
            raise AliasInvalid(errors)
        return clean

    def statements(self, model_key: str, clean: dict[str, str | None], actor: str | None) -> list[str]:
        """A new SCD2 version of the model's row, or its first row; nothing when the values are the same."""
        at, lit, who = self._clock(), self._queries.dialect.literal, (actor or "")[:200] or "lighthouse-app"
        row = self.current().get(model_key)
        if row is None:
            values = {"model_key": model_key, **clean, "created_by": who, "created_at": at, "updated_by": who,
                      "updated_at": at, **new_row(at, "active")}
            return [f"INSERT INTO {self._table} ({', '.join(values)}) VALUES ({', '.join(lit(v) for v in values.values())})"]
        if all((row.get(f) or None) == clean[f] for f in FIELDS):
            return []
        change = Scd2Change(self._table, {"model_key": model_key}, COLUMNS, lit)
        return change.statements({**clean, "updated_by": who, "updated_at": at}, at)

    def set(self, model_key: str, values: dict[str, Any], actor: str | None, known_keys: Iterable[str],
            write_file: bool = True) -> tuple[dict | None, str]:
        """Save an edit: the table first, then the YAML file. Returns (current row, "written" | "unchanged" |
        "not written: <reason>" for the file)."""
        clean = self.validate(model_key, values, known_keys)
        statements = self.statements(model_key, clean, actor)
        if statements:
            self._execute_all(statements)
            self.forget()
            self.logger.info("model_alias_saved", extra={"model_key": model_key, "kpi_name": "model_alias_edits", "kpi_value": 1})
        file_status = self.export() if write_file and statements else "unchanged"
        return self.current().get(model_key), file_status

    def export(self, path: Path | None = None) -> str:
        """Write config/model_aliases.yaml from the table (every current alias, display name, description)."""
        try:
            target = path or self._path
            write_alias_file({k: {f: r.get(f) for f in (*FIELDS, *META)} for k, r in self.current().items()},
                             target, include_meta=write_changed_by(target))
        except OSError as exc:                        # a deployed app: the file is read-only there
            self.logger.warning("model_alias_file_not_written", extra={"error_type": type(exc).__name__})
            return f"not written: {type(exc).__name__}"
        return "written"

    def sync_from_file(self, known_keys: Iterable[str], actor: str = SYNC_ACTOR) -> dict[str, int]:
        """Apply config/model_aliases.yaml to the table: changed entries get a new version; a model the file no
        longer lists loses its alias (a new version, so the history keeps the old one). Unknown keys are reported."""
        _, entries = load_alias_file(self._path)
        keys = set(known_keys)
        counts = {"changed": 0, "unchanged": 0, "unknown": 0, "cleared": 0}
        statements: list[str] = []
        for key, fields in entries.items():
            if key not in keys:
                counts["unknown"] += 1
                self.logger.warning("model_alias_unknown_model", extra={"model_key": key})
                continue
            row, named = self.current().get(key), fields.get("updated_by")
            # a name in the file counts when it is new to this table (a change made in another copy of the app, or a
            # first row); an unchanged name beside changed values is a hand edit of the file: "config sync"
            who = named if named and (row is None or named != row.get("updated_by")) else actor
            part = self.statements(key, self.validate(key, fields, keys), who)
            counts["changed" if part else "unchanged"] += 1
            statements += part
        for key, row in self.current().items():
            if key not in entries and any(row.get(f) for f in FIELDS):
                statements += self.statements(key, dict.fromkeys(FIELDS), actor)
                counts["cleared"] += 1
        if statements:
            self._execute_all(statements)
            self.forget()
        self.logger.info("model_aliases_synced", extra=counts)
        return counts


def store_for_profile(profile, logger: logging.Logger) -> ModelAliasStore | None:
    """The store on a profile's platform tables, for the CLI and notebooks (None without platform tables)."""
    if profile.platform is None:
        return None
    from .queries import queries_for
    from .runtime import platform_sql
    query, execute = platform_sql(profile, logger)
    return ModelAliasStore(query, lambda statements: [execute(sql) for sql in statements], queries_for(profile), logger)


def register_for_profile(profile, logger: logging.Logger) -> None:
    """Let ``Profile.model`` resolve aliases from the table (read on first use; unreadable: names stay as they are)."""
    from ..config import register_model_resolver
    holder: list = []

    def resolve(name: str) -> str | None:
        if not holder:
            holder.append(store_for_profile(profile, logger))
        return holder[0].resolve(name) if holder[0] is not None else None
    register_model_resolver(resolve)
