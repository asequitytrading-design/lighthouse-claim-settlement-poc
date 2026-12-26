"""Keep unit tests hermetic: no writes to a real MLflow server or the repo directory."""

import logging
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
# No test reaches a real gateway's Admin API (ADR-039).
os.environ["LIGHTHOUSE_GATEWAY_ADMIN"] = "none"
os.environ["LIGHTHOUSE_USAGE_SOURCE"] = "none"
os.environ["MLFLOW_TRACKING_URI"] = f"sqlite:///{_TMP}/mlflow.db"
# No test signs in to a real Databricks workspace (X-102): without this, the SDK reads the developer's own
# ~/.databrickscfg and DATABRICKS_* variables, and tests query the shared workspace.
for _name in [n for n in os.environ if n.startswith("DATABRICKS_")]:
    del os.environ[_name]
os.environ["DATABRICKS_CONFIG_FILE"] = f"{_TMP}/no-databrickscfg"  # never written
# Nor does MLflow's usage telemetry call out from a test run.
os.environ["MLFLOW_DISABLE_TELEMETRY"] = "true"

import mlflow  # noqa: E402
import pytest  # noqa: E402


@pytest.fixture(autouse=True, scope="session")
def _disable_tracing():
    mlflow.tracing.disable()
    yield
    mlflow.tracing.enable()


@pytest.fixture(autouse=True)
def _no_prompt_index():
    """The prompt index helper is process-wide (PF12): a test that installs one never leaks it into the next."""
    from lighthouse_poc.prompt_index import changes

    changes.install(None)
    yield
    changes.install(None)


@pytest.fixture(autouse=True)
def _no_real_gateway(monkeypatch):
    """A test that forgets to inject a client must fail here, never change the gateway on this computer (ADR-039):
    profiles loaded with ``env={}`` use the defaults, where the local gateway is switched on."""
    from lighthouse_poc.exceptions import GatewayAdminUnreachable
    from lighthouse_poc.platform.gateway_admin import KongGatewayAdmin

    real = KongGatewayAdmin._http

    def guarded(self):
        if self._client is None and (self._config.url or "").startswith(("http://localhost", "http://127.")):
            raise GatewayAdminUnreachable("tests never call a real gateway")
        return real(self)

    monkeypatch.setattr(KongGatewayAdmin, "_http", guarded)


@pytest.fixture(autouse=True)
def _stop_chat_workers():
    """Chat turns are jobs (Q11): a test that started a worker for them has it stopped afterwards."""
    yield
    from job_harness import stop_chat_workers

    stop_chat_workers()


# ---- logging (X-113): written at once in tests, and no field a test logs may be left out of its line
os.environ["LIGHTHOUSE_LOG_SYNC"] = "1"


@pytest.fixture(autouse=True)
def _every_logged_field_is_known():
    from lighthouse_poc import logging_config

    unknown: set[str] = set()

    class Watch(logging.Handler):
        def emit(self, record):
            if record.name.startswith("lighthouse"):
                unknown.update(logging_config.unknown_fields(record))

    watch = Watch()
    loggers = [logging.getLogger("lighthouse_poc"), logging.getLogger("lighthouse")]
    # A test that runs the command line or the app sets the level; left at CRITICAL, later tests saw no lines.
    levels = [(logger.level, logger.propagate) for logger in loggers]
    for logger in loggers:
        logger.addHandler(watch)
    yield
    for logger, (level, propagate) in zip(loggers, levels, strict=True):
        logger.removeHandler(watch)
        logger.setLevel(level)
        logger.propagate = propagate
    assert not unknown, f"log fields missing from logging_config.FIELDS: {sorted(unknown)}"
