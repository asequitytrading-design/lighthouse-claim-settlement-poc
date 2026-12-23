"""Access check before a workspace setup (ADR-024): what the setup needs, what is missing, what to ask.

Run first in notebook 00 (or ``lighthouse platform access-check``). Every check is a cheap read
(metadata APIs and one ``SELECT 1``); nothing is created. Each result is

  OK       the permission or feature is there
  MISSING  the setup will fail at this point: ``ask`` is the request for the workspace admin
  UNKNOWN  cannot be verified before the step runs (e.g. creating an app); ``ask`` says what the
           step needs in case it fails

so a delivery team can send one list to the client's administrators instead of finding gaps one
notebook cell at a time. Feature names follow the Databricks UI; vendor calls stay in this module
(Identity / Hosting ports, docs/portability.md).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Callable, Iterable

from .naming import PlatformNames

OK, MISSING, UNKNOWN = "OK", "MISSING", "UNKNOWN"
_CATALOG_NEEDS = {"USE_CATALOG", "CREATE_SCHEMA"}
_SCHEMA_NEEDS = {"USE_SCHEMA", "CREATE_TABLE", "MODIFY", "SELECT", "CREATE_FUNCTION"}


@dataclass(frozen=True)
class AccessResult:
    area: str
    status: str
    detail: str
    ask: str = ""


def _kind(exc: Exception) -> str:
    """denied | missing | limit | other, from SDK error classes or messages."""
    name = type(exc).__name__
    text = str(exc).lower()
    if "daily limit" in text or "free daily" in text:
        return "limit"
    if name in ("PermissionDenied", "Unauthenticated") or "permission" in text or "not authorized" in text:
        return "denied"
    if name in ("NotFound", "ResourceDoesNotExist") or "not found" in text or "does not exist" in text:
        return "missing"
    if name in ("NotImplemented",) or "not enabled" in text or "feature" in text and "disabled" in text:
        return "missing"
    return "other"


class AccessChecker:
    def __init__(
        self,
        client: Any,
        names: PlatformNames,
        logger: logging.Logger,
        prompt_schema: str,
        warehouse_id: str | None = None,
        app_name: str | None = None,
        vector_search_endpoint: str = "lighthouse-vs",
        model_services: Iterable[str] = (),
        lakebase_project: str | None = "lighthouse-demo",
        experiment: str | None = None,
        ops_store_kind: str = "none",
    ):
        self.w, self.names, self.logger = client, names, logger
        self.prompt_schema, self.warehouse_id, self.app_name = prompt_schema, warehouse_id, app_name
        self.endpoint, self.models = vector_search_endpoint, list(model_services)
        self.lakebase_project, self.experiment = lakebase_project, experiment
        self.ops_store_kind = ops_store_kind  # the Lakebase database line only when background jobs use Lakebase
        self.user = ""

    # The checks, in the order ``run`` performs them. ``identity`` first: it sets ``self.user``, which
    # the catalog and schema checks need. Notebook 07 runs them one per cell with ``run_only``.
    CHECKS = (
        "identity",
        "catalog",
        "schemas",
        "warehouse",
        "models_access",
        "vector_search",
        "genie",
        "managed_mcp",
        "apps",
        "lakebase",
        "experiments",
    )

    def run(self) -> list[AccessResult]:
        results = self.run_only(*self.CHECKS)
        missing = sum(1 for r in results if r.status == MISSING)
        self.logger.info("access_check_completed", extra={"kpi_name": "access_check_missing", "kpi_value": missing})
        return results

    def run_only(self, *names: str) -> list[AccessResult]:
        """Run the named checks (see ``CHECKS``) in the order given; a check that breaks becomes UNKNOWN."""
        unknown = [n for n in names if n not in self.CHECKS]
        if unknown:
            raise ValueError(f"Unknown access check(s) {unknown}; choose from {list(self.CHECKS)}")
        results: list[AccessResult] = []
        for name in names:
            try:
                results += getattr(self, name)()
            except Exception as exc:  # a check that breaks never hides the others
                self.logger.warning("access_check_error", extra={"check": name, "error_type": type(exc).__name__})
                results.append(AccessResult(name, UNKNOWN, f"check failed ({type(exc).__name__})"))
        return results

    # ---------------------------------------------------------------- checks
    def identity(self) -> list[AccessResult]:
        me = self.w.current_user.me()
        self.user = me.user_name
        return [AccessResult("identity", OK, f"signed in as {self.user.split('@')[0]}@…")]

    def catalog(self) -> list[AccessResult]:
        name = self.names.catalog
        try:
            info = self.w.catalogs.get(name)
        except Exception as exc:
            return [
                AccessResult(
                    "catalog",
                    MISSING,
                    f"catalog {name} not visible ({type(exc).__name__})",
                    f"Use an existing catalog: grant USE CATALOG and CREATE SCHEMA on `{name}` to "
                    f"{self.user or 'the setup user'}, or tell us which existing catalog to use "
                    "(the setup never creates a catalog)",
                )
            ]
        have = self._privileges("catalog", name)
        if getattr(info, "owner", None) == self.user or "ALL_PRIVILEGES" in have or _CATALOG_NEEDS <= have:
            return [AccessResult("catalog", OK, f"{name}: can create schemas")]
        need = sorted(_CATALOG_NEEDS - have)
        return [
            AccessResult(
                "catalog",
                MISSING,
                f"{name}: missing {', '.join(need)}",
                f"GRANT {', '.join(p.replace('_', ' ') for p in need)} ON CATALOG {name} TO `{self.user}`",
            )
        ]

    def schemas(self) -> list[AccessResult]:
        out = []
        for schema in (*self.names.schemas, self.prompt_schema):
            full = f"{self.names.catalog}.{schema}"
            try:
                info = self.w.schemas.get(full)
            except Exception as exc:
                if _kind(exc) == "missing":
                    continue  # created by the setup (catalog check covers it)
                out.append(
                    AccessResult(
                        f"schema {schema}",
                        UNKNOWN,
                        f"not readable ({type(exc).__name__})",
                        f"USE SCHEMA, CREATE TABLE, MODIFY, SELECT, CREATE FUNCTION on {full}",
                    )
                )
                continue
            have = self._privileges("schema", full)
            if getattr(info, "owner", None) == self.user or "ALL_PRIVILEGES" in have or _SCHEMA_NEEDS <= have:
                out.append(AccessResult(f"schema {schema}", OK, "exists; you can write to it"))
            else:
                need = sorted(_SCHEMA_NEEDS - have)
                out.append(
                    AccessResult(
                        f"schema {schema}",
                        MISSING,
                        f"exists, owned by someone else; missing {', '.join(need)}",
                        f"GRANT {', '.join(p.replace('_', ' ') for p in need)} ON SCHEMA {full} "
                        f"TO `{self.user}` (or drop it so the setup recreates it)",
                    )
                )
        return out or [AccessResult("schemas", OK, "none yet; the setup creates them")]

    def warehouse(self) -> list[AccessResult]:
        warehouses = list(self.w.warehouses.list())
        if self.warehouse_id:
            warehouses = [w for w in warehouses if w.id == self.warehouse_id]
        if not warehouses:
            return [
                AccessResult(
                    "sql warehouse",
                    MISSING,
                    "no SQL warehouse visible",
                    "Create a serverless SQL warehouse (2X-Small is enough) and grant CAN USE",
                )
            ]
        chosen = warehouses[0]
        try:
            response = self.w.statement_execution.execute_statement("SELECT 1", chosen.id, wait_timeout="30s")
            state = str(getattr(getattr(response, "status", None), "state", "")).rsplit(".", 1)[-1]
            error = getattr(getattr(response, "status", None), "error", None)
        except Exception as exc:
            state, error = "FAILED", exc
        if state == "SUCCEEDED":
            return [AccessResult("sql warehouse", OK, f"{chosen.name}: SELECT 1 ran")]
        kind = _kind(Exception(str(getattr(error, "message", error))))
        if kind == "limit":
            return [
                AccessResult(
                    "sql warehouse",
                    UNKNOWN,
                    f"{chosen.name}: compute limit reached",
                    "Wait until the workspace compute limit resets",
                )
            ]
        if state in ("PENDING", "RUNNING"):
            return [AccessResult("sql warehouse", UNKNOWN, f"{chosen.name}: still starting; re-run the check")]
        return [
            AccessResult(
                "sql warehouse",
                MISSING,
                f"{chosen.name}: query failed ({kind})",
                f"Grant CAN USE on SQL warehouse '{chosen.name}' to {self.user}",
            )
        ]

    def models_access(self) -> list[AccessResult]:
        out = []
        for service in self.models:
            if service.count(".") != 2:
                continue
            try:
                self.w.registered_models.get(service)
                out.append(AccessResult(f"model {service.rsplit('.', 1)[-1]}", OK, "available"))
            except Exception as exc:
                kind = _kind(exc)  # not found may only mean "not a registered model here": verify tests the call
                status = MISSING if kind == "denied" else UNKNOWN
                out.append(
                    AccessResult(
                        f"model {service.rsplit('.', 1)[-1]}",
                        status,
                        f"{service}: {'no access' if kind == 'denied' else 'not found' if kind == 'missing' else 'not verified'}",
                        f"Enable foundation model {service} through AI Gateway and grant EXECUTE on it "
                        "(or change config/model_catalog.yaml to a model the workspace offers)",
                    )
                )
        return out

    def vector_search(self) -> list[AccessResult]:
        try:
            endpoints = [e.name for e in self.w.vector_search_endpoints.list_endpoints()]
        except Exception as exc:
            return [
                AccessResult(
                    "vector search",
                    MISSING,
                    f"not available ({_kind(exc)})",
                    "Enable Mosaic AI Vector Search and allow creating one endpoint "
                    f"(or create endpoint '{self.endpoint}' and grant CAN MANAGE)",
                )
            ]
        if self.endpoint in endpoints:
            return [AccessResult("vector search", OK, f"endpoint {self.endpoint} exists")]
        return [
            AccessResult(
                "vector search",
                UNKNOWN,
                f"endpoint {self.endpoint} will be created ({len(endpoints)} exist)",
                f"If creation fails: create Vector Search endpoint '{self.endpoint}' (Standard) "
                "and grant CAN MANAGE to the setup user",
            )
        ]

    def genie(self) -> list[AccessResult]:
        try:
            self.w.genie.list_spaces()
        except Exception as exc:
            return [
                AccessResult(
                    "genie",
                    MISSING,
                    f"not available ({_kind(exc)})",
                    "Enable AI/BI Genie for the setup user (portfolio questions in the copilot)",
                )
            ]
        return [AccessResult("genie", OK, "spaces can be listed")]

    def managed_mcp(self) -> list[AccessResult]:
        path = f"/api/2.0/mcp/functions/{self.names.catalog}/{self.names.claims}"
        try:
            self.w.api_client.do("POST", path, body={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        except Exception as exc:
            kind = _kind(exc)
            if kind == "missing" and not self._exists(f"{self.names.catalog}.{self.names.claims}"):
                return [
                    AccessResult(
                        "managed MCP",
                        UNKNOWN,
                        "checked after the platform step creates the claims schema",
                        "If the copilot's tools fail: enable 'Managed MCP servers' on the Previews page",
                    )
                ]
            return [
                AccessResult(
                    "managed MCP",
                    MISSING,
                    f"not reachable ({kind})",
                    "Enable 'Managed MCP servers' (workspace Previews page) for Unity Catalog functions, "
                    "Vector Search and Genie",
                )
            ]
        return [AccessResult("managed MCP", OK, "Unity Catalog function server answers")]

    def apps(self) -> list[AccessResult]:
        try:
            names = [a.name for a in self.w.apps.list()]
        except Exception as exc:
            return [
                AccessResult(
                    "databricks apps",
                    MISSING,
                    f"not available ({_kind(exc)})",
                    "Enable Databricks Apps and allow the setup user to create an app",
                )
            ]
        if self.app_name and self.app_name in names:
            return [AccessResult("databricks apps", OK, f"app {self.app_name} exists")]
        return [
            AccessResult(
                "databricks apps",
                UNKNOWN,
                "apps can be listed; creating one is tested by the bundle deploy",
                "If the deploy cannot create the app: allow app creation for the setup user",
            )
        ]

    def lakebase(self) -> list[AccessResult]:
        if not self.lakebase_project:
            return []
        try:
            projects = [p.name.rsplit("/", 1)[-1] for p in self.w.postgres.list_projects()]
        except Exception as exc:
            return [
                AccessResult(
                    "lakebase",
                    MISSING,
                    f"not available ({_kind(exc)})",
                    "Enable Lakebase (Databricks Postgres) and allow creating one project, or accept "
                    "the in-app session store (LIGHTHOUSE_SESSION_STORE=sqlite)",
                )
            ]
        database = [self._app_role(), *([self._ops_database()] if self.ops_store_kind == "lakebase" else [])]
        if self.lakebase_project in projects:
            return [AccessResult("lakebase", OK, f"project {self.lakebase_project} exists"), *database]
        return [
            AccessResult(
                "lakebase",
                UNKNOWN,
                f"project {self.lakebase_project} will be created",
                f"If creation fails: create Lakebase project '{self.lakebase_project}' and grant CAN MANAGE",
            ),
            *database,
        ]

    def _app_role(self) -> AccessResult:
        """X-71: the app reaches Lakebase only as a Postgres role of its own, which nobody makes for an autoscaling
        project; without it conversations fall back to a file and are lost at every restart."""
        return AccessResult(
            "lakebase app role",
            UNKNOWN,
            "the app's service principal needs a role in the project that owns schema lighthouse_app; given after the "
            "deploy by `lighthouse platform lakebase grant-app --apply` (notebook 00 step 3b)",
            f"Grant the setup user CAN MANAGE on Lakebase project '{self.lakebase_project}', so it can add the app's role",
        )

    def _ops_database(self) -> AccessResult:
        """The operational store (background jobs, ADR-048) lives in the app's Lakebase database, schema lighthouse_ops.
        Whether the app may create that schema shows only once the app runs, so this line says what to ask for."""
        return AccessResult(
            "lakebase database",
            UNKNOWN,
            "background jobs keep schema lighthouse_ops in the app's Lakebase database; "
            "checked after the deploy by `lighthouse platform ops status`",
            "Run `lighthouse platform ops upgrade`, then `lighthouse platform lakebase grant-app --apply` so the app may run "
            "jobs in schema lighthouse_ops",
        )

    def experiments(self) -> list[AccessResult]:
        if not self.experiment:
            return []
        try:
            self.w.experiments.get_by_name(self.experiment)
            return [AccessResult("mlflow experiment", OK, f"{self.experiment} exists")]
        except Exception as exc:
            if _kind(exc) != "missing":
                return [
                    AccessResult(
                        "mlflow experiment",
                        MISSING,
                        f"{self.experiment}: {_kind(exc)}",
                        f"Grant CAN EDIT on experiment {self.experiment}",
                    )
                ]
        parent = self.experiment.rsplit("/", 1)[0] or "/"
        try:
            self.w.workspace.get_status(parent)
        except Exception as exc:
            return [
                AccessResult(
                    "mlflow experiment",
                    MISSING,
                    f"folder {parent} not usable ({_kind(exc)})",
                    f"Grant CAN MANAGE on workspace folder {parent}, or set LIGHTHOUSE_EXPERIMENT to a "
                    "folder the setup user owns",
                )
            ]
        return [
            AccessResult(
                "mlflow experiment",
                UNKNOWN,
                f"{self.experiment} will be created in {parent}",
                f"If creation fails: grant CAN MANAGE on {parent}",
            )
        ]

    # ---------------------------------------------------------------- helpers
    def _privileges(self, securable: str, full_name: str) -> set[str]:
        try:
            listing = self.w.grants.get_effective(securable, full_name, principal=self.user)
        except Exception:
            return set()
        return {
            str(getattr(p, "privilege", "")).rsplit(".", 1)[-1]
            for a in (getattr(listing, "privilege_assignments", None) or [])
            for p in (a.privileges or [])
        }

    def _exists(self, schema: str) -> bool:
        try:
            self.w.schemas.get(schema)
            return True
        except Exception:
            return False


def render(results: list[AccessResult], out: Callable[[str], None] = print) -> bool:
    """Print the table and the admin request list; True when nothing is MISSING."""
    for r in results:
        out(f"{r.status:<8} {r.area:<28} {r.detail}")
    missing = [r for r in results if r.status == MISSING]
    unknown = [r for r in results if r.status == UNKNOWN and r.ask]
    if missing:
        out("\nAsk the workspace administrator (the setup stops at these points):")
        for r in missing:
            out(f"  - {r.area}: {r.ask}")
    if unknown:
        out("\nVerified when the step runs; if it fails, ask for:")
        for r in unknown:
            out(f"  - {r.area}: {r.ask}")
    if not missing:
        out("\nAccess check: nothing missing.")
    return not missing
