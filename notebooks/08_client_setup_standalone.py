# Databricks notebook source
# MAGIC %md
# MAGIC # Client workspace setup, standalone (all values hard-coded in cell 3)
# MAGIC The steps that set up a workspace for the Lighthouse demo scope: **prompt registry, evaluations, observability,
# MAGIC Lakebase and scorers** in a Databricks App. Switched off (Genie, Vector Search, agents, gateway) and not set up here.
# MAGIC
# MAGIC **No config file is read for the values below.** Everything that differs per workspace is typed once in cell 3
# MAGIC (the `CONFIG` dictionary) and handed to the code as environment variables. What the code still reads from the repository
# MAGIC is structure, not workspace values: the profile `config/profiles/databricks-serving.yaml` (its `${VAR:-default}` entries
# MAGIC are overridden by the variables set here) and `config/workspace.yaml` (placeholders are ignored when `CONFIG` sets the value).
# MAGIC
# MAGIC | Cell | Step | Changes the workspace? |
# MAGIC |---|---|---|
# MAGIC | 3 | Hard-coded settings and a check that none is still `<FILL>` | no |
# MAGIC | 5 | Who am I, catalog, warehouse, serving endpoints, Lakebase, experiment folder: pre-flight | no (read-only) |
# MAGIC | 6 | One tiny call to each serving endpoint | no (3 small model calls) |
# MAGIC | 7 | Prompt schema and MLflow experiment | yes (idempotent) |
# MAGIC | 8 | Platform tables: migrations 0001 to head, model catalog and rates | yes (idempotent) |
# MAGIC | 9 | Lakebase: `CREATE EXTENSION vector` (needs the instance owner) | yes, optional |
# MAGIC | 10 | Bundle variables file, then **you** run `databricks bundle deploy` (a notebook cannot run the CLI) | writes one local file |
# MAGIC | 11 | After the deploy: app grants and demo data (set `AFTER_DEPLOY = True`) | yes (idempotent) |
# MAGIC | 12 | Smoke checks | no |
# MAGIC
# MAGIC Every step is safe to re-run. Run the notebook from the project folder (so `src/`, `config/`, `seed/` sit next to `notebooks/`).
# MAGIC Synthetic data only. A human examiner makes all settlement decisions.

# COMMAND ----------

# MAGIC %pip install --quiet "mlflow[databricks]>=3.18,<4" "openai>=1.0" "pyyaml>=6" "alembic>=1.13,<2" "databricks-sqlalchemy>=2.0.8,<3" "databricks-agents>=1.13" "psycopg[binary]>=3.1"

# COMMAND ----------

dbutils.library.restartPython()

# COMMAND ----------

# Step 3: ALL settings, hard-coded. Replace every <FILL>. Nothing below this cell has to be edited.
CONFIG = {
    # --- workspace ---------------------------------------------------------------------------
    "host": "<FILL>",                    # https://<workspace>.cloud.databricks.com (no trailing slash)
    "catalog": "<FILL>",                 # an EXISTING catalog where you may CREATE SCHEMA, e.g. "workspace"
    "warehouse_id": "<FILL>",          # SQL warehouse id (SQL Warehouses -> your warehouse -> Connection details)
    "schema_prefix": "<FILL>",           # prefix of the ai_* schemas, ends with "_" (e.g. "dev_jane_") or "" for shared
    "prompt_schema": "<FILL>",           # schema for prompts, e.g. "lighthouse" (the bundle creates <prefix>lighthouse in dev)
    # --- app ----------------------------------------------------------------------------------
    "app_name": "<FILL>",                # Databricks App name the bundle creates, e.g. "lighthouse-demo-dev"
    "bundle_target": "dev",              # bundle target; the app is lighthouse-demo-<target>
    # --- MLflow ---------------------------------------------------------------------------------
    "experiment": "<FILL>",              # /Workspace/Users/<you>/lighthouse-claim-settlement-poc-uc-dev
    # --- Lakebase -------------------------------------------------------------------------------
    "lakebase_instance": "<FILL>",       # Lakebase instance or project name, e.g. "lighthouse-demo"
    "lakebase_database": "databricks_postgres",
    "lakebase_host": "",                 # optional: PGHOST of the instance; when set, cell 9 creates the vector extension
    "session_store": "lakebase",         # "lakebase", or "sqlite" when the workspace has no Lakebase
    # --- models: SERVING ENDPOINT NAMES (Serving -> endpoints), no gateway --------------------
    "endpoint_small": "databricks-claude-haiku-4-5",          # claims-small, e.g. databricks-gpt-oss-20b
    "endpoint_medium": "databricks-claude-haiku-4-5",         # claims-medium (default application model)
    "endpoint_judge": "databricks-claude-haiku-4-5",          # claims-judge (LLM judge); a different family from medium if possible
    # --- features ---------------------------------------------------------------------------------
    "features": "",                      # extra switches on top of config/features.yaml, e.g. "+playground"; "" = demo scope
}
PROFILE = "databricks-serving"           # direct serving endpoints: no Kong, no Unity Gateway (ADR-027)
AFTER_DEPLOY = False                     # set True and run cells 11-12 after `databricks bundle deploy`
RUN_MODEL_PROBE = True                   # cell 6 makes one tiny call to each endpoint
CREATE_EXTENSION = False                 # demo runs without pgvector (vector_search is off); set True only with owner rights

