# Databricks notebook source
# MAGIC %md
# MAGIC # Workspace setup for the Lighthouse demo (no laptop CLI needed)
# MAGIC The notebook route of `docs/deployment-runbook.md`: run it from the project folder in the
# MAGIC workspace (so `src/`, `config/` and `data/` sit next to `notebooks/`). Synthetic data only.
# MAGIC
# MAGIC | Step | Cell | What it does | When |
# MAGIC |---|---|---|---|
# MAGIC | 0 | Settings | catalog, schema prefix, SQL warehouse | always |
# MAGIC | 0a | Doctor | compares `config/workspace.yaml` with this workspace and reports the access you have and lack, what differs, and what to ask the admin for; writes `doctor-out/` (read-only) | always first; stops while something is MISSING |
# MAGIC | 0b | Access check | lists every permission or feature the setup needs that is missing, with the exact request for the workspace admin (read-only) | always first; stops here when something is MISSING |
# MAGIC | 1 | Platform | migrations (schemas, synthetic claims, MCP tool function, app config, Agent Registry, access control, organization self-approval setting, use cases as experiments, scorer versions and their review, evaluation configurations, Agent Registry Marketplace agents), model catalog + rates, knowledge base, Vector Search index, end-to-end check | before the first deploy (Vector Search: 10-20 min the first time); **re-run before deploying a release with new migrations** (applies only the missing revisions, e.g. 0011; also the operational store's `ops_*` revisions, SKIPPED without a store) |
# MAGIC | 2 | Bundle variables | writes the bundle variables file from `config/workspace.yaml`; finds or creates the claims Genie space only when the `genie` widget is true | before the first deploy |
# MAGIC | 3 | App grants | grants the app's service principal access (Unity Catalog, experiment; authoring from the app) | **after** the first bundle deploy |
# MAGIC | 4 | Demo data | imports the seed pack shipped in the build (`seed/demo`): prompts with versions and review status, evaluation datasets with history, evaluation runs, release decisions, app settings | after step 3; the app is ready to use afterwards |
# MAGIC
# MAGIC Every step is idempotent: re-running is safe. The bundle deploy between steps 2 and 3 is the
# MAGIC workspace's **Deployments** panel (or `databricks bundle deploy -t dev`), see
# MAGIC `docs/deployment-runbook.md`.

# COMMAND ----------

# MAGIC %pip install --quiet "databricks-sdk>=0.95" "mlflow[databricks]>=3.18,<4" "openai>=1.0" "pyyaml>=6" "alembic>=1.13,<2" "databricks-sqlalchemy>=2.0.8,<3" "databricks-vectorsearch>=0.57"

# COMMAND ----------

dbutils.library.restartPython()

# COMMAND ----------

# Step 0: settings
import json
import os
import sys
from pathlib import Path

PROJECT = Path.cwd().parent  # notebooks run with cwd = the notebook folder
sys.path.insert(0, str(PROJECT / "src"))

from databricks.sdk import WorkspaceClient

from lighthouse_poc.cli import main as lighthouse
from lighthouse_poc.notebook_support import notebook_profile
from lighthouse_poc.platform.naming import dev_prefix

w = WorkspaceClient()
me = w.current_user.me().user_name

dbutils.widgets.text("catalog", "workspace")  # a catalog you may create schemas in
dbutils.widgets.text("schema_prefix", dev_prefix(me))  # same default as the bundle's dev target
dbutils.widgets.text("warehouse_id", "")  # empty: first available SQL warehouse
dbutils.widgets.text("app_name", "lighthouse-demo-dev")
dbutils.widgets.dropdown("vector_search", "false", ["true", "false"])  # off in the client demo (docs/feature-flags.md)
dbutils.widgets.dropdown("genie", "false", ["true", "false"])  # off in the client demo (docs/feature-flags.md)
dbutils.widgets.dropdown("seed_demo_data", "true", ["true", "false"])

