# Databricks notebook source
# MAGIC %md
# MAGIC # Workspace doctor: what can this account do here, and what has to change?
# MAGIC
# MAGIC Run this notebook **inside the client's Databricks workspace, before the platform setup** (notebook 00).
# MAGIC It is the notebook version of `lighthouse platform doctor` and of the **Doctor** page in the app: the same checks,
# MAGIC and the same report (the report at the bottom is built by the same function the app's page uses,
# MAGIC `lighthouse_poc.platform.doctor.view.doctor_view`).
# MAGIC
# MAGIC **It is read-only.** Nothing is created, changed or deleted. It reads metadata and runs one `SELECT 1` on a SQL
# MAGIC warehouse (a few seconds of compute). It never reads a secret's value, only whether the scope and key exist. It calls no
# MAGIC model, so nothing is billed per token. Synthetic data only; no claim data is read.
# MAGIC
# MAGIC ### How to use it
# MAGIC 1. Attach the notebook to serverless compute (or any cluster) and run **all cells, top to bottom** (about a minute).
# MAGIC 2. Read the report in the last section: counts, the **requests to send the workspace administrator**, and the tables.
# MAGIC 3. Fix what is listed (see *What to do when something is missing* at the end), then **re-run from the cell the
# MAGIC    fix belongs to** (each cell says which). The report cell can be re-run any time; it uses the latest result of every cell.
# MAGIC
# MAGIC ### How to read a result
# MAGIC | Status | Meaning | What you do |
# MAGIC |---|---|---|
# MAGIC | **OK** | The access or feature is there, or the value matches the workspace. | Nothing. |
# MAGIC | **MISSING** | The setup **will fail** at this point. The row says what to replace, or carries the exact request for the administrator. | Fix it, or send the request, then re-run. |
# MAGIC | **UNKNOWN** | Cannot be verified before the step that uses it runs (for example creating an app). The row says what to ask for **if that step fails**. | Usually nothing now; keep the request ready. |
# MAGIC
# MAGIC ### Whose access is checked
# MAGIC The checks run **as the account that runs this notebook** (shown in step 1). That answers "what can *I* do on this
# MAGIC workspace", for example whether you may create schemas in the existing catalog. The deployed app runs as its own service
# MAGIC principal and gets its grants later (notebook 00, step 3); this notebook does not check those.
# MAGIC
# MAGIC ### Where every setting comes from, and where to change it
# MAGIC Each cell below repeats this for its own check. All files live in the project folder next to `notebooks/`
# MAGIC (Workspace browser, your user folder, the project folder; open a file to edit it in the workspace editor, then save).
# MAGIC
# MAGIC | Setting | Read from | Change it here |
# MAGIC |---|---|---|
# MAGIC | Catalog (always an **existing** catalog; we never create one) | widget `catalog`; its default is `platform.catalog` in `config/profiles/databricks.yaml` (env `LIGHTHOUSE_CATALOG`, default `workspace`) | the `catalog` widget at the top of this notebook |
# MAGIC | Schema prefix | widget `schema_prefix` (default `dev_<your name>_`) | the widget; shared deployments use an empty prefix |
# MAGIC | SQL warehouse | widget `warehouse_id`, else `platform.warehouse_id` in the profile (env `DATABRICKS_WAREHOUSE_ID`), else the first warehouse you can see | the widget |
# MAGIC | Databricks App name | widget `app_name`, else `app_name` in `config/workspace.yaml`, else `lighthouse-demo-dev` | `config/workspace.yaml`, key `app_name` |
# MAGIC | Lakebase project, branch, database | `lakebase.project`, `lakebase.branch`, `lakebase.database` in `config/workspace.yaml` (project default `lighthouse-demo`) | `config/workspace.yaml` |
# MAGIC | MLflow experiment path | `experiment` in `config/workspace.yaml`, else `mlflow.experiment` in `config/profiles/databricks.yaml` | `config/workspace.yaml`, key `experiment` |
# MAGIC | Secret scope and key names (the gateway key lives there) | `secrets.scope`, `secrets.key` in `config/workspace.yaml` | `config/workspace.yaml` |
# MAGIC | Gateway base URL | `gateway.base_url` in `config/workspace.yaml` | `config/workspace.yaml` |
# MAGIC | Model routes (logical model to gateway route / model service) | `model_routes.*` in `config/workspace.yaml`; the list of models and their roles is `config/model_catalog.yaml` | `config/workspace.yaml` for this workspace's routes; `config/model_catalog.yaml` to add or retire a model |
# MAGIC | Vector Search endpoint name | `platform.vector_search_endpoint` in `config/profiles/databricks.yaml` (env `LIGHTHOUSE_VS_ENDPOINT`, default `lighthouse-vs`) | `config/profiles/databricks.yaml` |
# MAGIC | Which implementation runs each service | `services.*` in `config/workspace.yaml` | `config/workspace.yaml` |
# MAGIC | Features: Genie, managed MCP, Apps, Lakebase, Vector Search, foundation models | workspace and account settings | **the workspace administrator** (the report words the request) |
# MAGIC
# MAGIC `config/workspace.yaml` ships with `<placeholders>`: every value you have not replaced shows up as MISSING in the
# MAGIC *Configuration* section, with the value found in this workspace as the suggested replacement.

# COMMAND ----------

# MAGIC %md
# MAGIC ## Step 0: install what the doctor needs (once)
# MAGIC The doctor only needs `pyyaml` and a current Databricks SDK (the Lakebase and Genie calls are newer SDK APIs). The project's own code is imported
# MAGIC from `src/` next to this notebook, so there is nothing to build or install.

# COMMAND ----------

# MAGIC %pip install --quiet --upgrade "databricks-sdk" "pyyaml>=6"

# COMMAND ----------

dbutils.library.restartPython()