unfilled = sorted(k for k, v in CONFIG.items() if str(v).strip() == "<FILL>")
if unfilled:
    raise ValueError(f"Fill these in CONFIG first: {unfilled}")
for key in ("catalog",):
    import re
    if not re.fullmatch(r"[a-z][a-z0-9_]*", CONFIG[key]):
        raise ValueError(f"{key} must match ^[a-z][a-z0-9_]*$, got {CONFIG[key]!r}")
if CONFIG["schema_prefix"] and not CONFIG["schema_prefix"].endswith("_"):
    raise ValueError("schema_prefix must end with '_' (or be empty)")
print("settings ok:", {k: v for k, v in CONFIG.items() if k != "lakebase_host"})

# COMMAND ----------

# Hand the values to the code as environment variables (the profile reads them; nothing is read from a config file)
import json
import os
import sys
from pathlib import Path

PROJECT = Path.cwd().parent
sys.path.insert(0, str(PROJECT / "src"))

C = CONFIG
os.environ.update({
    "DATABRICKS_HOST": C["host"].rstrip("/"),
    "LIGHTHOUSE_PROFILE": PROFILE,
    "LIGHTHOUSE_CATALOG": C["catalog"],
    "LIGHTHOUSE_SCHEMA": C["prompt_schema"] if not C["schema_prefix"] else f"{C['schema_prefix']}{C['prompt_schema']}",
    "LIGHTHOUSE_PLATFORM_PREFIX": C["schema_prefix"],
    "LIGHTHOUSE_EXPERIMENT": C["experiment"],
    "DATABRICKS_WAREHOUSE_ID": C["warehouse_id"],
    "LIGHTHOUSE_APP_NAME": C["app_name"],
    "LIGHTHOUSE_ENVIRONMENT": C["bundle_target"],
    "LIGHTHOUSE_SESSION_STORE": C["session_store"],
    "LIGHTHOUSE_LAKEBASE_INSTANCE": C["lakebase_instance"],
    "LIGHTHOUSE_FEATURES": C["features"],
    "SERVING_SMALL_ENDPOINT": C["endpoint_small"],
    "SERVING_MEDIUM_ENDPOINT": C["endpoint_medium"],
    "SERVING_JUDGE_ENDPOINT": C["endpoint_judge"],
    "MLFLOW_DISABLE_AGENT_HINT": "1",
})
PROMPT_SCHEMA = os.environ["LIGHTHOUSE_SCHEMA"]
COMMON = ["--catalog", C["catalog"], "--prefix", C["schema_prefix"], "--warehouse", C["warehouse_id"]]

from databricks.sdk import WorkspaceClient
from lighthouse_poc.cli import main as lighthouse

w = WorkspaceClient()
RESULTS: dict[str, str] = {}


