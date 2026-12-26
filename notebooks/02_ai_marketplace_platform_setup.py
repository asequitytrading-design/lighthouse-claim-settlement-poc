# Databricks notebook source
# MAGIC %md
# MAGIC # AI Marketplace platform: setup and verification
# MAGIC
# MAGIC Builds and checks the Unity Catalog data platform of the AI Marketplace
# MAGIC (`docs/ai-marketplace-platform.md`, ADR-012 and ADR-013). **Synthetic data only.**
# MAGIC
# MAGIC | Step | What it proves |
# MAGIC |---|---|
# MAGIC | 1 workspace | identity, catalog and SQL warehouse work |
# MAGIC | 2 migrations | Alembic upgrades the platform schemas to the head revision |
# MAGIC | 3 objects | every table and view exists |
# MAGIC | 4 catalog | `config/model_catalog.yaml` is synced into `ai_marketplace.model_catalog` (type-2 history) and the rate card into `model_price` |
# MAGIC | 5 gateway | each approved/candidate model answers through **Unity Gateway**, with request tags |
# MAGIC | 6 knowledge | synthetic examiner guidance is chunked and embedded through the gateway |
# MAGIC | 7 vectors | Mosaic AI Vector Search endpoint + Delta Sync index answer a gateway-embedded query |
# MAGIC | 8 dashboard | the usage views show today's calls (gateway usage rows arrive later) |
# MAGIC
# MAGIC Run it from the bundle's workspace files (`databricks bundle deploy`) or a Git folder, so
# MAGIC `src/` and `config/` sit next to `notebooks/`. Re-running is safe: every step is idempotent.

# COMMAND ----------

# MAGIC %pip install --quiet "alembic>=1.13,<2" "databricks-sqlalchemy>=2.0.8,<3" "databricks-vectorsearch>=0.57" "openai>=1.0" "pyyaml>=6"

# COMMAND ----------

dbutils.library.restartPython()

# COMMAND ----------

import sys
from pathlib import Path

PROJECT = Path.cwd().parent  # notebooks run with cwd = the notebook folder
sys.path.insert(0, str(PROJECT / "src"))

from databricks.sdk import WorkspaceClient

from lighthouse_poc.config import load_profile
from lighthouse_poc.notebook_support import notebook_profile
from lighthouse_poc.logging_config import configure_logging
from lighthouse_poc.platform.naming import PlatformNames, dev_prefix

logger = configure_logging()
me = WorkspaceClient().current_user.me().user_name

dbutils.widgets.text("catalog", "workspace")
dbutils.widgets.text("schema_prefix", dev_prefix(me))  # personal dev schemas; "" for shared
dbutils.widgets.text("warehouse_id", "")  # empty: first available warehouse
dbutils.widgets.text("vector_search_endpoint", "lighthouse-vs")
dbutils.widgets.dropdown("apply_migrations", "true", ["true", "false"])
dbutils.widgets.dropdown("vector_search", "true", ["true", "false"])
dbutils.widgets.dropdown("environment", "dev", ["dev", "ci", "prod"])

import os

os.environ["LIGHTHOUSE_CATALOG"] = dbutils.widgets.get("catalog").strip()
os.environ["LIGHTHOUSE_PLATFORM_PREFIX"] = dbutils.widgets.get("schema_prefix").strip()
os.environ["DATABRICKS_WAREHOUSE_ID"] = dbutils.widgets.get("warehouse_id").strip()
os.environ["LIGHTHOUSE_VS_ENDPOINT"] = dbutils.widgets.get("vector_search_endpoint").strip()
os.environ.setdefault("DATABRICKS_HOST", WorkspaceClient().config.host)

profile = load_profile(notebook_profile())
names = PlatformNames(profile.platform.catalog, profile.platform.schema_prefix)
print("Schemas:", ", ".join(f"{names.catalog}.{s}" for s in names.schemas))

# COMMAND ----------