# COMMAND ----------

# MAGIC %md
# MAGIC ## Step 1: settings, sign-in and the doctor
# MAGIC Everything the checks need is gathered here, **once**, and printed in a table so you can see exactly what will be checked
# MAGIC and where each value came from. If a value is wrong, change the widget (or the file named in the table) and re-run this cell
# MAGIC and everything below it.
# MAGIC
# MAGIC * **catalog**: an **existing** catalog you may create schemas in. The platform never creates a catalog. Default: the profile's
# MAGIC   `platform.catalog` (`workspace`).
# MAGIC * **schema_prefix**: keeps one developer's schemas apart (`<prefix>ai_marketplace` ...). Empty means no prefix.
# MAGIC * **warehouse_id**: a SQL warehouse you may use. Empty: the first one you can see.
# MAGIC * **app_name**: the Databricks App name. Empty: `config/workspace.yaml` `app_name`, else `lighthouse-demo-dev`.
# MAGIC * **workspace_file**: path of the workspace config. Empty: `config/workspace.yaml` next to `notebooks/`.
# MAGIC * **stop_when_missing**: `true` makes the last cell fail when anything is MISSING (useful when this notebook runs as a job).

# COMMAND ----------

import html
import logging
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

PROJECT = Path.cwd().parent                       # notebooks run with cwd = the notebook folder
sys.path.insert(0, str(PROJECT / "src"))

from databricks.sdk import WorkspaceClient

from lighthouse_poc.config import load_profile
from lighthouse_poc.platform.access_check import AccessChecker
from lighthouse_poc.platform.doctor.report import DoctorReport, scrub
from lighthouse_poc.platform.doctor.view import doctor_view
from lighthouse_poc.platform.doctor.wiring import build_doctor_runner
from lighthouse_poc.platform.naming import dev_prefix

w = WorkspaceClient()                             # the identity of whoever runs this notebook
ME = w.current_user.me().user_name
os.environ.setdefault("DATABRICKS_HOST", w.config.host)

dbutils.widgets.text("catalog", "workspace")                  # an EXISTING catalog you may create schemas in
dbutils.widgets.text("schema_prefix", dev_prefix(ME))         # same default as notebook 00 and the bundle's dev target
dbutils.widgets.text("warehouse_id", "")                      # empty: first available SQL warehouse
dbutils.widgets.text("app_name", "")                          # empty: config/workspace.yaml, else lighthouse-demo-dev
dbutils.widgets.text("workspace_file", "")                    # empty: config/workspace.yaml
dbutils.widgets.dropdown("stop_when_missing", "false", ["true", "false"])

CATALOG = dbutils.widgets.get("catalog").strip()
PREFIX = dbutils.widgets.get("schema_prefix").strip()
WAREHOUSE = dbutils.widgets.get("warehouse_id").strip()
APP_NAME = dbutils.widgets.get("app_name").strip()
WORKSPACE_FILE = dbutils.widgets.get("workspace_file").strip() or None
STOP_WHEN_MISSING = dbutils.widgets.get("stop_when_missing") == "true"
OUT_DIR = PROJECT / "doctor-out"                  # report files; git-ignored, never shipped in the hand-over zip

logging.basicConfig(level=logging.WARNING)
LOGGER = logging.getLogger("lighthouse.doctor")

# COMMAND ----------

# MAGIC %md
# MAGIC ### Helpers: how results are shown and remembered
# MAGIC Each check cell below calls `record(...)`. It stores the cell's findings under a name (so **re-running a cell replaces its own result**,
# MAGIC never duplicates it) and shows them as a table. The final report cell reads everything that was stored.

# COMMAND ----------

SECTIONS: dict = {}          # section name -> findings (a re-run of a cell replaces its section)
FOUND: dict = {}             # values found in the workspace (they become the suggested workspace.yaml)
STATE = {"user": ""}         # the account the checks ran as

STYLE = {"MISSING": ("#b42318", "#fee4e2"), "UNKNOWN": ("#b54708", "#fef0c7"), "OK": ("#067647", "#d1fadf")}
BOX = "border:1px solid #d0d5dd;border-collapse:collapse;font:13px sans-serif;width:100%"
CELL = "border:1px solid #e4e7ec;padding:6px 8px;vertical-align:top;text-align:left"


def _badge(status: str) -> str:
    fg, bg = STYLE[status]
    return f'<span style="color:{fg};background:{bg};border-radius:6px;padding:1px 7px;font-size:11px">{status.lower()}</span>'


def _where(row: dict) -> str:
    return f'{row["file"]}:{row["line"]}' if row["file"] and row["line"] else row["file"]


COLUMNS = {
    "access": [("Status", lambda r: _badge(r["status"])), ("Area", lambda r: html.escape(r["item"])),
               ("Result", lambda r: html.escape(r["found_in_workspace"])),
               ("What to ask for", lambda r: html.escape(r["ask"]))],
    "config": [("Status", lambda r: _badge(r["status"])), ("Item", lambda r: html.escape(r["item"])),
               ("Where", lambda r: html.escape(_where(r))), ("Value in the file", lambda r: html.escape(r["value_in_file"])),
               ("Found in the workspace", lambda r: html.escape(r["found_in_workspace"])),
               ("Replace with", lambda r: html.escape(r["replace_with"]))],
    "code": [("Status", lambda r: _badge(r["status"])), ("Item", lambda r: html.escape(r["item"])),
             ("Where", lambda r: html.escape(_where(r))), ("Value in the file", lambda r: html.escape(r["value_in_file"])),
             ("Move it to", lambda r: html.escape(r["replace_with"]))],
}
ORDER = {"MISSING": 0, "UNKNOWN": 1, "OK": 2}