CATALOG = dbutils.widgets.get("catalog").strip()
PREFIX = dbutils.widgets.get("schema_prefix").strip()
WAREHOUSE = dbutils.widgets.get("warehouse_id").strip()
os.environ.setdefault("DATABRICKS_HOST", w.config.host)
PROFILE = notebook_profile()  # databricks-serving: no gateway (ADR-027)
COMMON = ["--catalog", CATALOG, "--prefix", PREFIX] + (["--warehouse", WAREHOUSE] if WAREHOUSE else [])
print(f"project {PROJECT}\ncatalog {CATALOG} | prefix {PREFIX!r} | warehouse {WAREHOUSE or '(first available)'}")

# COMMAND ----------

# Step 0a: setup doctor (read-only). Compares config/workspace.yaml with this workspace and reports the access
# you have and lack, the values to replace (file:line) and the requests for the workspace admin. The report
# and suggested values are written to doctor-out/ (never committed or shipped). Re-run after every fix.
doctor = [
    "--profile",
    PROFILE,
    "platform",
    "doctor",
    *COMMON,
    "--app-name",
    dbutils.widgets.get("app_name").strip(),
    "--prompt-schema",
    f"{PREFIX}lighthouse",
    "--out-dir",
    os.path.join(str(PROJECT), "doctor-out"),
]
if lighthouse(doctor) != 0:
    raise RuntimeError(
        "Doctor: something is MISSING or differs from config/workspace.yaml. Replace the values "
        "listed above (see doctor-out/workspace.suggested.yaml), send the 'Ask the workspace "
        "administrator' list to the client's admin, then re-run this cell."
    )

# COMMAND ----------

# Step 0b: access check (read-only). MISSING lines come with the exact request for the workspace admin;
# UNKNOWN lines are verified when their step runs. Re-run after the admin has granted access.
access = [
    "--profile",
    PROFILE,
    "platform",
    "access-check",
    *COMMON,
    "--app-name",
    dbutils.widgets.get("app_name").strip(),
    "--prompt-schema",
    f"{PREFIX}lighthouse",
]
if lighthouse(access) != 0:
    raise RuntimeError(
        "Access check: something the setup needs is MISSING. Send the 'Ask the workspace "
        "administrator' list above to the client's admin, then re-run this cell."
    )

# COMMAND ----------

# Step 1: platform (migrations, model catalog, knowledge, vectors, verification)
verify = ["--profile", PROFILE, "platform", "verify", *COMMON]
if dbutils.widgets.get("vector_search") == "false":
    verify.append("--no-vectors")
assert lighthouse(verify) == 0, "platform verify failed: see the report above"
assert lighthouse(["--profile", PROFILE, "platform", "models", "sync", *COMMON]) == 0
# Operational store for background jobs (ADR-048): our revisions (ops_0001 job tables, ops_0002 schedule_run for the
# worker schedules, ops_0004 the access tables used with access.store ops, ops_0005 the prompt index ...), then PgQueuer's own upgrade. Without a
# store (ops_store.kind none, the default until the worker is wired) it prints SKIPPED and changes nothing.
assert lighthouse(["--profile", PROFILE, "platform", "ops", "upgrade"]) == 0, "operational store upgrade failed"
# The default superadmin (UM-D8): LIGHTHOUSE_BOOTSTRAP_SUPERADMINS=email:<address> from the environment's secret
# configuration (never in git). Platform Team (revision 0010) and that person, invited, holding superadmin; the account
# links at their first sign-in. Re-runnable: prints "created" or "already there", never the address.
if os.environ.get("LIGHTHOUSE_BOOTSTRAP_SUPERADMINS", "").strip():
    os.environ["LIGHTHOUSE_CATALOG"], os.environ["LIGHTHOUSE_PLATFORM_PREFIX"] = CATALOG, PREFIX
    assert lighthouse(["--profile", PROFILE, "access", "bootstrap"]) == 0, "default superadmin not installed"
