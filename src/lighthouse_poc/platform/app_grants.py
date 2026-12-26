"""Unity Catalog grants for an application identity (the demo app's service principal).

Least privilege per schema (`lighthouse platform app grants --principal <application id>`):
  <prefix>ai_claims         USE SCHEMA, SELECT, EXECUTE   case data + the get_claim_case tool
  <prefix>ai_knowledge      USE SCHEMA, SELECT            knowledge chunks and the vector index
  <prefix>ai_observability  USE SCHEMA, SELECT, MODIFY    read usage/eval views, write call events
  <prefix>ai_marketplace    USE SCHEMA, SELECT            model catalog, prices, schema revision
  <prompt schema>           USE SCHEMA, EXECUTE           load the approved prompt (@champion)
With ``authoring=True`` (the demo app authors, ADR-020: register versions, review/publish,
evaluation datasets) the app also gets:
  <prompt schema>           + SELECT, MODIFY, CREATE TABLE, CREATE FUNCTION, MANAGE
                            (prompt versions, aliases and tags; UC evaluation datasets)
  <prefix>ai_marketplace    + MODIFY                      release_decision, eval_dataset_change rows
and CAN_EDIT on the MLflow experiment (runs, approval records, traces): see experiment_permission.
Re-runnable (GRANT is idempotent). The SQL warehouse and the Genie space are granted through the
app's resources (bundle), not here.
"""

from __future__ import annotations

import re

from ..exceptions import ConfigurationError
from ..prompt_index.changes import changing_experiment
from .naming import PlatformNames

_PRINCIPAL = re.compile(r"^[A-Za-z0-9@._-]+$")


def grant_statements(
    names: PlatformNames, principal: str, prompt_schema: str | None = None, authoring: bool = False
) -> list[str]:
    if not _PRINCIPAL.match(principal or ""):
        raise ConfigurationError(f"Invalid principal {principal!r}")
    if prompt_schema is not None and not re.match(r"^[A-Za-z0-9_]+$", prompt_schema):
        raise ConfigurationError(f"Invalid prompt schema {prompt_schema!r}")
    who = f"`{principal}`"
    statements = [f"GRANT USE CATALOG ON CATALOG {names.catalog} TO {who}"]
    for schema, privileges in (
        (names.claims, "USE SCHEMA, SELECT, EXECUTE"),
        (names.knowledge, "USE SCHEMA, SELECT"),
        (names.observability, "USE SCHEMA, SELECT, MODIFY"),
        (names.marketplace, "USE SCHEMA, SELECT, MODIFY" if authoring else "USE SCHEMA, SELECT"),
    ):
        statements.append(f"GRANT {privileges} ON SCHEMA {names.catalog}.{schema} TO {who}")
    if prompt_schema:
        privileges = (
            "USE SCHEMA, EXECUTE, SELECT, MODIFY, CREATE TABLE, CREATE FUNCTION, MANAGE"
            if authoring
            else "USE SCHEMA, EXECUTE"
        )
        statements.append(f"GRANT {privileges} ON SCHEMA {names.catalog}.{prompt_schema} TO {who}")
    return statements


def experiment_permission(workspace_client, experiment_name: str, principal: str) -> str:
    """CAN_EDIT on the MLflow experiment for the app's service principal (evaluation runs, approval
    records, traces written from the app). Idempotent; returns the experiment ID."""
    from databricks.sdk.service.ml import ExperimentAccessControlRequest, ExperimentPermissionLevel

    if not _PRINCIPAL.match(principal or ""):
        raise ConfigurationError(f"Invalid principal {principal!r}")
    try:
        experiment_id = workspace_client.experiments.get_by_name(experiment_name).experiment.experiment_id
    except Exception as exc:  # a fresh workspace: the app's experiment does not exist yet
        if type(exc).__name__ not in ("NotFound", "ResourceDoesNotExist"):
            raise
        with changing_experiment():
            experiment_id = workspace_client.experiments.create_experiment(experiment_name).experiment_id
    workspace_client.experiments.update_permissions(
        experiment_id,
        access_control_list=[
            ExperimentAccessControlRequest(
                service_principal_name=principal, permission_level=ExperimentPermissionLevel.CAN_EDIT
            )
        ],
    )
    return experiment_id