def rows_of(findings) -> list:
    """The same scrubbed rows the app's Doctor page shows (e-mail addresses are shortened, tokens cut)."""
    return doctor_view(findings, {}, "", "")["findings"]


def table_html(rows: list, kind: str) -> str:
    columns = COLUMNS[kind]
    head = "".join(f'<th style="{CELL};background:#f2f4f7">{h}</th>' for h, _ in columns)
    body = "".join("<tr>" + "".join(f'<td style="{CELL}">{fn(r) or "&ndash;"}</td>' for _, fn in columns) + "</tr>"
                   for r in sorted(rows, key=lambda r: ORDER[r["status"]]))
    return f'<table style="{BOX}"><tr>{head}</tr>{body}</table>'


def record(section: str, findings: list, kind: str) -> None:
    """Remember this cell's findings under `section` and show them."""
    SECTIONS[section] = findings
    rows = rows_of(findings)
    counts = {s: sum(1 for r in rows if r["status"] == s) for s in ORDER}
    displayHTML(f'<div style="font:12px sans-serif;margin:4px 0">{counts["MISSING"]} missing &middot; '
                f'{counts["UNKNOWN"]} unknown &middot; {counts["OK"]} ok</div>' + table_html(rows, kind))

# COMMAND ----------

# MAGIC %md
# MAGIC ### Sign in and build the doctor
# MAGIC `build_doctor_runner` wires the same parts the app and the command line use: the Databricks SDK client of **your** notebook identity,
# MAGIC the access checker (with the catalog, prefix, warehouse, app, Lakebase project, experiment and model list from the table in the
# MAGIC introduction), the environment checks against `config/workspace.yaml`, and the code scan.
# MAGIC
# MAGIC > **Re-run this cell after you edit `config/workspace.yaml`** (or a widget): the doctor reads that file here to pick its defaults
# MAGIC > (for example the app and Lakebase names). The *Configuration* cells below re-read the file every time they run.

# COMMAND ----------

profile = load_profile("databricks", workspace_file=WORKSPACE_FILE)   # config/profiles/databricks.yaml + config/workspace.yaml
runner = build_doctor_runner(profile, LOGGER, catalog=CATALOG, prefix=PREFIX, warehouse=WAREHOUSE or None,
                             app_name=APP_NAME or None, workspace_file=WORKSPACE_FILE, client=w)
checker = runner.access

inputs = [
    ("Signed in as", scrub(ME), "the person running this notebook"),
    ("Workspace", w.config.host, "the workspace this notebook runs in"),
    ("Catalog", checker.names.catalog, "widget `catalog` (default: profile platform.catalog)"),
    ("Schema prefix", repr(checker.names.prefix), "widget `schema_prefix`"),
    ("Schemas checked", ", ".join((*checker.names.schemas, checker.prompt_schema)),
     "`<prefix>` + the fixed names in platform/naming.py; the prompt schema is `<prefix>lighthouse`"),
    ("SQL warehouse", checker.warehouse_id or "(first one you can see)",
     "widget `warehouse_id`, else profile platform.warehouse_id"),
    ("App name", checker.app_name, "widget `app_name` > config/workspace.yaml `app_name` > default"),
    ("Vector Search endpoint", checker.endpoint, "config/profiles/databricks.yaml platform.vector_search_endpoint"),
    ("Lakebase project", checker.lakebase_project, "config/workspace.yaml `lakebase.project` > default"),
    ("MLflow experiment", checker.experiment, "config/workspace.yaml `experiment` > config/profiles/databricks.yaml"),
    ("Model services checked", f"{len(checker.models)} (approved or candidate)",
     "config/model_catalog.yaml, overridden by config/workspace.yaml `model_routes`"),
    ("Workspace config file", WORKSPACE_FILE or "config/workspace.yaml", "widget `workspace_file`"),
]
displayHTML(f'<table style="{BOX}"><tr><th style="{CELL};background:#f2f4f7">Input</th>'
            f'<th style="{CELL};background:#f2f4f7">Value used</th><th style="{CELL};background:#f2f4f7">Where it comes from</th></tr>'
            + "".join(f'<tr><td style="{CELL}">{html.escape(a)}</td><td style="{CELL}"><code>{html.escape(str(b))}</code></td>'
                      f'<td style="{CELL}">{html.escape(c)}</td></tr>' for a, b, c in inputs) + "</table>")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Part A: Access (what this account can do on the workspace)
# MAGIC Eleven checks, one per cell, each answering one question the setup depends on. They are exactly the checks of the command
# MAGIC `lighthouse platform access-check` and of the *Access* tab on the Doctor page. **Run them in order**: the first one records who you
# MAGIC are, and the catalog and schema checks use it to look up your privileges.

# COMMAND ----------

# MAGIC %md
# MAGIC ### A1. Who is running this?
# MAGIC
# MAGIC **Checks:** the account behind this notebook (`w.current_user.me()`).
# MAGIC **Why the setup needs it:** every later answer is "can *this* account do X"; the catalog and schema checks look up the effective
# MAGIC privileges of exactly this user.
# MAGIC **Config:** none, it is the notebook's identity.
# MAGIC **If it fails:** the notebook is not signed in as a workspace user (an `Unauthenticated` error). Re-attach the compute or ask the
# MAGIC administrator whether your account is active on this workspace.

# COMMAND ----------

def _cell():
    findings, user = runner.run_access("identity")
    if user:
        STATE["user"] = user
    record("access:identity", findings, "access")


_cell()

# COMMAND ----------

