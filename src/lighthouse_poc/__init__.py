"""Lighthouse prompt/evaluation POC."""

import os

__version__ = "0.5.0"

# MLflow's traces hold prompt and answer text: they must never follow an OTLP address set for our logs (ADR-057).
# Set here so that every process that imports the platform has it, before MLflow reads it.
os.environ["MLFLOW_ENABLE_OTLP_EXPORTER"] = "false"
