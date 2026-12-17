"""Keep unit tests hermetic: no writes to a real MLflow server or the repo directory."""
import os
import tempfile
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="lighthouse-tests-")
# The tests cover the upstream (Unity Gateway) migration SQL; the empty-view variant is in test_environments.py.
os.environ.setdefault("LIGHTHOUSE_GATEWAY_USAGE_SOURCE", "system_table")
# Tests must not depend on the environment rendered into config/workspace.yaml (dev, local ...): they read
# the shipped placeholder file unless a test passes its own.
os.environ["LIGHTHOUSE_WORKSPACE_FILE"] = str(Path(__file__).parent / "fixtures" / "workspace.placeholder.yaml")
# Display names of this computer (.env, X-33) never reach a test.
os.environ["LIGHTHOUSE_DEV_NAMES"] = ""
os.environ["MLFLOW_TRACKING_URI"] = f"sqlite:///{_TMP}/mlflow.db"

import mlflow  # noqa: E402
import pytest  # noqa: E402


@pytest.fixture(autouse=True, scope="session")
def _disable_tracing():
    mlflow.tracing.disable()
    yield
    mlflow.tracing.enable()