# MAGIC %md
# MAGIC ### A2. Can I use the catalog and create schemas in it?
# MAGIC
# MAGIC **Checks:** the catalog from the `catalog` widget is **visible** to you and you hold **USE CATALOG** and **CREATE SCHEMA** on it
# MAGIC (or own it, or hold ALL PRIVILEGES). Calls: `w.catalogs.get`, `w.grants.get_effective`.
# MAGIC **Why the setup needs it:** notebook 00 step 1 creates the schemas `<prefix>ai_marketplace`, `ai_observability`, `ai_knowledge`,
# MAGIC `ai_claims` and the prompt schema inside this catalog. **The catalog itself is never created**; a client workspace gives us an existing one.
# MAGIC **Config:** widget `catalog` (default `platform.catalog` in `config/profiles/databricks.yaml`).
# MAGIC **If MISSING:**
# MAGIC * *not visible*: the catalog name in the widget is wrong, or you have no USE CATALOG. Fix the widget to the catalog the client assigned,
# MAGIC   or send the printed request to the administrator;
# MAGIC * *missing CREATE_SCHEMA*: send the printed `GRANT USE CATALOG, CREATE SCHEMA ON CATALOG ... TO <you>` request.
# MAGIC
# MAGIC > **Possible false alarm:** privileges you hold through a *group* may not appear in the effective-grants answer. If the next cell shows
# MAGIC > your schemas as existing and writable, you can already create schemas and this row can be ignored.

# COMMAND ----------

def _cell():
    findings, user = runner.run_access("catalog")
    if user:
        STATE["user"] = user
    record("access:catalog", findings, "access")


_cell()

# COMMAND ----------

# MAGIC %md
# MAGIC ### A3. Can I write to the schemas the setup uses?
# MAGIC
# MAGIC **Checks:** for each of `<prefix>ai_marketplace`, `<prefix>ai_observability`, `<prefix>ai_knowledge`, `<prefix>ai_claims` and
# MAGIC the prompt schema `<prefix>lighthouse`: does it exist, and if so do you own it or hold USE SCHEMA, CREATE TABLE, MODIFY, SELECT and
# MAGIC CREATE FUNCTION. Calls: `w.schemas.get`, `w.grants.get_effective`.
# MAGIC **Why the setup needs it:** these schemas hold the platform tables, the synthetic claims, the tool function and the prompt registry.
# MAGIC **Config:** the fixed names are in `src/lighthouse_poc/platform/naming.py`; the prefix is the `schema_prefix` widget.
# MAGIC **Reading the result:** *none yet; the setup creates them* is normal on a fresh workspace. A schema that exists but is **owned by someone else**
# MAGIC without your privileges is MISSING: send the printed `GRANT ... ON SCHEMA` request, or choose another prefix.

# COMMAND ----------

def _cell():
    findings, user = runner.run_access("schemas")
    if user:
        STATE["user"] = user
    record("access:schemas", findings, "access")


_cell()

# COMMAND ----------

# MAGIC %md
# MAGIC ### A4. Can I run a query on a SQL warehouse?
# MAGIC
# MAGIC **Checks:** a SQL warehouse is visible, and `SELECT 1` runs on it. Calls: `w.warehouses.list`, then the statement-execution API
# MAGIC (one trivial query; if the warehouse is stopped this starts it, which is a few seconds of compute).
# MAGIC **Why the setup needs it:** migrations, the model catalog sync, the verification step, the dashboards and the app's usage and evaluation
# MAGIC pages all run SQL on a warehouse.
# MAGIC **Config:** widget `warehouse_id`, else `platform.warehouse_id` in `config/profiles/databricks.yaml`
# MAGIC (env `DATABRICKS_WAREHOUSE_ID`), else the first warehouse you can see.
# MAGIC **If MISSING:** *no SQL warehouse visible*: ask the administrator for a serverless SQL warehouse (2X-Small is enough) with CAN USE for you, then
# MAGIC put its ID in the `warehouse_id` widget. **If UNKNOWN** *compute limit reached*: wait until the workspace limit resets.

# COMMAND ----------

def _cell():
    findings, user = runner.run_access("warehouse")
    if user:
        STATE["user"] = user
    record("access:warehouse", findings, "access")


_cell()

# COMMAND ----------

# MAGIC %md
# MAGIC ### A5. Are the foundation models available?
# MAGIC
# MAGIC **Checks:** every model service listed in `config/model_catalog.yaml` with status `approved` or `candidate` (replaced by this workspace's
# MAGIC `model_routes` in `config/workspace.yaml` where you have filled them in): can you read it? Call: `w.registered_models.get(<catalog>.<schema>.<model>)`,
# MAGIC for example `system.ai.gpt-oss-20b`.
# MAGIC **Why the setup needs it:** the assistant, the judges and the knowledge-base embeddings call these models through the gateway.
# MAGIC **Config:** `config/model_catalog.yaml` (which models, their roles and status) and `config/workspace.yaml` `model_routes` (what this workspace calls them).
# MAGIC **Reading the result:** OK = available. *No access* = MISSING: ask the administrator to enable the model and grant EXECUTE on it.
# MAGIC *Not found* = UNKNOWN: the model may simply not be offered here. In that case **edit the `model_service` of that entry in `config/model_catalog.yaml`
# MAGIC (or its route in `config/workspace.yaml`) to a model this workspace does offer** (Catalog Explorer, catalog `system`, schema `ai`),
# MAGIC then re-run this cell. The platform's `verify` step later tests a real call.

# COMMAND ----------

def _cell():
    findings, user = runner.run_access("models_access")
    if user:
        STATE["user"] = user
    record("access:models_access", findings, "access")


_cell()

# COMMAND ----------

