# Vendor portability map

**Version 1.46.0 · 2026-12-26 · baseline: commit `b73759a`; R13 steps 1-6 done (Postgres is the second target); seed pack and access check (ADR-024)** (see the changelog at the end)

What would have to change if the platform moved from Databricks to AWS or Snowflake, with MLflow
staying the same. A living document: read it instead of re-assessing the codebase. Roadmap item
**R13** (docs/ledger.md) makes the platform portable through *ports*; every change that touches a
vendor service updates this map in the same commit (CLAUDE.md rule, ADR-021).

**Database (decided 2026-12-20):** Postgres is the platform's relational database, with **pgvector** (embeddings, semantic cache) and **PgQueuer** (background jobs). In the POC phase it runs on **Databricks Lakebase**; once the dev environment is ready it runs on **Amazon RDS for PostgreSQL**, as the target architecture (AWS + Databricks + Kong) says. Locally: `local-postgres`.

## How to read it

| Class | Meaning | Migration work |
|---|---|---|
| **P** Portable | No vendor dependency, or only through configuration (profiles, ADR-001) | none |
| **A** Adapt | Vendor-specific, but behind a seam that exists or is easy to add; a new implementation of the port | days per module |
| **R** Redesign | A vendor feature is part of the design (data model, SQL dialect, managed service semantics) | weeks; do it before migrating |
| **O** Optional | Vendor-only feature, capability-checked: reports SKIPPED elsewhere instead of failing | none to run; feature lost unless replaced |

**Targets:** Databricks (today) · AWS · Snowflake. **Constant:** MLflow (tracking, prompt registry,
evaluation, judges), the OpenAI-compatible model API, Postgres for app state. Equivalents below are
*candidates* to verify at migration time, not commitments.

**Today, by size:** about two thirds of the code (business logic, API, UI, agent loop, evaluation
engine, approval gate) is **P**. The coupling is concentrated in the platform data layer (SQL
dialect, system tables, Delta time travel), the agent tools (managed MCP servers), and hosting/auth.

## Ports (the seams platform code must go through)

| # | Port | Purpose | Databricks (today) | AWS candidate | Snowflake candidate | Seam today |
|---|---|---|---|---|---|---|
| 1 | **ModelGateway** | chat + embeddings, routing, limits | Unity Gateway (OpenAI-compatible), or direct Databricks serving endpoints (`gateway.kind: databricks_serving`, ADR-027) | Kong or LiteLLM in front of Bedrock | Kong in front of Cortex REST | **exists**: `GatewayChatClient`, profile `gateway.kind` |
| 2 | **UsageTagging** | attribute each call (use case, activity, run, case) | request-tag header to Unity Gateway | gateway headers / Kong plugins | gateway headers | **exists**: `request_tag_headers` for `unity_gateway` and `kong` |
| 3 | **UsageSource** | the gateway's own record of calls (tokens, status) | `system.ai_gateway.usage` (synced to `gateway_usage`) | gateway logs (Kong/Bedrock invocation logs → S3/CloudWatch) | gateway logs / account usage views | **exists**: `platform/usage_source.py` (`platform.usage_source`: `databricks_system_table` \| `none`); only the Databricks implementation and the 0003/0004 views name the system table |
| 4 | **PlatformStore** | platform tables, views, migrations | Databricks SQL warehouse, Delta, Unity Catalog | Postgres (RDS) or Redshift / Athena-Iceberg | Snowflake SQL | **exists**: named queries (`platform/queries.py`), writers and migrations through `platform/dialect.py` (`platform.dialect`: databricks \| postgres; snowflake queries only). Postgres proven end to end on a real database (`tests/test_postgres_platform.py`, profile `local-postgres`) |
| 5 | **DatasetStore** | evaluation datasets, versions, diff | MLflow managed-evals UC datasets + Delta `DESCRIBE HISTORY` / `VERSION AS OF` | MLflow OSS evaluation datasets + own snapshot tables | own tables (+ own snapshots) | **exists**: `platform/dataset_versions.py`: own snapshots in `eval_dataset_snapshot` (0008), refs `v<n>`; Delta time travel only as an optional Databricks extra (`d<n>`). Records: `platform.dataset_store` = `unity_catalog` (`api/datasets.py`) or `platform` (`platform/saved_datasets.py`: own tables are the source of truth, MLflow gets a copy; US6) |
| 6 | **PromptRegistry** | prompt versions, aliases, tags | MLflow registry on Unity Catalog (`databricks-uc`) | MLflow OSS registry (managed MLflow or self-hosted) | MLflow self-hosted | **exists**: `MLflowPromptRegistry` (UC quirks handled inside) |
| 7 | **TraceStore** | traces, assessments | MLflow + Unity Catalog trace tables (ADR-017) | MLflow (S3 artifacts / DB) | MLflow self-hosted | exists: falls back to MLflow storage with a warning |
| 8 | **ToolProvider** | agent tools over MCP | Databricks managed MCP (UC functions, Vector Search, Genie) | own MCP servers (ECS/Lambda) over Postgres/OpenSearch; Bedrock KB | Snowflake-hosted MCP / Cortex Search / Cortex Analyst | **exists**: `agents/tools/providers.py` (`platform.tool_provider`: `databricks_managed_mcp` \| `mcp_servers` + URLs); tool backends (UC functions, Vector Search, Genie) stay Databricks-shaped |
| 9 | **VectorIndex** | guidance retrieval | Mosaic AI Vector Search (self-managed embeddings via gateway) | OpenSearch / pgvector / Bedrock Knowledge Bases | Cortex Search | partial: retrieval logic portable, index client is Databricks |
| 10 | **TextToSQL** | portfolio questions | Genie space | a text-to-SQL service (e.g. QuickSight Q) or own | Cortex Analyst | to create (`platform/genie.py`) |
| 11 | **SessionStore** | chat sessions, semantic cache | Lakebase (Postgres + pgvector, OAuth token) | RDS Postgres + pgvector | a Postgres service | **exists**: Postgres contract; only Lakebase token code is vendor |
| 12 | **Identity** | who calls, who approves; workload auth | databricks-sdk unified auth; app service principal; forwarded user | IAM / OIDC (IAM Identity Center, Cognito) | Snowflake OAuth / key pair | partial: gateway auth pluggable (`build_auth`); user identity **exists**: `access/providers.py` (`platform.identity`: `dev` \| `databricks_apps` \| `oidc_header` (verified ALB JWT) \| `oidc` \| `none`), sessions in our own `auth_session` table (ADR-028); on-behalf-of credentials are R4 |
| 13 | **Hosting & jobs** | app, schedules, deploy | Databricks Apps, Asset Bundles, jobs, notebooks | ECS/App Runner, Terraform/CDK, Step Functions / MWAA | Snowpark Container Services, tasks | config only; deploy tooling per vendor |
| 14 | **Dashboards** | observability dashboard | Lakeview (`platform/dashboard.py`) + the app's Dashboard | the app's Dashboard (portable) / QuickSight | the app's Dashboard / Snowsight | app Dashboard portable once `v_model_call_cost` exists |
| 15 | **HumanReview** | labeling sessions | MLflow Review App (Databricks) | in-app review (Prompt Registry) | in-app review | O: capability-checked |
| 16 | **ScorerStore** | scorer files: write once, read | Unity Catalog volume through the Files API (`uc_volume`) | S3 (`s3`, create-only `IfNoneMatch`) | a stage, or S3 | **exists**: `platform/scorer_store.py`, chosen by `platform.scorer_store` / `scorer_root`; a local folder for development. Local tested for real, S3 and volume with fakes only |
| 17 | **GatewayAdmin** | agents and their keys in the gateway, set from the Agent Registry | none (Unity Gateway is managed in the workspace) | Kong Admin API (open source or paid) | Kong Admin API | **exists**: `platform/gateway_admin.py` (`gateway.admin.kind`: `kong` \| `none`, ADR-039) |
| 18 | **JobQueue** | background jobs: enqueue, pick, heartbeat, cancel; the operational store | Postgres on Lakebase (POC phase) with PgQueuer; our `job`/`job_event` tables in schema `lighthouse_ops` | Amazon RDS for PostgreSQL with PgQueuer (same code) | a Postgres service with PgQueuer | partial (Q1, Q2): the operational store (`platform/ops_store.py`, own Alembic chain `platform/alembic_ops`, `ops_store` profile section, `pgq upgrade` step); the port `jobs/queue.py` (`JobQueue`: enqueue on the caller's transaction; PgQueuer and in-memory adapters) and the job tables' adapter `jobs/store.py` (all job SQL in that one module). The worker (`src/lighthouse_worker`, Q3) picks, heartbeats and retries through PgQueuer's run loop (`engines.py`, the one module that uses PgQueuer's worker API) or the in-memory queue; it connects to the direct host (a `-pooler` host is refused; on Databricks found from the project, PF7) with a credential reused for 40 min and asked again after a refused connection (`OpsStore`, Q3b). On Databricks the worker runs embedded in the app or as the optional serverless job `resources/optional/worker.yml`. Live updates (Q4): every job change sends `pg_notify('<schema>_jobs', job_id)`; the API listens on one connection per process (`jobs/feed.py`) and polls when NOTIFY does not arrive. Vendor code: only the Lakebase token (as the SessionStore) Live updates (Q4) use NOTIFY on channel `<schema>_jobs` only once one has arrived (a pooler may accept `LISTEN` and drop notifications); until then the stream polls with backoff. |