# MAGIC %md
# MAGIC ## Migrations: what will run
# MAGIC Revisions live in `src/lighthouse_poc/platform/alembic/versions`. Review the SQL first
# MAGIC (the same as `lighthouse platform db sql`), then the next cell applies it.
# MAGIC
# MAGIC | Revision | Adds |
# MAGIC |---|---|
# MAGIC | 0001_platform_baseline | marketplace, observability and knowledge schemas, tables and views |
# MAGIC | 0002_invocation_served_model | `model_invocation.served_model` (backfilled) |
# MAGIC | 0003_model_cost | rate card and cost views |
# MAGIC | 0004_gateway_usage_copy | `gateway_usage` (synced copy with request tags) |
# MAGIC | 0005_claims_data | synthetic claims data and the copilot's tool function |
# MAGIC | 0006_app_config | live switches of the demo app |
# MAGIC | 0007_eval_dataset_change | change notes of evaluation datasets edited in the app |
# MAGIC | 0008_eval_dataset_snapshot | own snapshots of evaluation dataset versions (R13 DatasetStore) |
# MAGIC | 0009_agent_registry | Agent Registry: `agent`, `agent_version`, `agent_tool`; the Claims Copilot as the default entry (ADR-026) |
# MAGIC | 0010_access_control | Access control: `organization`, `principal`, `principal_identity`, `role_binding`, `idp_group_mapping`, `org_resource`, `auth_session`, `access_audit`; `org_id` on use cases, agents, decisions, dataset changes, runs and usage; existing rows join the org AgenticPlatform (ADR-028) |
# MAGIC | 0011_org_self_approval | `organization.self_approval` (`allowed` \| `blocked`): may authors approve their own prompt versions; existing organizations get `allowed` (ADR-029) |
# MAGIC | 0012_use_case_experiment | `use_case.experiment_id`, `managed`, `label`, `variables`, `output_fields`, `gate_settings`: a use case is an MLflow experiment; existing rows unchanged (ADR-030) |
# MAGIC | 0013_scorer_versions | `scorer`, `scorer_version`: references to scorer files (key, SHA-256, status, author, decision); the files are in the scorer store of the profile (ADR-030) |
# MAGIC | 0014_scorer_review | `scorer_version.check_status`, `check_summary`, `check_model`, `checked_at`, `decision_note`: the check a scorer passed before approval; no existing row changed (ADR-030) |
# MAGIC | 0015_eval_config | `eval_config`: saved evaluation selections (dataset version, scorer versions, prompts, models); `eval_run.config_id` and `scorers`, NULL for earlier runs (ADR-030) |
# MAGIC | 0016_agent_marketplace | Agent Registry Marketplace: the agents configured in `config/evals/*.yaml` (`agent:` blocks; Claim Intake Triage and Claim Evidence Request) as rows of `agent`, `agent_version`, `agent_tool`, inserted when missing; data only, no table changed (ADR-031) |
# MAGIC | 0017_model_names | Logical model names without the `claims-` prefix (`small`, `medium`, `judge`, ...) in every row that holds one; data only, no price, score or token count changed |
# MAGIC | 0018_studio_use_case | The studio's two agents belong to one use case, `use_case_studio` (a use case can have several prompts); data only |
# MAGIC | 0019_retire_scd2 | Agents and prompts are retired, never deleted: `agent` and `org_resource` keep SCD2 history (`is_active`, `retired_at`, `valid_from`, `valid_to`, `is_current`; keys add `valid_from`) (ADR-037) |
# MAGIC | 0020_prompt_release | New table `prompt_release`: the published prompt each agent runs (slot current) and the one before it (slot previous), SCD2; filled by `lighthouse platform releases sync` and on every publish (ADR-038) |
# MAGIC | 0021_use_case_scd2 | Use cases are retired, never deleted: `use_case` keeps SCD2 history (`is_active`, `retired_at`, `valid_from`, `valid_to`, `is_current`) (ADR-037) |
# MAGIC | 0022_gateway_agent | New table `gateway_agent`: what was set up in the AI gateway for each agent, and the ID of its key (never the key); empty where the gateway is managed elsewhere (ADR-039) |
# MAGIC | 0023_gateway_usage_agent | Columns `agent_id` and `prompt_name` on `gateway_usage`, shown by `v_gateway_usage` and `v_model_call_cost`; no existing row changes (ADR-039) |
# MAGIC | 0024_gateway_model | New table `gateway_model` (changes of the model behind a gateway alias) and column `gateway_agent.allowed_models`; no existing row changes (ADR-039) |
# MAGIC | 0025_gateway_agent_stop | Columns `stopped_at`, `stopped_by` and `stop_reason` on `gateway_agent`; no existing row changes (ADR-039) |
# MAGIC | 0027_model_alias | Table `model_alias`; removed again by 0029 |
# MAGIC | 0028_default_org_name | The default organization is shown as *Platform Team* (data only; its ID `agenticplatform` stays) |
# MAGIC | 0029_model_catalog_edit | Models and prices edited in the app: `gateway_route`, `gateway_model` and `edited_by` on `model_catalog`, `edited_by` on `model_price`; `model_alias` is dropped (ADR-041) |
# MAGIC | 0030_gateway_connection | New table `gateway_connection` (the Kong connection entered in the app); empty until one is saved (ADR-042) |
# MAGIC | 0032_prompt_scorer_studio | The agent *Scorer Studio* is shown as *Prompt Scorer Studio* (data only; its ID `studio_scorers` stays) |
# MAGIC | 0033_resource_share | New table `resource_share`: who a prompt is shared with; empty until somebody shares one (ADR-043) |
# MAGIC | 0034_org_name_key | New column `organization.name_key`, filled from the names: organization names become unique across the platform (a duplicate is reported in the log, never renamed; an administrator renames one and re-runs) |
# MAGIC | 0035_people | New column `principal.email_key` (e-mail addresses unique across the platform; a shared address is logged, never merged); `disabled` becomes `suspended`; every person gets a home organization (Platform Team when they have a role there, else their oldest role's); people can be added before their first sign-in (ADR-044) |
# MAGIC | 0037_job_limit | New table `job_limit`: background-job limits set by superadmins on the *Job limits* page; empty until one is saved, so the deployment's limits count (ADR-051). |
# MAGIC | 0038_model_notice | New table `model_notice`: a provider's announcement that a model is deprecated or ends, recorded on the Catalog tab of *Model Management*; empty until one is recorded, nothing is retired by a notice (MM1). |
# MAGIC | 0041_model_upgrade | New tables `model_upgrade` and `model_upgrade_item`: one organization's replacement of a model and its prompts with the two evaluation runs; empty until a developer starts an upgrade (MM3, ADR-055). |
# MAGIC | 0040_model_assessment | New tables `model_parameter` (what a model is measured against, with the starter set), `model_assessment` and `model_assessment_result`; not read until a person starts an assessment (MM10, ADR-061). |
# MAGIC | 0039_model_register | New tables `model_register` (which models may be used, with history) and `model_decision`; three columns on `model_catalog` (register entry, version, platform); empty, and not read while `model_register.mode` is `off` (MM8, ADR-054). |
# MAGIC
# MAGIC The operational store for background jobs (Postgres only: Lakebase in the POC phase, ADR-048) has its own chain in
# MAGIC `src/lighthouse_poc/platform/alembic_ops/versions`, applied by the cell *Operational store* below:
# MAGIC
# MAGIC | Revision | Adds |
# MAGIC |---|---|
# MAGIC | ops_0001 | Schema `lighthouse_ops` with `job` (one row per background action: kind, organization, person, status, progress, notice, result reference; dedupe key unique per kind) and `job_event` (its progress lines, no prompt text); then `pgq upgrade` adds PgQueuer's queue tables (prefix `lh_`) |
# MAGIC | ops_0002 | `schedule_run`: one row per worker schedule (gateway check, Kong usage collection), so exactly one worker runs each round and never while the last one still runs; when each last ran and how it ended (`ok` or the error's type) |
# MAGIC | ops_0003 | Index `job_resource` on `job` (resource type and ID, kind, newest first): the registry asks whether a prompt version is being evaluated before it retires it, and the results page reads a run's traces from its newest `eval.traces` job (Q6) |
# MAGIC | ops_0004 | The access tables (`organization`, `principal`, `principal_identity`, `role_binding`, `idp_group_mapping`, `auth_session`, `access_audit`), empty: used only when the profile says `access.store: ops` (PF8, ADR-047); `lighthouse access store move` copies the rows from the platform store |
# MAGIC | ops_0005 | The index of prompts and experiments: `prompt_index`, `prompt_version_index` (status, aliases, tags, change note, author, review, retirement and the names of the variables, never the template), `experiment_index` and `index_state` (the last complete check, and a mark per prompt whose change was not read back); MLflow stays the source, the worker's check keeps the index equal to it (PF12, ADR-063) |
# MAGIC
# MAGIC **Upgrading a workspace that is already set up** (new revisions in a release): run the cells
# MAGIC down to *Apply pending migrations*, which applies only what is missing and prints the
# MAGIC restore points; the full verification below is optional then. Apply the migrations
# MAGIC **with or before** deploying the bundle that ships them: while the schema is behind the
# MAGIC code's head revision the app records no usage or platform rows (it fails safe).
# MAGIC CLI equivalent: `lighthouse --profile databricks platform db upgrade --prefix <prefix>`.