# MAGIC %md
# MAGIC ### A6. Is Vector Search available?
# MAGIC
# MAGIC **Checks:** the Mosaic AI Vector Search API answers, and whether the endpoint the setup uses already exists. Call:
# MAGIC `w.vector_search_endpoints.list_endpoints()`.
# MAGIC **Why the setup needs it:** the examiner-guidance knowledge base is a Vector Search index; without it the copilot cannot answer guidance questions with quotes.
# MAGIC **Config:** the endpoint name is `platform.vector_search_endpoint` in `config/profiles/databricks.yaml` (env `LIGHTHOUSE_VS_ENDPOINT`, default `lighthouse-vs`).
# MAGIC **Reading the result:** *endpoint exists* = OK. *Will be created* = UNKNOWN (normal: notebook 00 step 1 creates it; the first index takes 10-20 minutes).
# MAGIC *Not available* = MISSING: ask the administrator to enable Mosaic AI Vector Search and allow creating one endpoint (or to create it and grant CAN MANAGE).

# COMMAND ----------

def _cell():
    findings, user = runner.run_access("vector_search")
    if user:
        STATE["user"] = user
    record("access:vector_search", findings, "access")


_cell()

# COMMAND ----------

# MAGIC %md
# MAGIC ### A7. Is AI/BI Genie available?
# MAGIC
# MAGIC **Checks:** Genie spaces can be listed. Call: `w.genie.list_spaces()`.
# MAGIC **Why the setup needs it:** the copilot's *portfolio questions* tool (counts and lists over the claims portfolio, with the SQL shown) runs on a Genie space
# MAGIC that notebook 00 step 2 creates.
# MAGIC **Config:** none (a workspace feature). The space itself is found by its title `Lighthouse claims (<prefix>)` or by `platform.genie_space_id` in the profile.
# MAGIC **If MISSING:** ask the administrator to enable AI/BI Genie for you. Without it the portfolio tool is not available.

# COMMAND ----------

def _cell():
    findings, user = runner.run_access("genie")
    if user:
        STATE["user"] = user
    record("access:genie", findings, "access")


_cell()

# COMMAND ----------

# MAGIC %md
# MAGIC ### A8. Are managed MCP servers enabled?
# MAGIC
# MAGIC **Checks:** the managed MCP endpoint for Unity Catalog functions answers a `tools/list` request for `<catalog>.<prefix>ai_claims`.
# MAGIC Call: `POST /api/2.0/mcp/functions/<catalog>/<prefix>ai_claims`.
# MAGIC **Why the setup needs it:** the copilot's tools (case file, guidance search, portfolio questions) are served to the agent as Databricks managed MCP servers.
# MAGIC **Config:** none in files: it is a workspace preview switch. The schema name comes from the catalog and prefix above.
# MAGIC **Reading the result:** *answers* = OK. *Checked after the platform step creates the claims schema* = UNKNOWN (the schema does not exist yet; fine before step 1).
# MAGIC *Not reachable* = MISSING: ask the administrator to turn on **Managed MCP servers** on the workspace **Previews** page.

# COMMAND ----------

def _cell():
    findings, user = runner.run_access("managed_mcp")
    if user:
        STATE["user"] = user
    record("access:managed_mcp", findings, "access")


_cell()

# COMMAND ----------

# MAGIC %md
# MAGIC ### A9. Can I list and create Databricks Apps?
# MAGIC
# MAGIC **Checks:** Databricks Apps are available and you can list them; whether an app with the configured name already exists. Call: `w.apps.list()`.
# MAGIC **Why the setup needs it:** the app (this UI) is deployed as a Databricks App by the bundle deploy.
# MAGIC **Config:** the app name: widget `app_name`, else `config/workspace.yaml` `app_name`, else `lighthouse-demo-dev`.
# MAGIC **Reading the result:** listing works but creating is only proven by the deploy, so this is UNKNOWN with a ready request:
# MAGIC *allow app creation for the setup user*. *Not available* = MISSING: ask the administrator to enable Databricks Apps.

# COMMAND ----------

def _cell():
    findings, user = runner.run_access("apps")
    if user:
        STATE["user"] = user
    record("access:apps", findings, "access")


_cell()

# COMMAND ----------

# MAGIC %md
# MAGIC ### A10. Is Lakebase (Postgres) available?
# MAGIC
# MAGIC **Checks:** Lakebase projects can be listed, and whether the configured project exists. Call: `w.postgres.list_projects()`.
# MAGIC **Why the setup needs it:** chat sessions and the semantic answer cache of the app are stored in a Lakebase Postgres database.
# MAGIC **Config:** `lakebase.project` in `config/workspace.yaml` (default `lighthouse-demo`).
# MAGIC **Reading the result:** *project exists* = OK; *will be created* = UNKNOWN (notebook 00 / the runbook creates it). *Not available* = MISSING: ask the
# MAGIC administrator to enable Lakebase and allow creating one project. **Alternative:** the app can run with its in-app session store
# MAGIC (`LIGHTHOUSE_SESSION_STORE=sqlite`), which loses sessions when the app restarts.

# COMMAND ----------

def _cell():
    findings, user = runner.run_access("lakebase")
    if user:
        STATE["user"] = user
    record("access:lakebase", findings, "access")


_cell()

# COMMAND ----------

# MAGIC %md
# MAGIC ### A11. Can I use the MLflow experiment path?
# MAGIC
# MAGIC **Checks:** the experiment path exists, or (if not) its parent workspace folder is visible so it can be created. Calls: `w.experiments.get_by_name`,
# MAGIC `w.workspace.get_status`.
# MAGIC **Why the setup needs it:** prompt versions, evaluation runs, traces and review records are recorded in this experiment.
# MAGIC **Config:** `experiment` in `config/workspace.yaml`, else `mlflow.experiment` in `config/profiles/databricks.yaml`
# MAGIC (env `LIGHTHOUSE_EXPERIMENT`, default `/Shared/lighthouse-claim-settlement-poc`).
# MAGIC **If MISSING:** *folder not usable* or *permission*: ask the administrator for **CAN MANAGE on that folder** (or CAN EDIT on the experiment), **or set `experiment` in
# MAGIC `config/workspace.yaml` to a folder you own** (for example under your user folder) and re-run from Step 1.

