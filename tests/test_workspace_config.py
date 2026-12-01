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
