"""Unit tests for config/workspace.yaml (D-7): the one file holding per-workspace values."""
from pathlib import Path

import pytest

from lighthouse_poc.exceptions import ConfigurationError
from lighthouse_poc.platform.workspace_config import (WorkspaceConfig, load_workspace_config)

VALID = """\
# per-workspace values
host: https://example.invalid
app_name: my-app
lakebase:
  project: my-project
  branch: main
  database: my-db
experiment: /Shared/my-experiment
secrets:
  scope: my-scope
  key: my-key
gateway:
  base_url: https://gateway.invalid/ai
model_routes:
  claims-small: route-small
services:
  vector_index: vector_search
"""


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "workspace.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def test_loads_placeholder_file():
    config = load_workspace_config()          # the shipped file: placeholders only
    assert isinstance(config, WorkspaceConfig)
    assert config.is_placeholder(config.host)
    assert config.is_placeholder(config.secret_key)
    assert config.model_routes


def test_loads_values(tmp_path):
    config = load_workspace_config(_write(tmp_path, VALID))
    assert config.host == "https://example.invalid"
    assert config.lakebase_database == "my-db"
    assert config.secret_scope == "my-scope"
    assert config.model_routes == {"claims-small": "route-small"}
    assert config.services == {"vector_index": "vector_search"}
    assert not config.is_placeholder(config.host)


def test_missing_file_raises_configuration_error(tmp_path):
    with pytest.raises(ConfigurationError, match="workspace"):
        load_workspace_config(tmp_path / "absent.yaml")


def test_bad_yaml_raises_configuration_error(tmp_path):
    with pytest.raises(ConfigurationError):
        load_workspace_config(_write(tmp_path, "host: [unclosed"))


def test_missing_key_names_the_key(tmp_path):
    text = VALID.replace("experiment: /Shared/my-experiment\n", "")
    with pytest.raises(ConfigurationError, match="experiment"):
        load_workspace_config(_write(tmp_path, text))


def test_is_placeholder_true_for_angle_bracket_values():
    config = load_workspace_config()
    assert config.is_placeholder("<workspace-host>")
    assert not config.is_placeholder("https://real.invalid")


def test_field_lines_point_at_the_yaml_line(tmp_path):
    config = load_workspace_config(_write(tmp_path, VALID))
    assert config.field_lines["host"] == 2
    assert config.field_lines["experiment"] == 8
    assert config.field_lines["secret_key"] == 11


# ---------------------------------------------------------------- profiles and catalog read the file
from lighthouse_poc.config import load_profile                                    # noqa: E402
from lighthouse_poc.platform.model_catalog import load_model_catalog              # noqa: E402

FILLED = VALID.replace("route-small", "system.ai.custom-small")


def test_workspace_file_overrides_experiment_and_model_routes(tmp_path):
    profile = load_profile("databricks", env={}, workspace_file=_write(tmp_path, FILLED))
    assert profile.experiment == "/Shared/my-experiment"
    assert profile.models["claims-small"].upstream_model == "system.ai.custom-small"
    assert profile.models["mock"].kind == "mock"          # aliases not in the file are untouched


def test_placeholder_workspace_values_leave_profile_unchanged():
    profile = load_profile("databricks", env={})          # shipped placeholder file
    assert profile.experiment == "/Shared/lighthouse-claim-settlement-poc"
    assert not str(profile.models["claims-small"].upstream_model).startswith("<")


def test_missing_workspace_file_is_ignored(tmp_path):
    profile = load_profile("databricks", env={}, workspace_file=tmp_path / "absent.yaml")
    assert profile.experiment == "/Shared/lighthouse-claim-settlement-poc"


def test_malformed_workspace_file_is_a_configuration_error(tmp_path):
    with pytest.raises(ConfigurationError, match="workspace"):
        load_profile("databricks", env={}, workspace_file=_write(tmp_path, "host: [unclosed"))


def test_local_profile_ignores_workspace_file(tmp_path):
    profile = load_profile("local", env={}, workspace_file=_write(tmp_path, FILLED))
    assert profile.experiment == "/lighthouse-claim-settlement-poc"


def test_model_catalog_uses_workspace_route_override(tmp_path):
    entries = {e.key: e for e in load_model_catalog(workspace_file=_write(tmp_path, FILLED))}
    assert entries["claims-small"].model_service == "system.ai.custom-small"
    assert entries["claims-medium"].model_service == "system.ai.qwen35-122b-a10b"   # not in the file


def test_default_model_catalog_is_unchanged_by_placeholders():
    entries = {e.key: e for e in load_model_catalog()}
    assert entries["claims-small"].model_service == "system.ai.gpt-oss-20b"


# ---------------------------------------------------------------- bundle variables
from lighthouse_poc.platform.workspace_config import bundle_variables             # noqa: E402

ROUTES = VALID.replace("  claims-small: route-small\n", "  claims-small: system.ai.s\n  claims-medium: system.ai.m\n"
                       "  claims-judge: system.ai.j\n")


def test_bundle_variables_maps_model_routes_and_lakebase(tmp_path):
    config = load_workspace_config(_write(tmp_path, ROUTES))
    assert bundle_variables(config, "main", "wh1") == {
        "catalog": "main", "warehouse_id": "wh1", "lakebase_instance": "my-project",
        "small_model_service": "system.ai.s", "medium_model_service": "system.ai.m",
        "judge_model_service": "system.ai.j"}


def test_bundle_variables_omit_placeholders_and_empty_warehouse():
    assert bundle_variables(load_workspace_config(), "main", "") == {"catalog": "main"}


def test_field_lines_include_model_routes_and_services(tmp_path):
    config = load_workspace_config(_write(tmp_path, VALID))
    assert config.field_lines["model_routes.claims-small"] == 15
    assert config.field_lines["services.vector_index"] == 17
