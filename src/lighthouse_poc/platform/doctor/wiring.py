"""Builds a ``DoctorRunner`` for the real workspace (SDK client, access check, code scan).

Shared by ``lighthouse platform doctor`` and the app's Doctor page so both check the same things
the same way. Nothing here runs a check: it only wires the parts together.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from ...config import PROJECT_ROOT, Profile
from ...exceptions import ConfigurationError
from ..access_check import AccessChecker
from ..model_catalog import load_model_catalog
from ..runtime import platform_names
from ..workspace_config import load_optional_workspace_config, load_workspace_config
from .code_scan import CodeScanner
from .probe import SdkWorkspaceProbe
from .runner import DoctorRunner

DEFAULT_APP = "lighthouse-demo-dev"
DEFAULT_LAKEBASE = "lighthouse-demo"


def build_doctor_runner(profile: Profile, logger: logging.Logger, *, catalog: str | None = None,
                        prefix: str | None = None, warehouse: str | None = None, app_name: str | None = None,
                        prompt_schema: str | None = None, workspace_file: Path | str | None = None,
                        databricks_profile: str | None = None, client: Any = None) -> DoctorRunner:
    """``client`` is a Databricks ``WorkspaceClient``; None signs in the standard SDK way (or with
    ``databricks_profile``; a profile is never picked automatically)."""
    names = platform_names(profile, catalog=catalog, prefix=prefix)
    try:
        workspace = load_optional_workspace_config(workspace_file)
    except ConfigurationError:
        workspace = None                      # the runner reports the broken file as a finding

    def filled(value: str | None) -> str | None:
        return value if workspace and value and not workspace.is_placeholder(value) else None

    if client is None:
        from databricks.sdk import WorkspaceClient
        client = WorkspaceClient(profile=databricks_profile) if databricks_profile else WorkspaceClient()
    platform = profile.platform
    services = [e.model_service for e in load_model_catalog() if e.status in ("approved", "candidate")]
    access = AccessChecker(
        client, names, logger, prompt_schema or f"{names.prefix}lighthouse",
        warehouse_id=warehouse or (platform.warehouse_id if platform else None),
        app_name=app_name or filled(workspace.app_name if workspace else None) or DEFAULT_APP,
        vector_search_endpoint=platform.vector_search_endpoint if platform else "lighthouse-vs",
        model_services=services,
        lakebase_project=filled(workspace.lakebase_project if workspace else None) or DEFAULT_LAKEBASE,
        experiment=profile.experiment, ops_store_kind=profile.ops_store.kind)
    scanner = CodeScanner(PROJECT_ROOT, allowlist=PROJECT_ROOT / "config" / "doctor_allowlist.yaml")
    return DoctorRunner(lambda: load_workspace_config(workspace_file), SdkWorkspaceProbe(client), access,
                        scanner, logger)