# COMMAND ----------

from lighthouse_poc.platform.migrations import SchemaMigrator
from lighthouse_poc.platform.runtime import warehouse_engine

engine = warehouse_engine(profile, names, logger)
migrator = SchemaMigrator(names, logger, engine=engine)
print("Revisions:", " -> ".join(r.revision for r in migrator.revisions()))
print("Applied:  ", ", ".join(migrator.current()) or "base (not migrated yet)")
print(
    migrator.offline_sql(start=(migrator.current() or [None])[0])
    if migrator.current() != migrator.heads()
    else "Up to date: nothing to run."
)

# COMMAND ----------

# MAGIC %md
# MAGIC ## Apply pending migrations
# MAGIC Upgrades to the head revision (no-op when up to date). Each upgrade records restore points;
# MAGIC the printed `RESTORE TABLE` statements undo it (CLI: `lighthouse platform db restore-sql <run>`).

# COMMAND ----------

if dbutils.widgets.get("apply_migrations") == "true" and migrator.current() != migrator.heads():
    before = migrator.current()
    run_id = migrator.upgrade("head")
    print(f"Upgraded {', '.join(before) or 'base'} -> {', '.join(migrator.current())} (migration run {run_id})")
    print("\n".join(migrator.restore_statements(run_id)) or "No restore points (new tables only).")