# COMMAND ----------

def _cell():
    findings, user = runner.run_access("experiments")
    if user:
        STATE["user"] = user
    record("access:experiments", findings, "access")


_cell()

# COMMAND ----------

# MAGIC %md
# MAGIC ## Part B: Configuration (`config/workspace.yaml` against this workspace)
# MAGIC `config/workspace.yaml` is the **one file** that holds everything that differs per workspace. It ships with `<placeholders>`. These cells compare each value
# MAGIC with what this workspace actually shows and tell you **which line to change and what to put there**. The doctor never edits the file; you do.
# MAGIC
# MAGIC **How to fix a row:** open `config/workspace.yaml` in the Workspace editor, go to the `file:line` shown, replace the value with the *Replace with* column
# MAGIC (or with a value you choose), save, then re-run the cell. Values found in the workspace are also collected into a suggested file in the report section.

# COMMAND ----------

# MAGIC %md
# MAGIC ### B0. Read `config/workspace.yaml`
# MAGIC **Checks:** the file exists next to `notebooks/` (or at the path in the `workspace_file` widget), is valid YAML, and has every required key
# MAGIC (host, app name, Lakebase project / branch / database, experiment, secret scope and key, gateway URL, model routes, services).
# MAGIC **If MISSING:** copy `config/workspace.yaml` from the repository (it is part of the hand-over zip) and fill it in; the message names the missing key.

# COMMAND ----------

CONFIG, findings = runner.load_config()
record("config:file", findings, "config")
if CONFIG is not None:
    placeholders = sum(1 for k, v in vars(CONFIG).items() if isinstance(v, str) and CONFIG.is_placeholder(v))
    placeholders += sum(1 for v in (*CONFIG.model_routes.values(), *CONFIG.services.values()) if CONFIG.is_placeholder(v))
    print(f"Loaded {CONFIG.source}: {placeholders} value(s) are still <placeholders>.")
else:
    print("config/workspace.yaml could not be read: fix it (see the row above) and re-run this cell, then the cells below.")

# COMMAND ----------

# MAGIC %md
# MAGIC ### B1. Is `host` the workspace I am signed in to?
# MAGIC
# MAGIC **Checks:** `host` in `config/workspace.yaml` equals the URL of the workspace this notebook runs in (`w.config.host`).
# MAGIC **Why:** the app, the bundle and the gateway calls must target this workspace, not the one the project was developed on.
# MAGIC **Fix:** put the URL in the row's *Replace with* column into `host`. (The report's suggested file already carries it.)

# COMMAND ----------

def _cell():
    if CONFIG is None:
        print("Skipped: config/workspace.yaml could not be read (cell B0). Fix it, re-run B0, then this cell.")
        return
    check = next(c for c in runner.checks if c.item == "workspace host")
    record("config:workspace host", runner.run_check(check, CONFIG, FOUND), "config")


_cell()

# COMMAND ----------

# MAGIC %md
# MAGIC ### B2. Is `app_name` usable?
# MAGIC
# MAGIC **Checks:** `app_name` is no longer a placeholder, and whether an app with that name already exists (`w.apps.get`). Either answer is acceptable:
# MAGIC *exists* means a previous deploy, *free name* means the bundle deploy will create it.
# MAGIC **Why:** an app name is unique in the workspace; a name that someone else owns makes the deploy fail.
# MAGIC **Fix:** set `app_name` in `config/workspace.yaml` to a free name such as `lighthouse-demo-<your-name>`. If listing apps is denied the row asks the administrator
# MAGIC for access to Databricks Apps.

# COMMAND ----------

def _cell():
    if CONFIG is None:
        print("Skipped: config/workspace.yaml could not be read (cell B0). Fix it, re-run B0, then this cell.")
        return
    check = next(c for c in runner.checks if c.item == "databricks app")
    record("config:databricks app", runner.run_check(check, CONFIG, FOUND), "config")


_cell()

# COMMAND ----------

# MAGIC %md
# MAGIC ### B3. Does the Lakebase `project` exist (or can it be created)?
# MAGIC
# MAGIC **Checks:** `lakebase.project` is no longer a placeholder, and it is compared with the projects that exist (`w.postgres.list_projects()`).
# MAGIC If **exactly one** project exists in the workspace the doctor suggests it.
# MAGIC **Why:** the app binds to this Postgres project for sessions and the cache.
# MAGIC **Fix:** set `lakebase.project` (and `lakebase.branch`, `lakebase.database`, checked in B7) in `config/workspace.yaml`. *Project not found; the setup creates it* is
# MAGIC UNKNOWN, not an error; if creation later fails, send the ready request (create the project and grant CAN MANAGE).

# COMMAND ----------

def _cell():
    if CONFIG is None:
        print("Skipped: config/workspace.yaml could not be read (cell B0). Fix it, re-run B0, then this cell.")
        return
    check = next(c for c in runner.checks if c.item == "lakebase project")
    record("config:lakebase project", runner.run_check(check, CONFIG, FOUND), "config")


_cell()

# COMMAND ----------

# MAGIC %md
# MAGIC ### B4. Can the experiment path be used?
# MAGIC
# MAGIC **Checks:** `experiment` is no longer a placeholder; the experiment exists, or its parent folder exists so it can be created
# MAGIC (`w.experiments.get_by_name`, `w.workspace.get_status`).
# MAGIC **Why:** all runs, traces and review records go to this experiment.
# MAGIC **Fix:** set `experiment` in `config/workspace.yaml` to a path you may write to, for example `/Users/<you>/lighthouse-claim-settlement-poc` or
# MAGIC `/Shared/<name>` if the administrator gave you CAN MANAGE there. *Folder not found or not visible* is MISSING with the request to send.

