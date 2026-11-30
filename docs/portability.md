# Vendor portability map

**Version 1.1.1 · 2026-11-30 · baseline: commit `b73759a`; R13 steps 1-5 merged (#10)** (see the changelog at the end)

What would have to change if the platform moved from Databricks to AWS or Snowflake, with MLflow
staying the same. A living document: read it instead of re-assessing the codebase. Roadmap item
**R13** (docs/ledger.md) makes the platform portable through *ports*; every change that touches a
vendor service updates this map in the same commit (CLAUDE.md rule, ADR-021).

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
| 1 | **ModelGateway** | chat + embeddings, routing, limits | Unity Gateway (OpenAI-compatible) | Kong or LiteLLM in front of Bedrock | Kong in front of Cortex REST | **exists**: `GatewayChatClient`, profile `gateway.kind` |
| 2 | **UsageTagging** | attribute each call (use case, activity, run, case) | request-tag header to Unity Gateway | gateway headers / Kong plugins | gateway headers | partial: `request_tag_headers` only for `unity_gateway` |
| 3 | **UsageSource** | the gateway's own record of calls (tokens, status) | `system.ai_gateway.usage` (synced to `gateway_usage`) | gateway logs (Kong/Bedrock invocation logs → S3/CloudWatch) | gateway logs / account usage views | **exists**: `platform/usage_source.py` (`platform.usage_source`: `databricks_system_table` \| `none`); only the Databricks implementation and the 0003/0004 views name the system table |
| 4 | **PlatformStore** | platform tables, views, migrations | Databricks SQL warehouse, Delta, Unity Catalog | Postgres (RDS/Aurora) or Redshift / Athena-Iceberg | Snowflake SQL | **exists** for queries: `platform/queries.py` (named queries) + `platform/dialect.py` (`platform.dialect`: databricks \| postgres \| snowflake); migrations still Databricks DDL (step 6) |
| 5 | **DatasetStore** | evaluation datasets, versions, diff | MLflow managed-evals UC datasets + Delta `DESCRIBE HISTORY` / `VERSION AS OF` | MLflow OSS evaluation datasets + own snapshot tables | own tables (+ own snapshots) | **exists**: `platform/dataset_versions.py`: own snapshots in `eval_dataset_snapshot` (0008), refs `v<n>`; Delta time travel only as an optional Databricks extra (`d<n>`) |
| 6 | **PromptRegistry** | prompt versions, aliases, tags | MLflow registry on Unity Catalog (`databricks-uc`) | MLflow OSS registry (managed MLflow or self-hosted) | MLflow self-hosted | **exists**: `MLflowPromptRegistry` (UC quirks handled inside) |
| 7 | **TraceStore** | traces, assessments | MLflow + Unity Catalog trace tables (ADR-017) | MLflow (S3 artifacts / DB) | MLflow self-hosted | exists: falls back to MLflow storage with a warning |
| 8 | **ToolProvider** | agent tools over MCP | Databricks managed MCP (UC functions, Vector Search, Genie) | own MCP servers (ECS/Lambda) over Postgres/OpenSearch; Bedrock KB | Snowflake-hosted MCP / Cortex Search / Cortex Analyst | **exists**: `agents/tools/providers.py` (`platform.tool_provider`: `databricks_managed_mcp` \| `mcp_servers` + URLs); tool backends (UC functions, Vector Search, Genie) stay Databricks-shaped |
| 9 | **VectorIndex** | guidance retrieval | Mosaic AI Vector Search (self-managed embeddings via gateway) | OpenSearch / pgvector / Bedrock Knowledge Bases | Cortex Search | partial: retrieval logic portable, index client is Databricks |
| 10 | **TextToSQL** | portfolio questions | Genie space | a text-to-SQL service (e.g. QuickSight Q) or own | Cortex Analyst | to create (`platform/genie.py`) |
| 11 | **SessionStore** | chat sessions, semantic cache | Lakebase (Postgres + pgvector, OAuth token) | RDS/Aurora Postgres + pgvector | a Postgres service | **exists**: Postgres contract; only Lakebase token code is vendor |
| 12 | **Identity** | who calls, who approves; workload auth | databricks-sdk unified auth; app service principal; forwarded user | IAM / OIDC (IAM Identity Center, Cognito) | Snowflake OAuth / key pair | partial: gateway auth pluggable (`build_auth`); user identity **exists**: `api/identity.py` (`platform.identity`: `databricks_apps` \| `oidc_header` \| `none`); on-behalf-of credentials are R4 |
| 13 | **Hosting & jobs** | app, schedules, deploy | Databricks Apps, Asset Bundles, jobs, notebooks | ECS/App Runner, Terraform/CDK, Step Functions / MWAA | Snowpark Container Services, tasks | config only; deploy tooling per vendor |
| 14 | **Dashboards** | observability dashboard | Lakeview (`platform/dashboard.py`) + the app's Dashboard | the app's Dashboard (portable) / QuickSight | the app's Dashboard / Snowsight | app Dashboard portable once `v_model_call_cost` exists |
| 15 | **HumanReview** | labeling sessions | MLflow Review App (Databricks) | in-app review (Prompt Registry) | in-app review | O: capability-checked |

## Module map

| Module | Class | Vendor dependency | Port | Notes |
|---|---|---|---|---|
| `prompts.py`, `rubric.py`, `review.py`, `agent.py` (assistant), `evaluation.py` | P | none | – | references, specs, scoring, output contract |
| `approval.py` | P | MLflow client (tags, aliases); UC tag-key rule documented | 6 | portable on OSS MLflow; `record_decision` writes platform rows via port 4 |
| `prompt_registry.py` | P | MLflow; UC "no implicit latest alias" handled | 6 | – |
| `prompt_eval.py` | A | MLflow evaluate (P); `mlflow:` datasets via Databricks managed-evals; golden set naming next to UC prompts | 5, 7 | dataset fetch-by-name is a Databricks workaround |
| `scorers.py`, `ui_judges.py` | P | judges through the gateway; `databricks` managed judge optional | 1 | `kind: mlflow_uri` judge is Databricks-only (O) |
| `experiment_assets.py` | O | Review App, labeling, Databricks-served judge registration, UC datasets | 5, 15 | every step capability-checked (SKIPPED elsewhere) |
| `tracking.py` | A | UC trace storage (ADR-017) | 7 | falls back to MLflow storage |
| `gateway.py` | A | Unity Gateway auth (databricks-sdk), request tags | 1, 2, 12 | Kong path already works (local profile) |
| `config.py`, `runtime.py`, `notebook_support.py` | A | profile kinds, `dbutils` task values, model-service env from catalog | 12, 13 | task values only in jobs |
| `usage.py` | P | – | 2 | tracker is vendor-neutral; tagging is in `gateway.py` |
| `platform/usage_recorder.py`, `platform/observability.py`, `platform/eval_records.py` | A | inserts into Databricks tables; schema-head check | 4 | row models portable; SQL generation dialect-specific |
| `platform/connection.py`, `platform/runtime.py` | A | `databricks://` SQLAlchemy URL, databricks-sdk auth | 4, 12 | swap engine factory per vendor |
| `platform/migrations.py`, `platform/alembic/versions/*` | **R** | Delta DDL (`CLUSTER BY`, `TBLPROPERTIES`, generated columns), UC three-level names, restore points via Delta versions | 4 | dialect-aware revisions or a second revision chain per dialect |
| `platform/alembic/versions/0003`, `0004` (cost views, gateway copy) | **R** | `system.ai_gateway.usage`, `percentile_approx`, time-window SQL | 3, 4 | rebuild the views on the new usage source |
| `platform/gateway_usage.py` | A | syncs `system.ai_gateway.usage` | 3 | now the Databricks implementation behind UsageSource |
| `platform/naming.py`, `platform/sql.py` | P/A | UC naming (catalog.schema), Databricks string literals | 4 | naming generalises to database.schema; new SQL uses the dialect's `literal` |
| `platform/dialect.py`, `platform/queries.py` | P | – (one dialect class per vendor) | 4 | the place for vendor SQL constructs; services ask for named queries |
| `platform/dataset_versions.py` | P (+O) | `SqlSnapshotStore` portable; `DeltaTimeTravel` Databricks-only, optional | 5 | snapshots written best effort (SKIPPED until 0008) |
| `platform/usage_source.py` | P (+A) | `DatabricksSystemTableUsage` wraps `gateway_usage.py` | 3 | `none` reports SKIPPED |
| `agents/tools/providers.py` | P (+A) | `DatabricksManagedMcp` builds Databricks MCP paths | 8 | `mcp_servers` takes any MCP URL |
| `api/identity.py` | P (+A) | `DatabricksAppsIdentity` reads the Apps forwarded headers | 12 | `oidc_header` for a proxy, `none` locally |
| `api/errors.py` | P (+A) | recognises vendor error text (Databricks daily limit, `TABLE_OR_VIEW_NOT_FOUND`, warehouse state, Lakebase/psycopg) to word user notices; no vendor calls | – | a new vendor adds its error patterns as rules (ADR-023) |
| `platform/model_catalog.py`, `platform/pricing.py`, `platform/grounding.py`, `platform/retrieval.py`, `platform/sample_traffic.py` | P | – | – | – |
| `platform/knowledge.py` | **R** | Mosaic AI Vector Search (Delta Sync index, change data feed) | 9 | chunking/embedding portable; index lifecycle per vendor |
| `platform/genie.py` | **R** | Genie spaces | 10 | no like-for-like; replace with a text-to-SQL service |
| `platform/dashboard.py` | O | Lakeview JSON + publisher | 14 | the app's Dashboard covers the same pages |
| `platform/app_config.py`, `platform/app_grants.py` | A | UC grants (`--authoring`: prompt schema MANAGE/CREATE, marketplace MODIFY), MLflow experiment CAN_EDIT via the Databricks permissions API, Databricks Apps resources | 4, 12 | grants map to the target's RBAC; experiment permission to the MLflow server's auth |
| `platform/verification.py` | A | end-to-end checks of Databricks services | all | re-implement checks per vendor |
| `agents/core/*` (loop, tools contract, guardrails) | P | – | – | – |
| `agents/tools/mcp_client.py` | A | Databricks managed MCP path helpers and auth | 8 | protocol code generic; paths chosen by the ToolProvider |
| `agents/tools/databricks_tools.py` | **R** | tool result shapes of UC functions, Vector Search, Genie | 8, 9, 10 | tool definitions portable; backends replaced |
| `agents/claims_copilot/tools.py` | A | Genie space lookup when the provider is Databricks | 8 | wiring goes through the ToolProvider |
| `agents/claims_copilot/agent.py`, `synthetic_claims.py` | A | tool wiring; synthetic data written to UC | 4, 8 | – |
| `sessions/store.py`, `sessions/cache.py`, `sessions/factory.py` | P | – | 11 | – |
| `sessions/postgres.py` | A | Lakebase OAuth token refresh | 11, 12 | plain Postgres path already works locally |
| `api/registry.py`, `api/evaluations.py`, `api/jobs.py`, `api/usage_dashboard.py` | P | MLflow + named platform queries | 4, 6, 7 | no dialect SQL left (window queries via `dialect.latest_per`, time windows via `dialect.since`) |
| `api/datasets.py` | A | MLflow managed-evals API (records); `information_schema` via the dialect | 5 | versions and compare through the DatasetStore port (done) |
| `api/services.py`, `api/app.py`, `api/settings.py` | P | – (SQL through `PlatformQueries`, user through the Identity port) | 4, 12 | done in R13 steps 3 and 5 |
| `apps/lighthouse_demo/web` (UI) | P | links to the MLflow UI host | – | – |
| `cli.py` | A | profile defaults, platform commands | 4, 13 | developer commands portable; `platform ...` commands per vendor |
| notebooks, Asset Bundle (`databricks.yml`), jobs | A | Databricks-only entry points | 13 | optional thin entry points (CLAUDE.md) |

### SQL hotspots (Databricks dialect)

Counted at the baseline and after R13 steps 1-5 (files outside `platform/alembic/versions`).

| Construct | Files at baseline | Files now (where) | Snowflake | Postgres |
|---|---|---|---|---|
| `system.ai_gateway.*` | 10 | 1 code file (`gateway_usage.py`, behind UsageSource) + docstrings | n/a (port 3) | n/a (port 3) |
| `percentile_approx` | 6 | 2 (`dialect.py`, Lakeview `dashboard.py` (O)) | `APPROX_PERCENTILE` | `percentile_cont` (exact) |
| `TBLPROPERTIES` (Delta options) | 6 | migrations only | drop | drop |
| `information_schema` | 4 | via `dialect.tables_relation` | similar | similar |
| `CLUSTER BY` | 3 | migrations only | `CLUSTER BY` (different semantics) | drop / indexes |
| `DESCRIBE HISTORY`, `VERSION AS OF` | 3 | 2 (`DeltaTimeTravel` (optional), migration restore points) | time travel by time, limited retention | none: own snapshots (port 5) |
| `current_timestamp() - INTERVAL n DAYS` | 3 | 3 (`dialect.py`, `gateway_usage.py`, Lakeview `dashboard.py`) | `DATEADD` | `now() - interval` |
| `QUALIFY`, `max_by` | 1 each | 0 / 1 (`dialect.py`) | supported | window subquery / `array_agg` |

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
| 1 | **DatasetStore** with own snapshots (`eval_dataset_snapshot`, Alembic 0008) instead of Delta time travel | **done** (branch `feat/r13-r14-ports-pagination`): new versions write snapshots; older versions read through Delta where available |
| 2 | **UsageSource**: one interface for the gateway's record of calls; Databricks = today's sync | **done**: `platform.usage_source`; views read only our tables (unchanged) |
| 3 | **PlatformStore queries**: SQL of `api/services.py`, `api/evaluations.py`, `api/datasets.py` behind named queries, dialect differences in one module | **done**: `platform/queries.py`, `platform/dialect.py` (databricks, postgres, snowflake) |
| 4 | **ToolProvider registry**: tools by name with a provider chosen by profile | **done**: `platform.tool_provider` (`databricks_managed_mcp`, `mcp_servers`) |
| 5 | **Identity**: who calls, by host | **done** for user identity (`platform.identity`); on-behalf-of credentials stay with R4 |
| 6 | Dialect-aware migrations | open: when the first non-Databricks target is chosen (the revisions are Delta DDL) |

Not yet ported (still Databricks-only, by design for now): VectorIndex (9), TextToSQL (10), the
tool backends behind the MCP servers, Lakeview (14, optional), Review App (15, optional), and the
cost views of revisions 0003/0004 (rebuilt per target with step 6).

## Changelog

| Version | Date | Change |
|---|---|---|
| 1.0.0 | 2026-11-30 | Initial map from a code inventory at `b73759a`: 15 ports, module classification, SQL hotspots, rules, R13 order |
| 1.0.1 | 2026-11-30 | `app_grants`: authoring grants and experiment CAN_EDIT for the app identity (Identity port); eval jobs pass `PYTHONPATH` to the child (Databricks Apps imports from `src/`) |
| 1.1.0 | 2026-11-30 | R13 steps 1-5: PlatformStore queries + dialects (port 4), DatasetStore own snapshots + Alembic 0008 (port 5), UsageSource (port 3), ToolProvider (port 8), Identity resolver (port 12); module rows, seams and hotspot counts updated; R14 paging queries added to `platform/queries.py` |
| 1.1.1 | 2026-11-30 | `api/errors.py` (user-facing error catalogue, ADR-023): vendor error patterns listed; header notes R13 steps 1-5 merged |