else:
    print("Applied:", ", ".join(migrator.current()) or "base", "| head:", ", ".join(migrator.heads()))

# COMMAND ----------

# MAGIC %md
# MAGIC ## Operational store
# MAGIC Background jobs (ADR-048): our `ops_*` revisions, then PgQueuer's own upgrade; both are idempotent. Without a store
# MAGIC (`ops_store.kind: none`, the default until the worker is wired) this reports SKIPPED and changes nothing.
# MAGIC CLI: `lighthouse --profile databricks platform ops upgrade` (and `... platform ops status`).

# COMMAND ----------

from lighthouse_poc.platform.ops_store import OpsMigrator, OpsStore, ops_status

ops = OpsStore.configured(profile.ops_store)
if ops is not None and dbutils.widgets.get("apply_migrations") == "true":
    run_id = OpsMigrator(ops, logger).upgrade("head")
    print(f"Operational store upgraded (migration run {run_id})")
print("Operational store:", (status := ops_status(profile.ops_store, logger)).status, "-", status.detail)

# COMMAND ----------

# MAGIC %md
# MAGIC Hand each agent its published prompt (`prompt_release`, revision 0020, ADR-038). Re-runnable; publishing in the
# MAGIC app does the same for the agents of one prompt. CLI: `lighthouse --profile databricks platform releases sync`.

