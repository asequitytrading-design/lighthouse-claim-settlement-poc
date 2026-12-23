"""The test run is cut off from the developer's own accounts (X-102)."""

from __future__ import annotations

import os
from pathlib import Path


def test_no_test_can_sign_in_to_a_databricks_workspace():
    assert not Path(os.environ["DATABRICKS_CONFIG_FILE"]).exists()
    assert [n for n in os.environ if n.startswith("DATABRICKS_")] == ["DATABRICKS_CONFIG_FILE"]