# COMMAND ----------

def _cell():
    if CONFIG is None:
        print("Skipped: config/workspace.yaml could not be read (cell B0). Fix it, re-run B0, then this cell.")
        return
    check = next(c for c in runner.checks if c.item == "mlflow experiment")
    record("config:mlflow experiment", runner.run_check(check, CONFIG, FOUND), "config")


_cell()

# COMMAND ----------

# MAGIC %md
# MAGIC ### B5. Do the secret scope and key exist?
# MAGIC
# MAGIC **Checks:** `secrets.scope` and `secrets.key` are no longer placeholders, and the scope contains that key (`w.secrets.list_scopes`, `w.secrets.list_secrets`).
# MAGIC **The secret's value is never read**; only the scope name and the key names are listed.
# MAGIC **Why:** the gateway key (for Kong) is read from this secret by the app.
# MAGIC **Fix:** set `secrets.scope` and `secrets.key` in `config/workspace.yaml` to the names the client's administrator created. If the scope or key does not exist the row carries the
# MAGIC request: *create secret scope X with key Y (the administrator sets the value)*, or tell us the existing names.

# COMMAND ----------

def _cell():
    if CONFIG is None:
        print("Skipped: config/workspace.yaml could not be read (cell B0). Fix it, re-run B0, then this cell.")
        return
    check = next(c for c in runner.checks if c.item == "secret")
    record("config:secret", runner.run_check(check, CONFIG, FOUND), "config")


_cell()

# COMMAND ----------

# MAGIC %md
# MAGIC ### B6. Is the gateway reachable, and are the model routes there?
# MAGIC
# MAGIC **Checks:** `gateway.base_url` is no longer a placeholder; an unauthenticated HTTP request to it gets *any* answer (even 401 means the host is up); then, if the gateway lists its
# MAGIC routes without credentials (`GET <base_url>/models`), each filled `model_routes.<logical model>` value is in that list.
# MAGIC **Why:** every chat and embedding call goes through the gateway (Kong is the organisation's gateway), by logical model name mapped to a route.
# MAGIC **Fix:** set `gateway.base_url` and `model_routes.*` in `config/workspace.yaml` to the URL and route names the gateway owners gave you.
# MAGIC **Read this carefully:** this notebook's compute must itself be able to reach the URL. A gateway that is only reachable from a laptop or a private network
# MAGIC shows *no answer*, and that is real: the app (which runs in the workspace) could not reach it either. Most gateways need an API key to list routes; then the route rows are
# MAGIC UNKNOWN (*verified by the first call*), which is normal.

# COMMAND ----------

def _cell():
    if CONFIG is None:
        print("Skipped: config/workspace.yaml could not be read (cell B0). Fix it, re-run B0, then this cell.")
        return
    check = next(c for c in runner.checks if c.item == "gateway base URL")
    record("config:gateway base URL", runner.run_check(check, CONFIG, FOUND), "config")


_cell()

# COMMAND ----------

# MAGIC %md
# MAGIC ### B7. Are the remaining values filled in?
# MAGIC
# MAGIC **Checks:** values no query can verify but that must not stay `<placeholders>`: `lakebase.branch`, `lakebase.database`, every `model_routes.*` entry and every `services.*` entry
# MAGIC (which implementation runs each service here: for example `vector_index: vector_search` or its backup `pgvector`; `prompt_registry: unity_catalog` or `own_store`; `tool_provider: managed_mcp` or `app_mcp`).
# MAGIC **Fix:** replace each value in `config/workspace.yaml`. Choose `services.*` according to Part A: use the Databricks service where the cell above reported OK, and its backup where it did not.

# COMMAND ----------

def _cell():
    if CONFIG is None:
        print("Skipped: config/workspace.yaml could not be read (cell B0). Fix it, re-run B0, then this cell.")
        return
    check = next(c for c in runner.checks if c.item == "workspace value")
    record("config:workspace value", runner.run_check(check, CONFIG, FOUND), "config")


_cell()

# COMMAND ----------

# MAGIC %md
# MAGIC ## Part C: Code scan (workspace-specific values hiding in the code)
# MAGIC **Checks:** the files under `src/`, `config/`, `notebooks/`, `scripts/`, `web/src/` and `databricks.yml` are scanned for values that belong to **one** workspace and therefore must
# MAGIC live only in `config/workspace.yaml`: workspace **hosts**, workspace or space **IDs** and **e-mail addresses** (these are *blocking*, status MISSING, because they would also
# MAGIC be wrong to commit) and **catalog names** and **`system.ai.*` model services** (*informational*, status UNKNOWN, until every consumer reads the workspace file).
# MAGIC Documentation, tests, the seed pack and database migrations are not scanned.
# MAGIC **Config:** the list of legitimate exceptions is `config/doctor_allowlist.yaml` (each entry needs a path and a reason).
# MAGIC **Fix:** for a blocking row, remove the value from the file shown or move it to `config/workspace.yaml`. Informational rows need no action now; they list where a model service or catalog
# MAGIC name is still written in a file.

# COMMAND ----------

record("code", runner.scan_code(), "code")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Part D: The report
# MAGIC This is the same report the **Doctor** page shows in the app: who the checks ran as, the counts, the **requests for your administrator** (copy them as they are), the three tables
# MAGIC (Access, Configuration, Code) and the values found in the workspace as a suggested `config/workspace.yaml`. It is also written to files under `doctor-out/` in the project folder
# MAGIC (`doctor-report.md`, `workspace.suggested.yaml`); `doctor-out/` is git-ignored and is never part of the hand-over zip, because it names the workspace.
# MAGIC If a cell above was skipped, the report says so.

# COMMAND ----------