# COMMAND ----------

if migrator.current() == migrator.heads():
    from lighthouse_poc.platform.prompt_release import sync_for_profile

    status, count, table = sync_for_profile(profile, logger)
    print(f"Released {count} published prompts to their agents in {table}: {status}")
else:
    print("Skipped: the schema is not at head yet, so prompt_release may not exist.")

# COMMAND ----------

# MAGIC %md
# MAGIC ## Run all verification steps

# COMMAND ----------

from lighthouse_poc.platform.verification import SetupVerifier

report = SetupVerifier(profile, names, engine, logger, environment=dbutils.widgets.get("environment")).run(
    migrate=dbutils.widgets.get("apply_migrations") == "true", vectors=dbutils.widgets.get("vector_search") == "true"
)
display(spark.createDataFrame(report.rows()))

# COMMAND ----------

# MAGIC %md
# MAGIC ## Look at the results
# MAGIC The model catalog, today's usage (our events joined with `system.ai_gateway.usage`) and the
# MAGIC migration restore points. Gateway usage rows usually appear after some delay: re-run this
# MAGIC cell later and `gateway_confirmed` fills in.

# COMMAND ----------

mkt, obs = f"{names.catalog}.{names.marketplace}", f"{names.catalog}.{names.observability}"
display(
    spark.sql(
        f"SELECT model_key, task, status, roles, model_service, embedding_dimensions, verified_on "
        f"FROM {mkt}.v_model_catalog_current ORDER BY task, status, model_key"
    )
)
display(
    spark.sql(
        f"SELECT * FROM {obs}.v_model_usage_daily WHERE event_date >= current_date() - 1 "
        f"ORDER BY event_date DESC, calls DESC"
    )
)
display(
    spark.sql(
        f"SELECT migration_run_id, intent, count(*) AS tables, max(recorded_at) AS recorded_at "
        f"FROM {mkt}.schema_migration_audit GROUP BY 1, 2 ORDER BY recorded_at DESC LIMIT 10"
    )
)

# COMMAND ----------

# MAGIC %md
# MAGIC ## Optional: prove a migration round trip
# MAGIC Downgrade the newest revision (`0041_model_upgrade`: drops the upgrades and their items; then `0040_model_assessment`: drops the parameters, assessments and results; then `0039_model_register`: drops the model register and its decisions and the three register columns of the catalog; then `0038_model_notice`: drops the table of model notices; then `0037_job_limit`: drops the table of job limits set in the app; then `0035_people`: drops the comparison form of e-mail addresses and its unique index, and turns invited and suspended people into disabled ones; run it only on a fresh setup), then upgrade again. Restore points for the downgrade are printed. The rate card is re-loaded from `config/model_pricing.yaml` as well,
# MAGIC since reference data comes back from its source, not from a migration.

# COMMAND ----------

dbutils.widgets.dropdown("demo_round_trip", "false", ["true", "false"])
if dbutils.widgets.get("demo_round_trip") == "true":
    down_run = migrator.downgrade("-1")
    print("After downgrade:", migrator.current())
    print("\n".join(migrator.restore_statements(down_run)))
    migrator.upgrade("head")
    print("After upgrade:  ", migrator.current())
    from lighthouse_poc.platform.model_catalog import load_model_catalog
    from lighthouse_poc.platform.pricing import RateCardSync, load_rate_card

    rates = RateCardSync(names, logger).sync(engine, load_rate_card(models=load_model_catalog()))
    print("Rate card re-loaded:", rates, "rows")

# COMMAND ----------

engine.dispose()
assert report.passed, "Setup NOT verified: see the FAIL rows above"
print("Setup verified.")