def record(step: str, status: str, detail: str = "") -> None:
    RESULTS[step] = status
    print(f"[{status}] {step}" + (f": {detail}" if detail else ""))


def sql(statement: str):
    """Run one statement on the configured warehouse and return its rows."""
    response = w.statement_execution.execute_statement(
        warehouse_id=C["warehouse_id"], statement=statement, wait_timeout="50s")
    state = response.status.state.value
    if state != "SUCCEEDED":
        raise RuntimeError(f"SQL {state}: {getattr(response.status.error, 'message', '')}")
    return (response.result.data_array if response.result else None) or []


print("environment set; project folder:", PROJECT)

# COMMAND ----------

# Step 5: pre-flight, read-only. Every failure below names what to fix or what to ask the workspace admin for.
me = w.current_user.me().user_name
record("identity", "OK", f"running as {me}")
if C["host"].rstrip("/") != str(w.config.host).rstrip("/"):
    record("host", "MISSING", f"CONFIG host {C['host']} is not the workspace this notebook runs in ({w.config.host})")
else:
    record("host", "OK")

try:
    w.catalogs.get(C["catalog"])
    record("catalog", "OK", C["catalog"])
except Exception as exc:
    record("catalog", "MISSING", f"{C['catalog']} not visible ({type(exc).__name__}). Ask the admin: "
           f"GRANT USE CATALOG, CREATE SCHEMA ON CATALOG {C['catalog']} TO `{me}`")

try:
    warehouse = w.warehouses.get(C["warehouse_id"])
    record("warehouse", "OK", f"{warehouse.name} ({warehouse.state.value if warehouse.state else '?'})")
except Exception as exc:
    record("warehouse", "MISSING", f"warehouse {C['warehouse_id']} not usable ({type(exc).__name__}). Ask for CAN USE")

try:
    visible = {e.name for e in w.serving_endpoints.list()}
    for label, name in (("small", C["endpoint_small"]), ("medium", C["endpoint_medium"]), ("judge", C["endpoint_judge"])):
        if name in visible:
            record(f"endpoint {label}", "OK", name)
        else:
            record(f"endpoint {label}", "MISSING", f"{name} not in Serving -> endpoints. Visible: {sorted(visible)[:8]}")
except Exception as exc:
    record("serving endpoints", "UNKNOWN", f"cannot list endpoints ({type(exc).__name__}); cell 6 verifies by calling them")

experiment_parent = C["experiment"].rsplit("/", 1)[0] or "/"
try:
    w.workspace.get_status(experiment_parent)
    record("experiment folder", "OK", experiment_parent)
except Exception as exc:
    record("experiment folder", "MISSING", f"{experiment_parent} not found ({type(exc).__name__}); use a folder you own")

lakebase_found = None
for label, path in (("project", f"/api/2.0/postgres/projects/{C['lakebase_instance']}"),
                    ("instance", f"/api/2.0/database/instances/{C['lakebase_instance']}")):
    try:
        w.api_client.do("GET", path)
        lakebase_found = label
        break
    except Exception:
        continue
if lakebase_found:
    record("lakebase", "OK", f"{C['lakebase_instance']} ({lakebase_found})")
elif C["session_store"] == "lakebase":
    record("lakebase", "MISSING", f"'{C['lakebase_instance']}' not found. Create it: Compute -> Lakebase -> Create, "
           "or set session_store to 'sqlite' and switch the lakebase feature off")
else:
    record("lakebase", "OK", "not used (session_store = sqlite)")

missing = [k for k, v in RESULTS.items() if v == "MISSING"]
if missing:
    raise RuntimeError(f"Pre-flight: MISSING {missing}. Fix the lines above, then re-run from cell 3.")

# COMMAND ----------

# Step 6: one tiny call to each endpoint (the same OpenAI-compatible route the app and the judges use)
if RUN_MODEL_PROBE:
    openai_client = w.serving_endpoints.get_open_ai_client()
    for label, name in (("small", C["endpoint_small"]), ("medium", C["endpoint_medium"]), ("judge", C["endpoint_judge"])):
        try:
            reply = openai_client.chat.completions.create(
                model=name, messages=[{"role": "user", "content": "Reply with the single word OK."}], max_tokens=64)
            record(f"model call {label}", "OK", f"{name} answered ({len(reply.choices)} choice)")
        except Exception as exc:
            record(f"model call {label}", "FAIL", f"{name}: {type(exc).__name__}. Ask for CAN_QUERY on the endpoint, "
                   "or pick another endpoint (the app can still run the mock model and databricks-managed-judge)")
