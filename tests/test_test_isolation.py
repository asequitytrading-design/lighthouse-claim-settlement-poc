"""The test run is cut off from the developer's own accounts (X-102)."""

from __future__ import annotations

import os
from pathlib import Path


def test_no_test_can_sign_in_to_a_databricks_workspace():
    assert not Path(os.environ["DATABRICKS_CONFIG_FILE"]).exists()
    assert [n for n in os.environ if n.startswith("DATABRICKS_")] == ["DATABRICKS_CONFIG_FILE"]


def test_exporting_the_api_schema_signs_in_to_no_workspace(monkeypatch):
    import importlib.util
    import os
    from pathlib import Path

    spec = importlib.util.spec_from_file_location(
        "export_openapi_under_test", Path(__file__).resolve().parents[1] / "scripts" / "export_openapi.py"
    )
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    monkeypatch.setenv("DATABRICKS_HOST", "https://example.invalid")
    monkeypatch.setenv("DATABRICKS_CONFIG_FILE", "/somewhere/.databrickscfg")
    script.no_workspace()
    assert "DATABRICKS_HOST" not in os.environ and os.environ["DATABRICKS_CONFIG_FILE"] == os.devnull
