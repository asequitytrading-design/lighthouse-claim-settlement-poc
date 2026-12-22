"""scripts/setup_local.py (X-15): the parts that run without Docker: local secrets in .env, and the
schema-behind check the app runs at start."""

from __future__ import annotations

import importlib.util
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "setup_local.py"


@pytest.fixture
def setup(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("setup_local", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "ROOT", tmp_path)
    (tmp_path / ".env.example").write_text(
        "LIGHTHOUSE_PROFILE=local\nKONG_API_KEY=\nKONG_PG_PASSWORD=\nMLFLOW_CRYPTO_KEK_PASSPHRASE=\n", encoding="utf-8"
    )
    return module


def test_env_is_created_and_empty_secrets_are_generated(setup, tmp_path, capsys):
    values = setup.ensure_env_file(check=False)
    assert len(values["KONG_API_KEY"]) == 48 and len(values["MLFLOW_CRYPTO_KEK_PASSPHRASE"]) == 64
    assert len(values["LIGHTHOUSE_SESSION_SECRET"]) == 64  # appended: not in this .env.example
    assert values["KONG_PG_PASSWORD"] == ""  # left to the compose default (kong-db volume)
    assert values["LIGHTHOUSE_PROFILE"] == "local"
    printed = capsys.readouterr().out
    assert values["KONG_API_KEY"] not in printed and "not shown" in printed


def test_existing_values_are_never_replaced(setup, tmp_path):
    (tmp_path / ".env").write_text("KONG_API_KEY=mine\nMLFLOW_CRYPTO_KEK_PASSPHRASE=kept\n", encoding="utf-8")
    values = setup.ensure_env_file(check=False)
    assert values["KONG_API_KEY"] == "mine" and values["MLFLOW_CRYPTO_KEK_PASSPHRASE"] == "kept"
    assert values["LIGHTHOUSE_SESSION_SECRET"]
    assert setup.ensure_env_file(check=False) == values  # a second run changes nothing


def test_check_mode_reports_missing_secrets_and_writes_nothing(setup, tmp_path):
    (tmp_path / ".env").write_text("KONG_API_KEY=mine\n", encoding="utf-8")
    setup.ensure_env_file(check=True)
    assert setup.EARLY_FAILURES == [
        "MLFLOW_CRYPTO_KEK_PASSPHRASE",
        "LIGHTHOUSE_SESSION_SECRET",
        "LIGHTHOUSE_SECRETS_KEY",
    ]
    assert (tmp_path / ".env").read_text(encoding="utf-8") == "KONG_API_KEY=mine\n"


def test_check_mode_without_env_stops_with_the_command(setup):
    with pytest.raises(setup.SetupFailed, match="setup_local.py"):
        setup.ensure_env_file(check=True)


def test_child_env_never_carries_databricks_settings(setup, monkeypatch):
    monkeypatch.setenv("DATABRICKS_HOST", "https://example.invalid")
    env = setup.child_env({"KONG_API_KEY": "k"})
    assert "DATABRICKS_HOST" not in env and env["LIGHTHOUSE_PROFILE"] == "local-postgres"
    assert env["KONG_API_KEY"] == "k"


def test_schema_gap_only_looks_at_postgres():
    from lighthouse_poc.platform.runtime import schema_gap

    log = logging.getLogger("test")
    assert schema_gap(SimpleNamespace(platform=None), log) is None
    assert schema_gap(SimpleNamespace(platform=SimpleNamespace(dialect="databricks")), log) is None


@pytest.mark.parametrize(
    ("output", "expected"),
    [("v24.21.0\n", (24, 21)), ("v22.6.0", (22, 6)), ("v20.11.1", (20, 11)), ("", None), ("node: bad", None)],
)
def test_node_version_is_read_from_node_dash_dash_version(setup, output, expected):
    assert setup.node_version(output) == expected


def test_node_older_than_the_ui_tests_need_stops_setup(setup, monkeypatch):
    """PF2: `npm test` runs TypeScript with --experimental-strip-types, which Node 22.6 brought."""
    monkeypatch.setattr(setup.shutil, "which", lambda tool: f"/usr/bin/{tool}")
    monkeypatch.setattr(setup, "node_version", lambda: (20, 11))
    with pytest.raises(setup.SetupFailed, match=r"Node 22\.6 or newer.*this is 20\.11"):
        setup.stage_one(SimpleNamespace(check=True))
    assert setup.NODE_MIN == (22, 6)