else:
    print("RUN_MODEL_PROBE = False: skipped")

# COMMAND ----------

# Step 7: prompt schema (prompts live in Unity Catalog) and the MLflow experiment
import mlflow

sql(f"CREATE SCHEMA IF NOT EXISTS `{C['catalog']}`.`{PROMPT_SCHEMA}` COMMENT 'Lighthouse prompts (synthetic claim data only)'")
record("prompt schema", "OK", f"{C['catalog']}.{PROMPT_SCHEMA}")

mlflow.set_tracking_uri("databricks")
mlflow.set_registry_uri("databricks-uc")
experiment = mlflow.set_experiment(C["experiment"])
record("experiment", "OK", f"{C['experiment']} (id {experiment.experiment_id})")

# COMMAND ----------

# Step 8: platform tables. `verify` applies ALL Alembic revisions (0001 to head: the app refuses to write while the
# schema is behind head), creates <prefix>ai_marketplace / ai_observability / ai_knowledge / ai_claims and runs the
# end-to-end check. --no-vectors: Vector Search is off in this scope.
code = lighthouse(["--profile", PROFILE, "platform", "verify", *COMMON, "--no-vectors"])
record("platform verify", "OK" if code == 0 else "FAIL", "migrations applied, end-to-end check passed" if code == 0 else "see the report above")
code = lighthouse(["--profile", PROFILE, "platform", "models", "sync", *COMMON])
record("models sync", "OK" if code == 0 else "FAIL", "model catalog and rate card in <prefix>ai_marketplace")
assert RESULTS["platform verify"] == "OK" and RESULTS["models sync"] == "OK", "platform step failed: see the output above"

# COMMAND ----------

# Step 9 (optional): the pgvector extension in Lakebase. Needs the instance OWNER; the app creates its own schema and tables.
if CREATE_EXTENSION and C["session_store"] == "lakebase" and C["lakebase_host"]:
    import uuid
    import psycopg
    try:
        credential = w.database.generate_database_credential(request_id=str(uuid.uuid4()), instance_names=[C["lakebase_instance"]])
        with psycopg.connect(host=C["lakebase_host"], port=5432, dbname=C["lakebase_database"], user=me,
                             password=credential.token, sslmode="require", autocommit=True) as connection:
            connection.execute("CREATE EXTENSION IF NOT EXISTS vector")
            present = connection.execute("SELECT 1 FROM pg_extension WHERE extname = 'vector'").fetchone() is not None
        record("lakebase vector extension", "OK" if present else "FAIL")
    except Exception as exc:
        record("lakebase vector extension", "SKIPPED", f"{type(exc).__name__}: run `CREATE EXTENSION IF NOT EXISTS vector;` "
               "in the Lakebase SQL editor as the instance owner")
else:
    record("lakebase vector extension", "SKIPPED", "lakebase_host empty or sqlite session store: do it in the Lakebase SQL editor")

# COMMAND ----------