else:
    print("LIGHTHOUSE_BOOTSTRAP_SUPERADMINS is not set: the first superadmin is made at their first sign-in")

# COMMAND ----------

# Step 2: bundle variables (read by `databricks bundle deploy -t dev`) from config/workspace.yaml, plus the
# Genie space only when the genie widget is true. The file with every required field: docs/required-config.md
from lighthouse_poc.config import load_profile
from lighthouse_poc.platform.connection import resolve_warehouse
from lighthouse_poc.platform.naming import PlatformNames
from lighthouse_poc.platform.workspace_config import bundle_variables, load_workspace_config
from lighthouse_poc.logging_config import configure_logging

os.environ["LIGHTHOUSE_CATALOG"], os.environ["LIGHTHOUSE_PLATFORM_PREFIX"] = CATALOG, PREFIX
warehouse_id = resolve_warehouse(w, WAREHOUSE or None)
load_profile(PROFILE)  # validates the profile on this workspace
overrides = bundle_variables(load_workspace_config(), CATALOG, warehouse_id)
if dbutils.widgets.get("genie") == "true":
    from lighthouse_poc.platform.genie import GenieSpaces

    space = GenieSpaces(w, configure_logging()).ensure(PlatformNames(CATALOG, PREFIX), warehouse_id, None)
    overrides["genie_space_id"] = space.space_id
    print(f"Genie space {space.title}: {space.space_id} ({'created' if space.created else 'existing'})")
else:
    print("genie = false: no Genie space (the agents feature is off)")
target = PROJECT / ".databricks" / "bundle" / "dev" / "variable-overrides.json"
target.parent.mkdir(parents=True, exist_ok=True)
target.write_text(json.dumps(overrides, indent=2))
print(f"wrote {target}:\n{json.dumps(overrides, indent=2)}")

# COMMAND ----------

# Step 3 (after the first bundle deploy): grant the app's service principal access
app = w.apps.get(dbutils.widgets.get("app_name").strip())
principal = app.service_principal_client_id
print(f"app {app.name} runs as service principal {principal}")
assert (
    lighthouse(
        [
            "--profile",
            PROFILE,
            "platform",
            "app",
            "grants",
            *COMMON,
            "--principal",
            principal,
            "--prompt-schema",
            f"{PREFIX}lighthouse",
            "--authoring",
        ]
    )
    == 0
)

# COMMAND ----------

# Step 3b (after the first bundle deploy, with Lakebase): the app's service principal as a Lakebase role that owns its
# conversation schema and may run jobs (X-71). Without it the app keeps conversations in a temporary file and loses
# them at every restart. Run by a person who may manage the Lakebase project; re-runnable.
lakebase_project = load_workspace_config().lakebase_project
if lakebase_project and not lakebase_project.startswith("<"):
    assert lighthouse(["--profile", PROFILE, "platform", "lakebase", "grant-app", "--app", app.name, "--apply"]) == 0
    lighthouse(["--profile", PROFILE, "platform", "lakebase", "check", "--app", app.name])  # read-only report
else:
    print("no Lakebase project in config/workspace.yaml: skipped (the app keeps conversations in SQLite)")

# COMMAND ----------

# Step 4: demo data from the seed pack in the build (seed/demo; synthetic only, people shown as
# "lighthouse-seed"). Existing prompts, datasets, runs and rows are kept: re-running adds only what is missing.
if dbutils.widgets.get("seed_demo_data") == "true":
    seed = [
        "--profile",
        PROFILE,
        "platform",
        "seed",
        "import",
        *COMMON,
        "--dir",
        str(PROJECT / "seed" / "demo"),
        "--app-name",
        dbutils.widgets.get("app_name").strip(),
        "--prompt-schema",
        f"{PREFIX}lighthouse",
    ]
    assert lighthouse(seed) == 0, "seed import incomplete: see the FAIL lines above"
else:
    print("seed_demo_data = false: no demo data imported")