ACCESS_ORDER = [f"access:{name}" for name in AccessChecker.CHECKS]
CONFIG_ORDER = ["config:file"] + [f"config:{c.item}" for c in runner.checks]
ORDER_OF_SECTIONS = ACCESS_ORDER + CONFIG_ORDER + ["code"]
not_run = [name for name in ORDER_OF_SECTIONS if name not in SECTIONS and not (name == "config:file" and CONFIG is not None)]

findings = [f for name in ORDER_OF_SECTIONS for f in SECTIONS.get(name, [])]
view = doctor_view(findings, FOUND, STATE["user"], datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"))
c = view["counts"]

banner = "#067647" if view["ok"] else "#b42318"
summary = (f'<div style="font:14px sans-serif;border:1px solid #d0d5dd;border-radius:8px;padding:12px 16px;margin-bottom:10px">'
           f'<b>Checked as {html.escape(view["runs_as"] or "an unknown account")}</b> &middot; {view["generated_at"]}<br>'
           f'<span style="color:{banner};font-weight:600">{c["MISSING"]} missing</span> &middot; {c["UNKNOWN"]} unknown &middot; {c["OK"]} ok'
           f'<div style="font-size:12px;color:#475467;margin-top:6px">The checks ran as the account that runs this notebook. '
           + ("Nothing is missing." if view["ok"] else "The setup stops at the missing items until they are fixed.") + "</div></div>")
if not_run:
    summary += (f'<div style="font:12px sans-serif;color:#b54708;margin-bottom:10px">Not run yet (their rows are absent from this report): '
                f'{html.escape(", ".join(not_run))}</div>')
displayHTML(summary)

missing_asks = [a for a in view["asks"] if a["status"] == "MISSING"]
later_asks = [a for a in view["asks"] if a["status"] == "UNKNOWN"]
print("ASK YOUR ADMINISTRATOR (the setup stops at these points):")
print("\n".join(f"  - {a['item']}: {a['ask']}" for a in missing_asks) or "  Nothing is missing, so there is nothing to ask for.")
if later_asks:
    print("\nONLY IF THE STEP FAILS (keep these ready):")
    print("\n".join(f"  - {a['item']}: {a['ask']}" for a in later_asks))

# COMMAND ----------

for kind, title in (("access", "Access"), ("config", "Configuration (config/workspace.yaml)"), ("code", "Code scan")):
    rows = [r for r in view["findings"] if r["group"] == kind]
    displayHTML(f'<h3 style="font-family:sans-serif">{title} ({len(rows)})</h3>' + (table_html(rows, kind) if rows else "<i>nothing</i>"))

# COMMAND ----------

print("Values found in this workspace. Review them and copy what applies into config/workspace.yaml:\n")
print(view["suggested_yaml"] or "(nothing could be suggested yet)")

report = DoctorReport(findings, user_hint=STATE["user"])
written = [report.write_markdown(OUT_DIR), report.write_suggested(OUT_DIR, FOUND)]
print("\nFiles written (git-ignored, never shipped):")
for path in written:
    print("  ", path)

try:                                              # a sortable, downloadable copy of every finding
    import pandas as pd
    display(pd.DataFrame(view["findings"]))
except Exception:                                 # pandas / display are conveniences only
    pass

if STOP_WHEN_MISSING and not view["ok"]:
    raise RuntimeError(f"Doctor: {c['MISSING']} item(s) MISSING. Send the 'Ask your administrator' list above and re-run.")

# COMMAND ----------

# MAGIC %md
# MAGIC ## What to do when something is missing
# MAGIC | You see | Where it comes from | What to do |
# MAGIC |---|---|---|
# MAGIC | **Configuration** row, value is a `<placeholder>` | `config/workspace.yaml` at the `file:line` shown | Replace it with the *Replace with* value (or your own), save, re-run that cell. |
# MAGIC | **Configuration** row, value differs from the workspace | `config/workspace.yaml` | Put the value found in the workspace in the file, or fix the workspace side if the file is right. |
# MAGIC | **Access: catalog** missing | the `catalog` widget; the client's grants | Name the right existing catalog in the widget, or send the printed `GRANT USE CATALOG, CREATE SCHEMA ...` request. |
# MAGIC | **Access: schemas** missing | the `schema_prefix` widget; the client's grants | Choose another prefix, or send the printed `GRANT ... ON SCHEMA` request. |
# MAGIC | **Access: warehouse** missing | the `warehouse_id` widget | Ask for a serverless SQL warehouse with CAN USE, put its ID in the widget. |
# MAGIC | **Access: model ...** not found / no access | `config/model_catalog.yaml`, `config/workspace.yaml` `model_routes` | Point the entry at a model this workspace offers, or ask the administrator to enable it. |
# MAGIC | **Access: vector search / genie / managed MCP / apps / lakebase** missing | workspace features | Send the printed request to the administrator; for Lakebase and Vector Search the backups are chosen in `config/workspace.yaml` `services.*`. |
# MAGIC | **Access: mlflow experiment** missing | `config/workspace.yaml` `experiment` | Ask for CAN MANAGE on the folder, or set `experiment` to a folder you own. |
# MAGIC | **Code** row, host / ID / e-mail | the file and line shown | Remove the value or move it into `config/workspace.yaml`. |
# MAGIC
# MAGIC **Then:** edit the file, re-run **Step 1** (so the doctor re-reads the file), then the cells you changed, then Part D. When **nothing is MISSING**, continue with
# MAGIC notebook 00 (setup), whose step 0b repeats the access check right before anything is created.
# MAGIC
# MAGIC *Related:* command line `lighthouse platform doctor` (same checks, run from a terminal), the **Doctor** page in the app (same report; it checks as the account the app is signed in with),
# MAGIC `docs/deployment-runbook.md` (the full client set-up), `docs/spec-workspace-v2.md` Track C (why the doctor exists).
