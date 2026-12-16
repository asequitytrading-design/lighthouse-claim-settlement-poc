"""Per-workspace values in one file (``config/workspace.yaml``, spec-workspace-v2 D-7).

Everything that differs between workspaces (host, app, Lakebase, experiment, secret scope and key,
gateway URL, logical model -> route map, active implementation per service) lives there and nowhere
else. The shipped file holds placeholders (``<name>``); the developer replaces them, guided by
``lighthouse platform doctor``. The loader keeps the line of every value so the doctor can report
``file:line``. Secret *values* never appear here, only the scope and key names.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from ..exceptions import ConfigurationError
from ..model_names import current_model_name

# LIGHTHOUSE_WORKSPACE_FILE points at another file (scripts/lh_env.py writes one per docker environment,
# so switching to `local` never rewrites the tracked config/workspace.yaml of the client environment).
WORKSPACE_FILE = Path(os.environ.get("LIGHTHOUSE_WORKSPACE_FILE")
                      or Path(__file__).resolve().parents[3] / "config" / "workspace.yaml")

# (dotted path in the YAML file, attribute name on WorkspaceConfig)
_SCALAR_KEYS = (
    ("host", "host"),
    ("app_name", "app_name"),
    ("lakebase.project", "lakebase_project"),
    ("lakebase.branch", "lakebase_branch"),
    ("lakebase.database", "lakebase_database"),
    ("experiment", "experiment"),
    ("secrets.scope", "secret_scope"),
    ("secrets.key", "secret_key"),
    ("gateway.base_url", "gateway_base_url"),
)
_MAPPING_KEYS = ("model_routes", "services")
# Not needed when models are called straight at serving endpoints without a gateway (ADR-027): the key
# may be left out or set to "not-used". "services" may be empty. The doctor then skips its checks.
_OPTIONAL_SCALAR_KEYS = frozenset({"secrets.scope", "secrets.key", "gateway.base_url"})
_OPTIONAL_MAPPING_KEYS = frozenset({"services"})
NOT_USED = "not-used"


@dataclass(frozen=True)
class WorkspaceConfig:
    host: str
    app_name: str
    lakebase_project: str
    lakebase_branch: str
    lakebase_database: str
    experiment: str
    secret_scope: str
    secret_key: str
    gateway_base_url: str
    model_routes: dict[str, str]          # logical model name -> gateway route
    services: dict[str, str]              # service -> active implementation
    field_lines: dict[str, int] = field(default_factory=dict)   # attribute -> 1-based line
    source: str = ""

    @staticmethod
    def is_not_used(value: str) -> bool:
        """A value the workspace does not need (no gateway, no secret): left out or ``not-used``."""
        return str(value).strip().lower() in (NOT_USED, "n/a", "none")

    @staticmethod
    def is_placeholder(value: str) -> bool:
        """A shipped placeholder such as ``<workspace-host>``: the developer has not replaced it."""
        text = str(value).strip()
        return text.startswith("<") and text.endswith(">")


def filled_model_routes(config: WorkspaceConfig) -> dict[str, str]:
    """Logical model -> route for the entries the developer has filled in (placeholders dropped)."""
    return {k: v for k, v in config.model_routes.items() if not config.is_placeholder(v)}


# logical model -> `databricks.yml` variable that carries its route
BUNDLE_MODEL_VARIABLES = {"small": "small_model_service", "medium": "medium_model_service",
                          "judge": "judge_model_service"}
# the same routes as serving endpoint names for the direct profile (databricks-serving, ADR-027)
BUNDLE_SERVING_VARIABLES = {"small": "small_serving_endpoint", "medium": "medium_serving_endpoint",
                            "judge": "judge_serving_endpoint"}


def bundle_variables(config: WorkspaceConfig, catalog: str, warehouse_id: str = "") -> dict[str, str]:
    """Values for ``.databricks/bundle/<target>/variable-overrides.json``.

    A DAB cannot read arbitrary YAML, so the workspace file is turned into the bundle's variables
    here. Placeholders and empty values are left out so the bundle keeps its default for them.
    """
    variables = {"catalog": catalog}
    if warehouse_id:
        variables["warehouse_id"] = warehouse_id
    if not config.is_placeholder(config.lakebase_project):
        variables["lakebase_instance"] = config.lakebase_project
    if not config.is_placeholder(config.lakebase_database):
        variables["lakebase_database"] = config.lakebase_database
    routes = filled_model_routes(config)
    for mapping in (BUNDLE_MODEL_VARIABLES, BUNDLE_SERVING_VARIABLES):
        for logical, variable in mapping.items():
            if logical in routes:
                variables[variable] = routes[logical]
    return variables


def load_optional_workspace_config(path: Path | None = None) -> WorkspaceConfig | None:
    """The workspace file, or None when it does not exist (e.g. an installed wheel).

    A file that exists but is malformed still raises ``ConfigurationError``: a half-edited
    file must not silently fall back to defaults.
    """
    target = Path(path) if path else WORKSPACE_FILE
    return load_workspace_config(target) if target.is_file() else None


def load_workspace_config(path: Path | None = None) -> WorkspaceConfig:
    path = Path(path) if path else WORKSPACE_FILE
    if not path.is_file():
        raise ConfigurationError(f"Workspace config {path} not found; copy config/workspace.yaml and fill it in")
    text = path.read_text(encoding="utf-8")
    try:
        data = yaml.safe_load(text)
        root = yaml.compose(text)
    except yaml.YAMLError as exc:
        raise ConfigurationError(f"Workspace config {path} is not valid YAML ({type(exc).__name__})") from exc
    if not isinstance(data, dict) or root is None:
        raise ConfigurationError(f"Workspace config {path} must be a YAML mapping")

    values: dict[str, Any] = {}
    lines: dict[str, int] = {}
    for dotted, attribute in _SCALAR_KEYS:
        values[attribute] = _scalar(data, dotted, path, optional=dotted in _OPTIONAL_SCALAR_KEYS)
        lines[attribute] = _line_of(root, dotted)
    for key in _MAPPING_KEYS:
        section = data.get(key)
        if section is None and key in _OPTIONAL_MAPPING_KEYS:
            section = {}
        if not isinstance(section, dict) or (not section and key not in _OPTIONAL_MAPPING_KEYS):
            raise ConfigurationError(f"Workspace config {path}: key '{key}' must be a non-empty mapping")
        values[key] = {}
        for name, value in section.items():
            current = current_model_name(str(name)) if key == "model_routes" else str(name)
            values[key][current] = str(value)
            lines[f"{key}.{current}"] = _line_of(root, f"{key}.{name}")
    return WorkspaceConfig(**values, field_lines=lines, source=str(path))


def _scalar(data: dict, dotted: str, path: Path, optional: bool = False) -> str:
    node: Any = data
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            if optional:
                return NOT_USED
            raise ConfigurationError(f"Workspace config {path}: missing key '{dotted}'")
        node = node[part]
    if optional and (node is None or not str(node).strip()):
        return NOT_USED
    if node is None or isinstance(node, (dict, list)) or not str(node).strip():
        raise ConfigurationError(f"Workspace config {path}: key '{dotted}' needs a value")
    return str(node)


def _line_of(root: yaml.Node, dotted: str) -> int:
    node = root
    for part in dotted.split("."):
        for key_node, value_node in node.value:
            if key_node.value == part:
                node = value_node
                break
    return node.start_mark.line + 1