# Step 10: the bundle's variable file (the same values as CONFIG), then deploy from a terminal or the Deployments panel.
overrides = {
    "profile": PROFILE,
    "features": C["features"],
    "catalog": C["catalog"],
    "schema": C["prompt_schema"],
    "warehouse_id": C["warehouse_id"],
    "platform_prefix": C["schema_prefix"],
    "session_store": C["session_store"],
    "lakebase_instance": C["lakebase_instance"],
    "lakebase_database": C["lakebase_database"],
    "small_serving_endpoint": C["endpoint_small"],
    "medium_serving_endpoint": C["endpoint_medium"],
    "judge_serving_endpoint": C["endpoint_judge"],
}
target = PROJECT / ".databricks" / "bundle" / C["bundle_target"] / "variable-overrides.json"
target.parent.mkdir(parents=True, exist_ok=True)
target.write_text(json.dumps(overrides, indent=2))
print(f"wrote {target}\n{json.dumps(overrides, indent=2)}\n")
print("""NEXT (outside the notebook; a notebook cannot run the Databricks CLI):
  databricks bundle validate -t %(t)s
  databricks bundle deploy   -t %(t)s
  databricks bundle run lighthouse_demo -t %(t)s        # starts the app
Then set AFTER_DEPLOY = True in cell 3 and run cells 3, 4, 11 and 12.
Note: in the dev target the schema is prefixed per user by the bundle; if the deployed prompt schema differs
from %(s)s, set prompt_schema/schema_prefix to what `databricks bundle summary -t %(t)s` shows.""" % {"t": C["bundle_target"], "s": PROMPT_SCHEMA})

# COMMAND ----------

# Step 11 (after the deploy): the app's service principal gets its grants, then the demo data from the seed pack.
if AFTER_DEPLOY:
    app = w.apps.get(C["app_name"])
    principal = app.service_principal_client_id
    record("app found", "OK", f"{app.name} runs as {principal}")
    code = lighthouse(["--profile", PROFILE, "platform", "app", "grants", *COMMON,
                       "--principal", principal, "--prompt-schema", PROMPT_SCHEMA, "--authoring"])
    record("app grants", "OK" if code == 0 else "FAIL", "Unity Catalog grants, experiment CAN_EDIT (authoring)")
    code = lighthouse(["--profile", PROFILE, "platform", "seed", "import", *COMMON, "--dir", str(PROJECT / "seed" / "demo"),
                       "--app-name", C["app_name"], "--prompt-schema", PROMPT_SCHEMA])
    record("demo data", "OK" if code == 0 else "FAIL", "prompts with @champion, datasets, evaluation runs, decisions (idempotent)")
else:
    print("AFTER_DEPLOY = False: deploy the bundle first (cell 10), then set it True")

# COMMAND ----------

# Step 12: smoke checks of the five demo features (read-only)
if AFTER_DEPLOY:
    prefix = C["schema_prefix"]
    mkt, obs = f"`{C['catalog']}`.`{prefix}ai_marketplace`", f"`{C['catalog']}`.`{prefix}ai_observability`"
    # prompt registry: through MLflow, the source of truth
    try:
        import logging
        from lighthouse_poc.prompt_registry import MLflowPromptRegistry
        versions = MLflowPromptRegistry(logging.getLogger("setup")).versions(f"{C['catalog']}.{PROMPT_SCHEMA}.claim_settlement_review")
        record("prompt registry", "OK" if versions else "EMPTY", f"{len(versions)} version(s) of claim_settlement_review")
    except Exception as exc:
        record("prompt registry", "UNKNOWN", f"{type(exc).__name__}: check the Prompts tab of the workspace")
    for label, table in (("evaluations", f"{mkt}.eval_run"), ("scorer results", f"{mkt}.eval_case_result"),
                         ("observability rows", f"{obs}.model_invocation"), ("release decisions", f"{mkt}.release_decision")):
        try:
            record(label, "OK", f"{sql(f'SELECT count(*) FROM {table}')[0][0]} row(s) in {table}")
        except Exception as exc:
            record(label, "FAIL", f"{table}: {type(exc).__name__}")
    app = w.apps.get(C["app_name"])
    state = app.app_status.state.value if app.app_status else "?"
    record("app", "OK" if state == "RUNNING" else "UNKNOWN", f"{state}  {app.url}")
    print("\nOpen the app URL, then: Prompt Registry, Evaluations -> Run evaluation, Observability (incl. the Lakebase tab).")
    print("GET <app url>/api/health shows the feature map and the Lakebase status.")
else:
    print("AFTER_DEPLOY = False: skipped")

# COMMAND ----------

# Summary
print("\n".join(f"{status:8} {step}" for step, status in RESULTS.items()))
bad = [s for s, v in RESULTS.items() if v in ("MISSING", "FAIL")]
if bad:
    raise RuntimeError(f"Not everything passed: {bad}")