## Module map

| Module | Class | Vendor dependency | Port | Notes |
|---|---|---|---|---|
| `prompts.py`, `rubric.py`, `review.py`, `agent.py` (assistant), `evaluation.py` | P | none | – | references, specs, scoring, output contract |
| `approval.py` | P | MLflow client (tags, aliases); UC tag-key rule documented | 6 | portable on OSS MLflow; `record_decision` writes platform rows via port 4 |
| `prompt_registry.py` | P | MLflow; UC "no implicit latest alias" handled; deletes versions, aliases and prompts (`delete_prompt_version`, `delete_prompt_alias`, `delete_prompt`) and reads / sets the prompt's own tags (`get_prompt`, `set_prompt_tag`) | 6 | – |
| `prompt_eval.py` | A | MLflow evaluate (P); `mlflow:` datasets via Databricks managed-evals; golden set naming next to UC prompts | 5, 7 | dataset fetch-by-name is a Databricks workaround |
| `scorers.py`, `ui_judges.py` | P | judges through the gateway; `databricks` managed judge optional | 1 | `kind: mlflow_uri` judge is Databricks-only (O) |
| `experiment_assets.py` | O | Review App, labeling, Databricks-served judge registration, UC datasets | 5, 15 | every step capability-checked (SKIPPED elsewhere) |
| `tracking.py` | A | UC trace storage (ADR-017) | 7 | falls back to MLflow storage |
| `gateway.py`, `config.py` `workspace_host` | A | Unity Gateway auth (databricks-sdk), request tags; serving-endpoint kind needs no code (same OpenAI client); workspace host independent of the gateway URL | 1, 2, 12 | Kong path already works (local profile) |
| `config.py`, `runtime.py`, `notebook_support.py` | A | profile kinds, `dbutils` task values, model-service env from catalog | 12, 13 | profiles can `extends:` another (`local-postgres` = `local` + a Postgres platform); task values only in jobs |
| `usage.py` | P | – | 2 | tracker is vendor-neutral; tagging is in `gateway.py` |
| `platform/usage_recorder.py`, `platform/observability.py`, `platform/eval_records.py` | P | – (inserts with the dialect's literals; schema-head check through the migrator) | 4 | recording no longer depends on the gateway vendor (any gateway + a platform store) |
| `platform/connection.py`, `platform/runtime.py` | A | `databricks://` SQLAlchemy URL, databricks-sdk auth | 4, 12 | `warehouse_engine` picks the engine by dialect: Databricks warehouse or `platform.database_url` (Postgres, autocommit) |
| `platform/access_sql.py`, `platform/access_move.py`, `platform/alembic_ops/versions/ops_0004_access_tables.py` | P | the access tables on the operational Postgres (Lakebase: token, direct host, like the jobs): `ops_access_sql` gives `AccessStore` its `(query, execute)`, `lighthouse access store move` copies the rows from the platform store; Postgres only, so no per-dialect variants (PF8, ADR-047) | 18 | not run on a workspace |
| `prompt_index/*`, `platform/ops_sql.py`, `platform/alembic_ops/versions/ops_0005_prompt_index.py` | P | the index of prompts and experiments on the operational Postgres (Lakebase: token, direct host, like the jobs): `PromptIndexer` reads MLflow through `MLflowPromptRegistry` and `MlflowClient`, `PostgresPromptIndex` holds all the SQL, `changes.changing` wraps every write; Postgres only, so no per-dialect variants (PF12, ADR-063) | 6, 18 | not run on a workspace |
| `platform/migrations.py`, `platform/alembic/versions/*` | P (+A) | revisions authored once in the Databricks SQL subset; translated per dialect (`SqlDialect.ddl`); Databricks-only statements have `per_dialect(...)` variants (0001/0004 gateway system table, 0005 MERGE + UC function) | 4 | restore points (Delta versions) are Databricks-only: SKIPPED elsewhere. See "Dialect-aware migrations" |
| `platform/alembic/versions/0003`, `0004` (cost views, gateway copy) | P | cost views translate (`percentile_approx` → `percentile_cont`); the system-table backfill is SKIPPED where there is none | 3, 4 | gateway rows come from the UsageSource port |
| `platform/gateway_usage.py` | A | syncs `system.ai_gateway.usage` | 3 | now the Databricks implementation behind UsageSource |
| `platform/naming.py`, `platform/sql.py` | P/A | UC naming (catalog.schema), Databricks string literals | 4 | Postgres: catalog = database (three-part names resolve in the connected database); migration placeholders unqualified (`sql_names(qualified=False)`); `sql.literal` is the Databricks literal, other dialects use `dialect.literal` |
| `platform/dialect.py`, `platform/queries.py` | P | – (one dialect class per vendor) | 4 | the place for vendor SQL constructs and capabilities (upsert, number type, `supports_time_travel`, `supports_vector_search`, `supports_catalogs`, `supports_delta_merge`, `binds_views`, `quick_reads`); other code asks the dialect, never its name (`tests/test_dialect_only.py`; only the engine factory in `platform/runtime.py` reads the profile's setting). Services ask for named queries |
| `platform/agent_registry.py` | P | – (registry rows through named queries; default entry in code) | 4 | Agent Registry (ADR-026); conversations carry `agent_id` in the session store (port 11) |
| `platform/agent_admin.py`, `platform/agent_options.py`, `api/marketplace_admin.py` | P | – (create / edit / retire statements with the dialect's literals; versions before the agent row, SCD2 versions of the agent row (ADR-037), one transaction where the dialect has them) | 4, 6 | Agent Registry Marketplace (ADR-031, Alembic 0016 data only); choices from `config/agent_options.yaml`, the model catalog and the Prompt Registry (port 6, time-limited) |
| `platform/dataset_versions.py` | P (+O) | `SqlSnapshotStore` portable; `DeltaTimeTravel` Databricks-only, optional | 5 | snapshots written best effort (SKIPPED until 0008) |
| `platform/scorer_store.py` | P (+A) | `VolumeScorerStore` (databricks-sdk Files API), `S3ScorerStore` (boto3), each one class | 16 | rows hold a key relative to the root, so files can move storage without changing a row |
| `eval_config.py`, `platform/eval_configs.py` | P | – | 4, 5 | Alembic 0015; dataset versions from our own snapshots, never a vendor's table history |
| `scorer_format.py`, `builtin_gates.py`, `scorer_check.py`, `platform/scorer_review.py` | P | MLflow judges through the gateway; registration in the experiment is best effort | 1, 4, 16 | Alembic 0014; no vendor call |
| `platform/scorer_repository.py` | P | – (rows through named queries, files through port 16) | 4, 16 | Alembic 0013; SHA-256 checked on every read |
| `platform/experiment_view.py`, `experiment_assets.py` | A | what an experiment shows (X-20): prompt link, golden set, judges, description. Databricks only: the tag `mlflow.promptRegistryLocation` for the Prompts tab, and judge models named as `databricks:/<endpoint>` | 5, 6, 16 | every step is capability-checked |
| `platform/use_cases.py` | P | MLflow experiments through `ExperimentSource` | 4 | Alembic 0012 |
| `platform/usage_source.py` | P (+A) | `DatabricksSystemTableUsage` wraps `gateway_usage.py` | 3 | `none` reports SKIPPED |
| `agents/tools/providers.py` | P (+A) | `DatabricksManagedMcp` builds Databricks MCP paths | 8 | `mcp_servers` takes any MCP URL |
| `access/` (`model`, `catalog`, `policy`, `authorizer`, `store`, `admin`) | P | – (roles from config, decisions in code; rows through `platform/access_queries.py`) | 4, 12 | Access control (ADR-028): organizations, roles, bindings, sessions, audit; `PolicyEngine` port (OPA or Cedar can replace the RBAC engine) |
| `platform/access_queries.py` | P | – (ANSI SQL through the dialect) | 4 | Named queries of the access-control tables (Alembic 0010) |
| `api/identity.py` | P (+A) | `DatabricksAppsIdentity` reads the Apps forwarded headers | 12 | `oidc_header` for a proxy, `none` locally |
| `access/providers.py`, `access/signin.py`, `api/auth.py` | P (+A) | `DatabricksAppsProvider` (forwarded headers); everything else is vendor-neutral (ALB JWT, dev personas, own session table) | 12 | `oidc_header` / `oidc` on AWS, `dev` locally |
| `api/errors.py` | P (+A) | recognises vendor error text (Databricks daily limit, `TABLE_OR_VIEW_NOT_FOUND`, warehouse state, Lakebase/psycopg) to word user notices; no vendor calls | – | a new vendor adds its error patterns as rules (ADR-023) |
| `platform/model_catalog.py`, `platform/pricing.py`, `platform/app_config.py` (writers) | P | Databricks: MERGE as before; other dialects: ANSI `UPDATE ... FROM` / `NOT EXISTS`, delete + MERGE, `INSERT ... ON CONFLICT` | 4 | Postgres 16 MERGE has no `WHEN NOT MATCHED BY SOURCE` |
| `platform/grounding.py`, `platform/retrieval.py`, `platform/sample_traffic.py` | P | – | – | – |
| `platform/knowledge.py` | **R** | Mosaic AI Vector Search (Delta Sync index, change data feed) | 9 | chunking/embedding portable; index lifecycle per vendor |
| `platform/genie.py` | **R** | Genie spaces | 10 | no like-for-like; replace with a text-to-SQL service |
| `platform/dashboard.py` | O | Lakeview JSON + publisher | 14 | the app's Dashboard covers the same pages |
| `platform/app_grants.py` | A | UC grants (`--authoring`: prompt schema MANAGE/CREATE, marketplace MODIFY), MLflow experiment CAN_EDIT via the Databricks permissions API, Databricks Apps resources | 4, 12 | grants map to the target's RBAC; experiment permission to the MLflow server's auth |
| `platform/seed_pack.py` | P (+O) | MLflow prompts, evaluation datasets and runs through one injectable `MlflowPort`; platform rows through the dialect's literals; Delta time travel only to capture pre-0008 dataset versions on export (Databricks, optional) | 4, 5, 6, 7 | portable export/import of the demo state; placeholders for catalog, prefix, app; first slice of the R15 tools |
| `platform/access_check.py` | **R** | Databricks SDK: UC effective grants, SQL statement API, Vector Search, Genie, managed MCP, Apps, Lakebase (`postgres` API), experiments | 12, 13 | read-only pre-flight; a new vendor gets its own checker with the same OK / MISSING / UNKNOWN result |
| `platform/doctor/probe.py` | **R** | Databricks SDK: current host, Apps `get`, Lakebase (`postgres` API), MLflow experiments, workspace folders, secret scopes and key **names** (values never read) | 12, 13 | read-only; the only doctor module that touches the SDK (`WorkspaceProbe` port); a new vendor gets its own probe |
| `platform/doctor/*` (checks, runner, code scan, report), `platform/workspace_config.py` | P | – | – | per-workspace values in `config/workspace.yaml` (ADR-025) |
| `platform/verification.py` | A | end-to-end checks of Databricks services | all | workspace, migrations, objects, catalog and gateway steps run on Postgres; knowledge and vector steps SKIP (port 9) |
| `agents/core/*` (loop, tools contract, guardrails) | P | – | – | – |
| `agents/tools/mcp_client.py` | A | Databricks managed MCP path helpers and auth | 8 | protocol code generic; paths chosen by the ToolProvider |
| `agents/tools/databricks_tools.py` | **R** | tool result shapes of UC functions, Vector Search, Genie | 8, 9, 10 | tool definitions portable; backends replaced |
| `agents/claims_copilot/tools.py` | A | Genie space lookup when the provider is Databricks | 8 | wiring goes through the ToolProvider |
| `agents/use_case_studio/`, `api/studio.py` | P | – (one chat route through the gateway client; prompt from the registry port; samples through the dataset store port) | 1, 6 | US7, US8 |
| `agents/claims_copilot/agent.py`, `synthetic_claims.py` | A | tool wiring; synthetic data written to UC | 4, 8 | – |
| `sessions/store.py`, `sessions/cache.py`, `sessions/factory.py` | P | – | 11 | – |
| `sessions/postgres.py` | A | Lakebase OAuth token refresh; the host of an autoscaling project's endpoint (`postgres` API, `lakebase_target`) when no `PGHOST` is bound | 11, 12 | plain Postgres path already works locally; RDS gets its host from the DSN |
| `api/registry.py`, `api/evaluations.py`, `eval_jobs.py`, `api/usage_dashboard.py` | P | MLflow + named platform queries (`eval_jobs.py`: MLflow trace search in the worker, Q6) | 4, 6, 7 | no dialect SQL left (window queries via `dialect.latest_per`, time windows via `dialect.since`) |
| `dataset_service.py` (re-exported as `api/datasets.py`) | A | MLflow managed-evals API (records); `information_schema` via the dialect; built by `build_dataset_store` for the API and the worker (Q9) | 5 | versions and compare through the DatasetStore port (done) |
| `platform/saved_datasets.py`, `dataset_import.py`, `dataset_jobs.py`, `api/dataset_routes.py` | P | open-source MLflow dataset API for the copy only | 5 | named query `dataset_saves` in the SQL subset |
| `api/services.py`, `api/*_service.py`, `api/warehouse.py`, `api/app.py`, `api/*_routes.py`, `api/settings.py` | P | – (SQL through `PlatformQueries`, user through the Identity port) | 4, 12 | done in R13 steps 3 and 5 |
| `apps/lighthouse_demo/web` (UI) | P | links to the MLflow UI host | – | – |
| `cli.py` | A | profile defaults, platform commands | 4, 13 | developer commands portable; `platform ...` commands per vendor |
| notebooks, Asset Bundle (`databricks.yml`), jobs | A | Databricks-only entry points | 13 | optional thin entry points (CLAUDE.md) |

### SQL hotspots (Databricks dialect)

Counted at the baseline, after R13 steps 1-5 and after step 6 (files outside
`platform/alembic/versions`; the revisions keep Databricks SQL as the authoring dialect).

| Construct | Files at baseline | Files now (where) | Snowflake | Postgres |
|---|---|---|---|---|
| `system.ai_gateway.*` | 10 | 1 code file (`gateway_usage.py`, behind UsageSource) + docstrings | n/a (port 3) | n/a (port 3) |
| `percentile_approx` | 6 | 2 (`dialect.py`, Lakeview `dashboard.py` (O)) | `APPROX_PERCENTILE` | `percentile_cont` (exact) |
| `TBLPROPERTIES` (Delta options) | 6 | revisions only (dropped by the Postgres translation) | drop | drop |
| `information_schema` | 4 | via `dialect.tables_relation` / `columns_relation` | similar | similar |
| `CLUSTER BY` | 3 | revisions only | `CLUSTER BY` (different semantics) | index on the same columns |
| `DESCRIBE HISTORY`, `VERSION AS OF` | 3 | 2 (`DeltaTimeTravel` (optional), migration restore points (Databricks only)) | time travel by time, limited retention | none: own snapshots (port 5); backups / PITR |
| `current_timestamp() - INTERVAL n DAYS` | 3 | 3 (`dialect.py`, `gateway_usage.py`, Lakeview `dashboard.py`) | `DATEADD` | `now() - interval` |
| `QUALIFY`, `max_by` | 1 each | 0 / 1 (`dialect.py`) | supported | window subquery / `array_agg` |
| `MERGE ... FROM VALUES`, `current_timestamp()`, `current_user()` (writers) | 4 | Databricks branch of `model_catalog.py`, `pricing.py`, `app_config.py`, `knowledge.py` (port 9), `gateway_usage.py` (port 3) | not yet | `dialect.values` / `now` / `current_user`, `ON CONFLICT` |
| `round(double, n)` | 1 | via `dialect.round` | supported | `round(CAST(x AS NUMERIC), n)` |

## Dialect-aware migrations (R13 step 6)

One revision chain for every target. Revisions are written once in the **authoring dialect**
(Databricks SQL, the subset below) and `run_sql` turns each statement into the target's SQL with
`SqlDialect.ddl()` (`platform/dialect.py`). Databricks runs the statements exactly as written (a
test pins the checksum of revisions 0001-0008, which are applied in workspaces). Anything a target
cannot translate **fails closed** (`UnsupportedSql`); the revision then gives an explicit variant:
`per_dialect(databricks=..., postgres=..., reason=...)`, where `None` means "not applicable on
that target" and is logged and printed as `-- SKIPPED on <dialect>: <reason>` in offline SQL.

| Authored (Databricks) | Postgres |
|---|---|
| `CREATE SCHEMA IF NOT EXISTS s COMMENT '..'` | same without the comment + `COMMENT ON SCHEMA` |
| `STRING`, `DOUBLE`, `FLOAT`, `TIMESTAMP`, `ARRAY<STRING>`, `ARRAY<FLOAT>` | `TEXT`, `DOUBLE PRECISION`, `REAL`, `TIMESTAMPTZ`, `TEXT[]`, `REAL[]` |
| column / table `COMMENT '..'` | `COMMENT ON COLUMN / TABLE` |
| `GENERATED ALWAYS AS (CAST(ts AS DATE))` | `GENERATED ALWAYS AS (CAST((ts AT TIME ZONE 'UTC') AS DATE)) STORED` (immutable: the UTC date) |
| `CLUSTER BY (a, b)` | `CREATE INDEX IF NOT EXISTS <table>_a_b_idx` |
| `TBLPROPERTIES (...)` | dropped (Delta options) |
| `CONSTRAINT .. PRIMARY KEY` | same, **enforced** on Postgres (informational on Databricks) |
| `CREATE OR REPLACE VIEW v COMMENT '..' AS` | same + `COMMENT ON VIEW`; when the columns change, dependent views are captured, dropped with `CASCADE` and restored at the end of the revision (Postgres binds views to columns) |
| `percentile_approx(x, q)`, `current_timestamp()`, `current_user()` | `percentile_cont(q) WITHIN GROUP (ORDER BY x)`, `current_timestamp`, `current_user` |
| `ALTER TABLE t ADD COLUMNS (..)` / `DROP COLUMNS IF EXISTS (..)` | `ADD COLUMN IF NOT EXISTS` / `DROP COLUMN IF EXISTS` per column |
| `MERGE`, map access `tags['k']`, `system.*`, Spark functions, UC SQL functions | **no translation**: `per_dialect` variant (0001/0004 gateway view and backfill, 0005 claims data and `get_claim_case`) |

Runtime differences, all capability-checked: Postgres runs each revision in one transaction (a failed
revision leaves nothing behind); restore points are Databricks-only (SKIPPED: use the database's
backups / point-in-time recovery); placeholders render unqualified (`CREATE SCHEMA` takes no
database name) while queries keep `catalog.schema.table`, so the Postgres database must be named
like `platform.catalog`. Snowflake has query support only; its migrations are refused with a clear
message until a target needs them.

**Local proof.** `docker compose up -d demo-pg`, create the `lighthouse` database once, then
`lighthouse --profile local-postgres platform db upgrade` and `platform models sync`. The real-
database tests run with `LIGHTHOUSE_TEST_PG_URL=postgresql+psycopg://lighthouse:lighthouse-local-only@127.0.0.1:5434/lighthouse pytest tests/test_postgres_platform.py`:
round trip upgrade → base → head, every Databricks table and view present, claims data and the tool
function, writers idempotent with safe quoting, every named query and the dashboard window, dataset
snapshots. The demo app on `local-postgres` records Playground calls in Postgres and the Dashboard
reads them back through the cost views.

**Datasets without Unity Catalog** (US6): `platform.dataset_store: platform` keeps datasets and versions in
`eval_dataset_change` and `eval_dataset_snapshot`. A profile left on `unity_catalog` with an open-source MLflow
registry answers with a clear message.

### The operational store's own chain (ADR-048)

The operational store is Postgres on every target, so its revisions (`platform/alembic_ops/versions`, IDs `ops_0001`
...; no hyphen, which Alembic would read as a relative step) are plain Postgres and do not go through the dialect: this
is the one exception to "one revision chain". Its version table is `<schema>.ops_alembic_version`. PgQueuer's own
tables are never written in a revision: `pgq upgrade` applies them after our revisions (`OpsMigrator.upgrade`), and is
idempotent. Without a store (`ops_store.kind: none`) the capability check reports SKIPPED (QD-9).

## Rules for new code (CLAUDE.md)

1. Talk to vendor services only through a port; add the port first if it does not exist.
2. Keep SQL in one place per port (no ad-hoc dialect SQL in services or the API); prefer ANSI SQL.
3. Do not design data features on a vendor-only capability (e.g. Delta time travel for versions):
   store what the feature needs in our own tables.
4. Vendor-only conveniences are optional and capability-checked (SKIPPED with a reason).
5. Update this map (module row, port, hotspot counts) and bump its version in the same change.

## R13 order of work

| Step | Port | Status |
|---|---|---|
| 1 | **DatasetStore** with own snapshots (`eval_dataset_snapshot`, Alembic 0008) instead of Delta time travel | **done** (#10): new versions write snapshots; older versions read through Delta where available |
| 2 | **UsageSource**: one interface for the gateway's record of calls; Databricks = today's sync | **done**: `platform.usage_source`; views read only our tables (unchanged) |
| 3 | **PlatformStore queries**: SQL of `api/services.py`, `api/evaluations.py`, `api/datasets.py` behind named queries, dialect differences in one module | **done**: `platform/queries.py`, `platform/dialect.py` (databricks, postgres, snowflake) |
| 4 | **ToolProvider registry**: tools by name with a provider chosen by profile | **done**: `platform.tool_provider` (`databricks_managed_mcp`, `mcp_servers`) |
| 5 | **Identity**: who calls, by host | **done** for user identity (`platform.identity`); on-behalf-of credentials stay with R4 |
| 6 | **Dialect-aware migrations** and writers; Postgres as the second target | **done**: one revision chain, `SqlDialect.ddl` + `per_dialect`; writers per dialect; profile `local-postgres`; real-database tests |

Not yet ported (still Databricks-only, by design for now): VectorIndex (9), TextToSQL (10), the
tool backends behind the MCP servers, Lakeview (14, optional), Review App (15, optional). They are
platform *services*, not code seams: the next section maps each to AWS candidates.

## Platform services: Databricks → AWS (pointers, as of 2026-11)

**Read this as pointers, not a design.** It maps what each Databricks service does *for us* to the
AWS offerings that could do the same job in November 2026. Cloud offerings change quickly: when a
migration is actually planned, start from the "what our code needs" column and re-evaluate the
current AWS (and marketplace) options against it; the candidates here are where to start looking.

| Databricks service | Port | What our code needs from it | AWS candidates (2026-11, verify) | Starting point in our code |
|---|---|---|---|---|
| SQL warehouse + Delta + Unity Catalog (platform tables) | 4 | SQL tables and views, migrations, grants | Amazon Amazon RDS for PostgreSQL (**done**: `dialect: postgres`); Redshift or Athena + Iceberg would need a new dialect | `platform/dialect.py`, `config/profiles/local-postgres.yaml` |
| `system.ai_gateway.usage` | 3 | the gateway's record of each call (tokens, status, latency) by request ID and tags | Kong `http-log` / `file-log` plugins → Amazon Data Firehose / S3 / CloudWatch Logs; Bedrock model invocation logging | `platform/usage_source.py`: add a `UsageSource` that loads `gateway_usage` |
| Unity Gateway | 1, 2 | OpenAI-compatible routing, limits, request tags | Kong AI Gateway (the organisation's choice) in front of Amazon Bedrock; LiteLLM | `gateway.py` (Kong path already works locally) |
| Mosaic AI Vector Search (Delta Sync index) | 9 | upsert chunks with **our own** embeddings, top-k similarity with metadata filters | pgvector on RDS (same database as the platform); Amazon OpenSearch Service / Serverless (k-NN); Amazon S3 Vectors; Bedrock Knowledge Bases (managed chunking + retrieval) | `platform/knowledge.py`, `platform/retrieval.py` (retrieval logic is portable; the index client is not) |
| Genie space | 10 | natural-language question → governed, read-only SQL over the claims tables → rows + the SQL shown | Amazon Q in QuickSight; a Bedrock agent with an own text-to-SQL tool over a read-only role; Bedrock Knowledge Bases structured-data retrieval | `platform/genie.py`; keep the tool contract (question in, rows + SQL out) |
| Databricks managed MCP servers (UC functions, Vector Search, Genie) | 8 | MCP endpoints exposing the agent tools | own MCP servers on ECS Fargate or Lambda (behind ALB / API Gateway); Amazon Bedrock AgentCore Gateway | `agents/tools/providers.py` (`tool_provider: mcp_servers` already takes URLs) |
| UC SQL function `get_claim_case` | 8 | one case file as JSON | the Postgres function from revision 0005 (**done**), called by an MCP tool server | `alembic/versions/0005_claims_data.py` |
| Lakebase (sessions, semantic cache) | 11 | Postgres + pgvector | Amazon RDS for PostgreSQL + pgvector | `sessions/postgres.py` (drop the Lakebase token code) |
| Managed MLflow (tracking, prompt registry, evaluation, traces) | 6, 7 | MLflow 3 APIs, prompt aliases, evaluation datasets, assessments | Amazon SageMaker AI managed MLflow; self-hosted MLflow on ECS + RDS + S3 | `prompt_registry.py`, `tracking.py`; check prompt-registry and evaluation-dataset support of the chosen MLflow |
| Lakeview dashboard (optional) | 14 | observability charts | the app's Dashboard (already reads Postgres); Amazon QuickSight; Amazon Managed Grafana | `platform/dashboard.py` (optional) |
| MLflow Review App / labeling sessions (optional) | 15 | experts label traces | the app's review page (Prompt Registry); MLflow assessments API; Amazon SageMaker Ground Truth | `experiment_assets.py` (capability-checked) |
| Databricks Apps, Asset Bundles, jobs | 13 | host the app, deploy, schedule jobs | AWS App Runner or ECS Fargate; CDK / Terraform; EventBridge Scheduler + ECS tasks or Step Functions | `apps/lighthouse_demo`, `databricks.yml` |
| databricks-sdk auth, Apps user headers, UC grants | 12 | workload identity, signed-in user, data permissions | IAM roles; ALB OIDC or Cognito / IAM Identity Center headers (`identity: oidc_header`); Postgres roles and GRANTs (Lake Formation for S3 data) | `api/identity.py`, `platform/app_grants.py` |

## Lift-and-shift tooling (plan; build after the planned roadmap items)

A move to a new platform (AWS first) needs tools that copy **data**, never structure: the target's
structure always comes from our migrations (`lighthouse platform db upgrade` on the target, same head
revision as the source). Planned as roadmap item **R15** (docs/ledger.md); nothing is built yet.

| What moves | Source | Target | Planned tool | Notes |
|---|---|---|---|---|
| Platform tables (marketplace, observability, claims, knowledge) | Databricks SQL warehouse | Postgres (or the next dialect) | `lighthouse platform export` / `import`: read through the source engine, write batches with the target dialect's literals (or `COPY`), table by table in dependency order | dialect-aware, idempotent (per-table watermark), resumable; dry run prints counts |
| Evaluation dataset content | MLflow managed-evals datasets (UC tables) + `eval_dataset_change` / `eval_dataset_snapshot` | target MLflow datasets and the same platform tables | `lighthouse datasets export` / `import` (JSONL per dataset version) | versions survive through our own snapshots (port 5); Delta history is not migrated |
| Prompt registry | MLflow on UC | target MLflow registry | **started**: `lighthouse platform seed export` / `import` (ADR-024) carries every version, alias (`@champion`) and tag (approval evidence) | version numbers are kept (deleted source versions reproduced as gaps); run IDs are remapped in every reference |
| Experiments, runs, traces, assessments | Databricks MLflow | target MLflow | evaluate the open-source `mlflow-export-import` tooling first; else an own exporter on MLflow APIs | large; decide what history is needed |
| Knowledge index | `document_chunk` (embeddings are stored in the table) | pgvector / OpenSearch | rebuild the index from `document_chunk` | no re-embedding while the embedding model stays the same |
| Sessions | Lakebase (Postgres) | Amazon RDS for PostgreSQL | `pg_dump` / `pg_restore` | both Postgres |
| Configuration and secrets | profiles, secret scopes | target profile, AWS Secrets Manager / SSM | re-created, **never exported** | `config/profiles/<target>.yaml` |

**Validation and cutover (part of the tools).** Per table: row counts and an order-independent
checksum on both sides, a reconciliation report, `lighthouse platform verify` on the target. Cutover
runbook: freeze writes on the source, run the final incremental copy, switch the profile, smoke-test,
keep the source read-only for a rollback window. Synthetic data only in this POC; a real move adds
data-classification and retention checks before anything is copied.

## Changelog

| Version | Date | Change |
|---|---|---|
| 1.0.0 | 2026-11-30 | Initial map from a code inventory at `b73759a`: 15 ports, module classification, SQL hotspots, rules, R13 order |
| 1.0.1 | 2026-11-30 | `app_grants`: authoring grants and experiment CAN_EDIT for the app identity (Identity port); eval jobs pass `PYTHONPATH` to the child (Databricks Apps imports from `src/`) |
| 1.1.0 | 2026-11-30 | R13 steps 1-5: PlatformStore queries + dialects (port 4), DatasetStore own snapshots + Alembic 0008 (port 5), UsageSource (port 3), ToolProvider (port 8), Identity resolver (port 12); module rows, seams and hotspot counts updated; R14 paging queries added to `platform/queries.py` |
| 1.1.1 | 2026-11-30 | `api/errors.py` (user-facing error catalogue, ADR-023): vendor error patterns listed; header notes R13 steps 1-5 merged |
| 1.2.0 | 2026-11-30 | R13 step 6: dialect-aware migrations (`SqlDialect.ddl`, `per_dialect`), writers per dialect, Postgres engine and `local-postgres` profile, usage recording independent of the gateway vendor, `dialect.round`; Postgres proven on a real database; new sections: dialect-aware migrations, platform services → AWS pointers, lift-and-shift tooling plan (R15) |
| 1.3.0 | 2026-11-30 | Seed pack (`platform/seed_pack.py`: prompts, datasets with version snapshots, runs, platform rows; placeholders, hygiene check, idempotent import) and access check (`platform/access_check.py`, Databricks SDK, port 12/13); `app_grants.experiment_permission` creates a missing experiment; lift-and-shift table notes the started prompt/dataset/run carry-over (ADR-024) |
| 1.5.0 | 2026-12-01 | Agent Registry (ADR-026, Alembic 0009): `platform/agent_registry.py`, named queries `agents`/`agent_versions`/`agent_tools` (port 4), `chat_session.agent_id` in both session stores (port 11); no new vendor construct |
| 1.4.0 | 2026-12-01 | Setup doctor (Track C): `platform/doctor/probe.py` (`WorkspaceProbe`, Databricks SDK, read-only), per-workspace values in `config/workspace.yaml` (ADR-025); access check asks for grants on an existing catalog |
| 1.6.0 | 2026-12-08 | Databricks App without Docker/Kong/gateway (ADR-027): `gateway.kind: databricks_serving` + profile `databricks-serving` (port 1), `usage_source: none` there (port 3), `workspace_host()` replaces the `/ai-gateway` split, doctor `serving_endpoints` probe, Lakebase status (`sessions/status.py`), feature switches (`features.py`); the Unity Gateway usage-sync job moved to `resources/optional/` |
| 1.9.0 | 2026-12-14 | Org attribution (ADR-028, item AC9): request tag `lh_org` on every call (Unity Gateway header, `system.ai_gateway.usage.request_tags['lh_org']` copied into `gateway_usage.org_id` by the sync MERGE), `X-Lighthouse-Org` header to Kong (logged by `file-log`, no Kong-only state), `model_invocation.org_id` / `principal_id` in our own table; per-org usage and chargeback through named queries (`org_events`, `org_chargeback`) in the SQL subset both dialects run |
| 1.8.0 | 2026-12-14 | Sign-in (ADR-028, item AC3): identity providers return a verified identity (`access/providers.py`: `dev`, `databricks_apps`, `oidc_header` with ALB ES256 JWT verification), sign-in service with group sync, bootstrap superadmin and hashed server-side sessions (`access/signin.py`), `/auth/*` and `/api/me` (`api/auth.py`); the Databricks Apps headers are one provider among four, no vendor session state |
| 1.7.0 | 2026-12-14 | Access control data model (ADR-028, Alembic 0010, item AC2): tables `organization`, `principal`, `principal_identity`, `role_binding`, `idp_group_mapping`, `org_resource`, `auth_session`, `access_audit` and `org_id` columns, written in the Databricks SQL subset and translated for Postgres (Aurora in the target); `platform/access_queries.py` (port 4) and `access/store.py`; no vendor-only capability (bindings, sessions and audit in our own tables) |
| 1.10.0 | 2026-12-15 | `ScorerStore` port (port 16, US3, ADR-030): local folder, S3, Unity Catalog volume; `platform/scorer_repository.py`, Alembic 0013; `platform/use_cases.py` (US2, Alembic 0012) |
| 1.11.0 | 2026-12-15 | Agent Registry Marketplace (ADR-031, Alembic 0016, data only): `platform/agent_admin.py` (`AgentWriter`: INSERT / UPDATE / DELETE through `dialect.literal`, ordered for warehouses without transactions), named query `agent_version_numbers`, `agents()` reads `owner_principal_id` (port 4); `services.execute_all` runs one change in a transaction where the dialect supports it; prompt lists and lookups through the Prompt Registry with a time limit (port 6); no new vendor construct |
| 1.12.0 | 2026-12-15 | DatasetStore on our own tables (port 5, US6): `platform.dataset_store`, `platform/saved_datasets.py`; MLflow holds only a copy there; no migration |
| 1.13.0 | 2026-12-15 | An experiment shows its use case (X-20): `platform/experiment_view.py`; tested on an MLflow server, not yet on a workspace; no migration |
| 1.14.0 | 2026-12-16 | Logical model names without `claims-` (X-22, Alembic 0017, data only: UPDATE with SUBSTRING / CONCAT / REPLACE, the same on both dialects) |
| 1.15.0 | 2026-12-16 | Several prompts per use case (X-25, ADR-033, Alembic 0018, data only): experiments are renamed through `ExperimentSource`; a golden set is added to a second experiment with MLflow's `add_dataset_to_experiments`, which Databricks refuses (reported as skipped) |
| 1.16.0 | 2026-12-16 | Prompt versions and whole prompts can be deleted (ADR-034): `MlflowClient.delete_prompt_version`, `delete_prompt_alias`, `delete_prompt`, `get_prompt` and `set_prompt_tag` behind `MLflowPromptRegistry` (port 6); named queries `eval_configs_of_prompt` and `reown_org_resource` (port 4, plain SQL, same on both dialects); tested on a local MLflow server and Postgres, not yet on a workspace; no migration |
| 1.18.0 | 2026-12-17 | `GatewayAdmin` port (AG2, ADR-039, Alembic 0022): `platform/gateway_admin.py` (`gateway.admin.kind`: `kong` \| `none`), agents and keys through Kong's Admin API; `platform/gateway_agents.py` writes `gateway_agent` with plain UPDATE and INSERT ... WHERE NOT EXISTS (port 4); tested on Postgres and open-source Kong 3.9.3, not on the paid edition or a workspace |
| 1.19.0 | 2026-12-17 | `UsageSource` `kong_log` (B3, ADR-039, Alembic 0023): `platform/kong_usage.py` reads Kong's call log from a file into `gateway_usage` through the dialect; new columns `agent_id` and `prompt_name`, also in `v_gateway_usage` and `v_model_call_cost`; call tags reach Kong in `X-Lighthouse-Tags`. Tested on Postgres; on Databricks the SQL is built, not run |
| 1.20.0 | 2026-12-17 | `GatewayAdmin` port (AG4, ADR-039, Alembic 0024): the model behind an alias (`model_of`, `set_model`) and agents refused per alias (`guard`, `GatewayIdentity.blocked`); Kong: `ai-proxy` model name and the `acl` plugin. `platform/gateway_models.py` writes `gateway_model` with plain INSERTs |
| 1.17.0 | 2026-12-17 | Agents, prompts and use cases are retired, not deleted (ADR-037, Alembic 0019 and 0021: `use_case` SCD2, plain ALTER/UPDATE), the new table `prompt_release` (ADR-038, Alembic 0020, plain CREATE TABLE translated per dialect; writes through `platform/prompt_release.py`, the model read from `release_decision` in a subquery): SCD2 changes on `agent` and `org_resource` as one INSERT ... SELECT and one UPDATE with CASE (`platform/scd2.py`, the same on both dialects); the key change uses `per_dialect` (`DROP CONSTRAINT IF EXISTS`, `ALTER COLUMN ... SET NOT NULL`, `ADD CONSTRAINT ... PRIMARY KEY`); MLflow `set_prompt_version_tag` for retired versions (port 6); tested on Postgres and a local MLflow server, not yet on a workspace |
| 1.21.0 | 2026-12-17 | Model aliases (ADR-040, Alembic 0027, plain CREATE TABLE): table `model_alias` (SCD2) kept in step with `config/model_aliases.yaml`; resolved at run time through `config.register_model_resolver`; no vendor call; tested on Postgres, not yet on a workspace |
| 1.22.0 | 2026-12-17 | `GatewayAdmin` port (X-41, ADR-042, Alembic 0030, plain CREATE TABLE): the connection can be entered in the app and change while it runs (`platform/gateway_connection.py`, `FollowingGatewayAdmin`); Kong: `about`, `global_plugins` and a short-lived test consumer for the checks (`platform/gateway_probe.py`). Models and prices edited in the app (X-40, ADR-041, Alembic 0029) use the dialect's literals; `model_alias` of 1.21.0 is dropped. Tested on Postgres, not yet on a workspace |
| 1.22.1 | 2026-12-20 | Note: Postgres (pgvector, PgQueuer) is the relational database; Lakebase in the POC phase, Amazon RDS for PostgreSQL from the dev environment; Aurora no longer named. |
| 1.25.0 | 2026-12-21 | `JobQueue` port listed (#18, Q1, ADR-048): the operational store on Postgres (Lakebase now, Amazon RDS for PostgreSQL later) with its own Postgres-only Alembic chain (`ops_0001`: `job`, `job_event`), PgQueuer's tables by `pgq upgrade`, profile section `ops_store` (`none` / `postgres` / `lakebase`); vendor code only the Lakebase token. Tested on local Postgres, not yet on Lakebase |
| 1.26.0 | 2026-12-21 | Worker for port #18 (Q3): PgQueuer's run loop in `lighthouse_worker/engines.py` with one entrypoint per job kind, the in-memory engine, `OpsStore.connect_async` (direct host, fresh Lakebase token on each reconnect). No new vendor coupling; Databricks hosting of the worker still open (ADR-048). Tested on local Postgres, not on Lakebase |
| 1.27.0 | 2026-12-21 | `JobQueue` port built (#18, Q2): `jobs/queue.py` with the PgQueuer adapter (its synchronous enqueue on our transaction's connection, the job ID in the entry's headers) and an in-memory one; `jobs/store.py` holds the job tables' SQL (Postgres) and an in-memory store. No new vendor coupling. Tested on local Postgres, not yet on Lakebase (1.26.0 stays reserved for Q3) |
| 1.28.0 | 2026-12-21 | Live job updates on port #18 (Q4, QD-7): every job change sends `pg_notify('<schema>_jobs', job_id)` in its own transaction (`jobs/store.py`, the job ID only); the API listens on one connection per process (`jobs/feed.py`, `OpsStore.connect_async`) and falls back to polling when NOTIFY is absent (no Postgres, or a pooler in transaction mode that drops it). Plain Postgres, no vendor construct; Amazon RDS for PostgreSQL behaves the same. Tested on local Postgres, not yet on Lakebase (whether its pooler passes NOTIFY is open: the polling fallback covers it) |
| 1.29.0 | 2026-12-21 | Port #18 used for platform operations (Q10): worker schedules claim their rounds in `schedule_run` (ops revision `ops_0002`, Postgres only, plain `CREATE TABLE IF NOT EXISTS`; in memory without an operational store) and replace the API's gateway-check and Kong usage threads; job kinds `platform.doctor`, `platform.gateway_check`, `release.record`. No new vendor code. Tested on local Postgres, not yet on Lakebase |
| 1.31.0 | 2026-12-22 | Port #18 carries evaluations (Q6): `eval.run` runs `lighthouse eval` in a child process in the worker (before: `api/jobs.py` in the API process), `eval.traces` searches a run's MLflow traces in the worker and keeps them as its result for 30 days (`jobs.clear_results` schedule); ops revision `ops_0003` (index `job_resource`, Postgres only, plain `CREATE INDEX IF NOT EXISTS`). No new vendor service. |
| 1.32.0 | 2026-12-22 | Port #5 (DatasetStore) is also reached from the worker (Q9): the dataset service moved to core (`dataset_service.py`, `api/datasets.py` re-exports it) with one builder, `build_dataset_store`, for the API and the worker; `dataset_jobs.py` writes uploads, golden adoptions, people imports and seed packs in background jobs. Named access query `audit_of_request` (SQL subset). No new vendor service. |
| 1.33.0 | 2026-12-22 | The conversation store (Postgres or Lakebase, `sessions/postgres.py`; SQLite locally) gains `chat_turn` and `chat_turn_event` (Q11): a chat turn runs as a `chat.turn` job and writes its events there; plain `CREATE TABLE IF NOT EXISTS` in the store's own schema script, same SQL on both. No new vendor service. |
| 1.34.0 | 2026-12-22 | Job limits set in the app (X-68, ADR-051, Alembic 0037, plain CREATE TABLE): table `job_limit` read with a time to live by the API and every worker (`platform/job_limits.py`, `LiveJobLimits`), written with the dialect's literals (DELETE, INSERT). Tested on Postgres, not yet on a workspace |
| 1.35.0 | 2026-12-22 | PF7: the SessionStore finds an autoscaling Lakebase project's host through the `postgres` API (`GET .../projects/<p>/branches/<b>/endpoints/primary`, direct host) when no database resource is bound (`PGHOST` missing); app env `LIGHTHOUSE_LAKEBASE_DATABASE`, `LIGHTHOUSE_LAKEBASE_BRANCH`. Health and the Doctor report the store in use and any fallback. Tested against Lakebase on a Free Edition workspace from a laptop; not yet as a deployed app |
| 1.36.0 | 2026-12-23 | X-70: Databricks Apps refuse an app environment variable with an empty value at `bundle run` (found on a deploy): the `features` app setting defaults to `default` (no change), and `lh_env.py render` refuses any other empty app setting before a deploy; `handover/` is left out of the bundle upload. No new vendor service |
| 1.37.0 | 2026-12-23 | Worker on Databricks for port #18 (Q3b): the job store is chosen per environment (`lakebase.ops_store`: `lakebase` or `none`, never empty); on Lakebase `OpsStore` finds the endpoint's direct host from the project (`postgres` API, as the SessionStore since PF7), refuses a `-pooler` host (it drops NOTIFY), reuses the credential for 40 min; `lighthouse platform ops grant`; the worker's self-test and the hosting test (`scripts/worker_hosting_test.py`) passed on a Free Edition workspace (65 of 65 jobs, 10 jobs/s, NOTIFY delivered, wake-up p50 235 ms); the optional serverless worker job (`resources/optional/worker.yml`) |
| 1.38.0 | 2026-12-23 | X-71: the app's access to Lakebase is set up by one command (`platform/lakebase_access.py`, `lighthouse platform lakebase grant-app`, notebook 00 step 3b): `databricks_create_role` (extension `databricks_auth`, Lakebase-only) for the app's service principal, `CONNECT, CREATE` on the database, `lighthouse_app` handed to that role, job grants on `lighthouse_ops`. On RDS or Aurora the same is an ordinary `CREATE ROLE` with IAM authentication: the role step is the only Lakebase-only part |
| 1.39.0 | 2026-12-23 | X-103: one Lakebase path for conversations, background jobs and `grant-app` (`sessions/lakebase.py`): autoscaling projects through the `postgres` API (read-write endpoint looked up, `generate_database_credential` for it), provisioned instances through the `database` API, which stays the fallback; needs `databricks-sdk` 0.81 or later. A failed step (project, endpoint, credential, connection, role, database, schema, extension) is named in health and the Doctor, which connects read-only; a failing semantic cache uses memory and leaves conversations in Lakebase |
| 1.40.0 | 2026-12-23 | X-104: an autoscaling Lakebase project can be bound to the app as a `postgres` resource (`scripts/lh_env.py`, opt-in; needs the database's resource ID from the `postgres` API); `lighthouse platform lakebase check` (`platform/lakebase_check.py`, read-only: project, endpoint, database, role, schema owner, `vector`); `grant-app` reports a missing `vector`; notebook 08 takes its credential from the project API first; `databricks-sdk` 0.95 is now the lowest allowed (listing a branch's databases) |
| 1.41.0 | 2026-12-24 | X-92: the API's SQL reads, writes and query cache moved from `api/services.py` to `api/warehouse.py`; no change to the SQL or to what is coupled. |
| 1.42.0 | 2026-12-24 | X-116 to X-123: `api/services.py` split into one service per area (`api/*_service.py`) and `api/app.py` into routers (`api/*_routes.py`); code moves only, no change to what is coupled. |
| 1.43.0 | 2026-12-24 | X-96: vendor checks moved behind `SqlDialect` (upsert, number type, capability flags); a new vendor sets its flags instead of being added to conditions. No change to the SQL any dialect produces. |
| 1.44.0 | 2026-12-25 | X-128: a write's result now says how many rows it changed (`platform/dialect.py` `changed_rows`): Postgres counts them on the result, a Databricks SQL warehouse answers with `num_affected_rows`; where neither is given the access store reads the row back as before. The Databricks answer is not yet proven on a workspace. |
| 1.45.0 | 2026-12-25 | PF8 (ADR-047): the access tables (`organization`, `principal`, `principal_identity`, `role_binding`, `idp_group_mapping`, `auth_session`, `access_audit`) can live in the operational store on Postgres/Lakebase (port #18, ops revision `ops_0004`, Postgres only), chosen by `access.store: platform \| ops`; `org_resource` and `resource_share` stay in the platform store. `lighthouse access store move` copies the rows. Not yet run on a workspace. |
| 1.46.0 | 2026-12-26 | PF12 (ADR-063): an index of prompts, their versions and experiments in the operational store (port #18, ops revision `ops_0005`, Postgres only): `prompt_index`, `prompt_version_index`, `experiment_index`, `index_state`. MLflow (the prompt registry and experiments, port #6) stays the source and is read by `PromptIndexer`; every write to it goes through `prompt_index.changes`. `platform/ops_sql.py` is the shared connection of the access store and the index. Not yet run on a workspace; Unity Catalog's listing is read as the Prompt Registry reads it (`prompt_names`'s filter). |
