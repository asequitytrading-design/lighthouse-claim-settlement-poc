"""Notebook 07 (workspace doctor) runs end to end against a fake workspace and covers every check."""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from lighthouse_poc.platform.access_check import AccessChecker
from lighthouse_poc.platform.doctor.checks import default_checks

ROOT = Path(__file__).resolve().parents[1]
NOTEBOOK = ROOT / "notebooks" / "07_workspace_doctor.py"
SEPARATOR = "\n\n# COMMAND ----------\n\n"


def _cells():
    return NOTEBOOK.read_text(encoding="utf-8").split(SEPARATOR)


def test_notebook_is_a_databricks_source_file_that_compiles():
    text = NOTEBOOK.read_text(encoding="utf-8")
    assert text.startswith("# Databricks notebook source\n")
    compile(text, str(NOTEBOOK), "exec")


def test_every_access_area_and_every_config_check_has_its_own_cell():
    code = [c for c in _cells() if not c.lstrip().startswith(("# MAGIC", "# Databricks notebook source\n# MAGIC"))]
    text = "\n\n".join(code)
    for area in AccessChecker.CHECKS:
        assert f'runner.run_access("{area}")' in text, area
    for check in default_checks():
        assert f'c.item == "{check.item}"' in text, check.item


def test_notebook_names_where_each_setting_is_changed():
    text = NOTEBOOK.read_text(encoding="utf-8")
    for needle in (
        "config/workspace.yaml",
        "config/model_catalog.yaml",
        "config/profiles/databricks.yaml",
        "doctor_allowlist.yaml",
        "Ask your administrator",
        "never read",
    ):
        assert needle in text.replace("ASK YOUR ADMINISTRATOR", "Ask your administrator"), needle


def test_notebook_runs_end_to_end_against_a_fake_workspace(tmp_path, monkeypatch):
    fake = SimpleNamespace(
        config=SimpleNamespace(host="https://adb-1.azuredatabricks.net"),
        current_user=SimpleNamespace(me=lambda: SimpleNamespace(user_name="name@corp.com")),
    )
    import databricks.sdk

    monkeypatch.setattr(databricks.sdk, "WorkspaceClient", lambda *a, **k: fake)
    monkeypatch.setattr(sys, "path", list(sys.path))  # the notebook inserts its src/ path
    (tmp_path / "notebooks").mkdir()
    monkeypatch.chdir(tmp_path / "notebooks")  # notebooks run with cwd = their folder
    # the notebook sets DATABRICKS_HOST when it is unset: monkeypatch puts the variable back afterwards
    monkeypatch.setenv("DATABRICKS_HOST", fake.config.host)

    widgets = {}
    shown = []
    dbutils = SimpleNamespace(
        widgets=SimpleNamespace(
            text=lambda n, d: widgets.__setitem__(n, d),
            dropdown=lambda n, d, c: widgets.__setitem__(n, d),
            get=lambda n: widgets[n],
        ),
        library=SimpleNamespace(restartPython=lambda: None),
    )
    namespace = {"dbutils": dbutils, "displayHTML": shown.append, "display": lambda df: None, "__name__": "__main__"}
    for cell in _cells():
        body = cell.replace("# Databricks notebook source\n", "", 1)
        if not body.lstrip().startswith("# MAGIC"):
            exec(compile(body, "notebook07", "exec"), namespace)

    page = "\n".join(shown)
    assert "Checked as name@…" in page and "name@corp.com" not in page  # e-mail shortened, never in full
    assert "workspace.yaml" in page and "missing" in page
    view = namespace["view"]
    assert view["available"] and view["counts"]["MISSING"] > 0 and view["ok"] is False
    assert namespace["not_run"] == []  # every cell stored its section
    assert (tmp_path / "doctor-out" / "doctor-report.md").is_file()
    assert (tmp_path / "doctor-out" / "workspace.suggested.yaml").is_file()
    assert "name@corp.com" not in (tmp_path / "doctor-out" / "doctor-report.md").read_text(encoding="utf-8")


def test_stop_when_missing_fails_the_last_cell(tmp_path, monkeypatch):
    fake = SimpleNamespace(
        config=SimpleNamespace(host="https://adb-1.azuredatabricks.net"),
        current_user=SimpleNamespace(me=lambda: SimpleNamespace(user_name="name@corp.com")),
    )
    import databricks.sdk

    monkeypatch.setattr(databricks.sdk, "WorkspaceClient", lambda *a, **k: fake)
    monkeypatch.setattr(sys, "path", list(sys.path))
    (tmp_path / "notebooks").mkdir()
    monkeypatch.chdir(tmp_path / "notebooks")
    # the notebook sets DATABRICKS_HOST when it is unset: monkeypatch puts the variable back afterwards
    monkeypatch.setenv("DATABRICKS_HOST", fake.config.host)
    widgets = {}
    dbutils = SimpleNamespace(
        widgets=SimpleNamespace(
            text=lambda n, d: widgets.__setitem__(n, d),
            dropdown=lambda n, d, c: widgets.__setitem__(n, "true" if n == "stop_when_missing" else d),
            get=lambda n: widgets[n],
        ),
        library=SimpleNamespace(restartPython=lambda: None),
    )
    namespace = {"dbutils": dbutils, "displayHTML": lambda h: None, "display": lambda df: None, "__name__": "__main__"}
    with pytest.raises(RuntimeError, match="MISSING"):
        for cell in _cells():
            body = cell.replace("# Databricks notebook source\n", "", 1)
            if not body.lstrip().startswith("# MAGIC"):
                exec(compile(body, "notebook07", "exec"), namespace)
