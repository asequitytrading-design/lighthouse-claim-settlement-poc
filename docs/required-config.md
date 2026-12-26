# Required configuration for the client demo (file, line, meaning)

For: prompt registry, evaluations, observability, Lakebase, scorers, running as a Databricks App with
**profile `databricks-serving`** (direct serving endpoints; no Kong, no Unity Gateway; ADR-027).
Anything not listed here is either defaulted or belongs to a switched-off feature
([`feature-flags.md`](feature-flags.md)).

Line numbers are for the commit this file ships with. If a file changes, re-run
`grep -n "<key>" <file>`; the tests `tests/test_databricks_bundle.py` and
`tests/test_workspace_config.py` fail when a key listed here disappears.

**How to resolve everything in advance**

1. Fill section A (the only file with real per-workspace values).
2. `lighthouse platform workspace bundle-vars --catalog <catalog> --warehouse <id>` turns section A into
   the bundle variables (section B) so you do not type them twice.
3. `lighthouse --profile databricks-serving platform doctor ...` (or notebook 07) checks each value
   against the workspace and prints `file:line` for anything wrong; `platform access-check` lists missing
   grants with the request for the admin.
4. Notebook widgets (section D) default from the profile; override only for a personal prefix.

## A. `config/workspace.yaml` (you must replace every `<...>`)

| Line | Key | Example | Used by | If wrong |
|---|---|---|---|---|
| 12 | `host` | `https://dbc-1234.cloud.databricks.com` | doctor host check only (the app gets `DATABRICKS_HOST` from the runtime) | doctor MISSING |
| 13 | `app_name` | `lighthouse-demo-dev` | doctor and access check; must equal the app the bundle creates (`lighthouse-demo-<target>`, `resources/lighthouse.yml:23`) | access check inspects another app |
| 15 | `lakebase.project` | `lighthouse-demo` | bundle variable `lakebase_instance` via `bundle-vars`; doctor | deploy fails on the `lakebase` resource |
| 16 | `lakebase.branch` | `main` | doctor placeholder check only | doctor MISSING |
| 16a | `lakebase.database_id` (environment file; only with `bind_as_app_resource: postgres`) | `db-…`, from `lighthouse platform lakebase check` | `scripts/lh_env.py` (app resource in `resources/generated/lakebase.yml`) | `render` refuses the placeholder |
| 17 | `lakebase.database` | `databricks_postgres` | bundle variable `lakebase_database` via `bundle-vars` (database inside the instance) | app falls back to sqlite (Lakebase card says so) |
| 18 | `experiment` | `/Workspace/Users/jane@corp.com/lighthouse-claim-settlement-poc-uc-dev` | overrides `mlflow.experiment` of the Databricks profiles (`config.py` `_apply_workspace`); evaluations and traces | not writable: traces and eval runs fail |
| 28 | `model_routes.small` | `databricks-gpt-oss-20b` | **serving endpoint name** for the small app model | model call 404 |
| 29 | `model_routes.medium` | `databricks-gpt-oss-120b` | default application model (Playground, evaluations) | model call 404 |
| 30 | `model_routes.judge` | `databricks-gpt-oss-120b` | LLM judge | LLM judges fail; use `databricks-managed-judge` |
| 31 | `model_routes.embed-default` | any non-empty value | only with vector search; the loader needs a non-empty value | loader error |

Optional, leave as shipped: 20 `secrets.scope`, 21 `secrets.key`, 23 `gateway.base_url` (`not-used`),
34 `services: {}`. They are only meaningful with Kong. Never put a secret value in the file.

## B. `databricks.yml` bundle variables (set by `bundle-vars` or `variable-overrides.json`)

| Line | Variable | Default | Needed | Notes |
|---|---|---|---|---|
| 46-50 | `profile` | `databricks-serving` | yes (keep) | app and jobs profile; `databricks` = Unity Gateway |
| 51-55 | `features` | `""` | optional | `+agents,-playground`; see feature flags |
| 56-58 | `small_serving_endpoint` | `databricks-gpt-oss-20b` | **set to a real endpoint** | from `model_routes.small` |
| 59-61 | `medium_serving_endpoint` | `databricks-gpt-oss-120b` | **set** | from `model_routes.medium` |
| 62-64 | `judge_serving_endpoint` | `databricks-gpt-oss-120b` | **set** | from `model_routes.judge` |
| 68-70 | `warehouse_id` | `""` | **yes** | an empty value makes the `sql-warehouse` app resource invalid |
| 71-73 | `session_store` | `sqlite` (dev target: `lakebase`, line 115) | yes | `lakebase` for the Lakebase demo |
| 74-76 | `lakebase_instance` | `lighthouse-demo` | yes | must exist before deploy |
| 77-79 | `lakebase_database` | `databricks_postgres` | yes | |
| 80-82 | `catalog` | `workspace` | **yes** | an existing catalog where you may create schemas; name matches `^[a-z][a-z0-9_]*$` |
| 83-85 | `schema` | `lighthouse` | yes | prompt schema (dev mode prefixes it per user) |
| 94-99 | `platform_prefix` | `""` (dev target: `dev_<user>_`, line 110) | yes | prefix of the `ai_*` schemas, ends with `_` |
| 65-67 | `genie_space_id` | `""` | no | only with Genie on |
| 88-102 | `small/medium/judge_model_service` | `system.ai.*` | no | only with profile `databricks` (Unity Gateway) |

## C. `resources/lighthouse.yml` (app, resources, job)

| Line | Item | Needed | Notes |
|---|---|---|---|
| 5-6 | schema `${var.catalog}.${var.schema}` | yes | the deploying identity needs `CREATE SCHEMA` |
| 13, 16 | experiments (`...-<target>`, `...-uc-<target>`) | yes | line 16 is the active one; the app and job use it |
| 23 | app `name: lighthouse-demo-${bundle.target}` | yes | must match `workspace.yaml` `app_name` (line 13) |
| 29 | env `LIGHTHOUSE_PROFILE` = `${var.profile}` | yes | |
| 30 | env `LIGHTHOUSE_FEATURES` | yes | |
| 31 | env `LIGHTHOUSE_EXPERIMENT` | yes | same experiment the job uses (single source) |
| 32-34 | env `SERVING_SMALL/MEDIUM/JUDGE_ENDPOINT` | yes | resolved by `config/profiles/databricks-serving.yaml` |
| 35-38 | env catalog, schema, platform prefix, environment | yes | |
| 40 | env `LIGHTHOUSE_APP_NAME` | yes | row key in `<mkt>.app_config` |
| 41-43 | env session store, Lakebase instance, sqlite path | yes | |
| 45 | env `DATABRICKS_WAREHOUSE_ID` from `sql-warehouse` | yes | |
| 48-49 | resource `sql-warehouse` (`CAN_USE`) | **mandatory** | platform tables are Delta on the warehouse |
| 51-56 | resources `serving-small/medium/judge` (`CAN_QUERY`) | yes | the app's service principal queries these endpoints |
| 59-61 | resource `lakebase` | yes (Lakebase demo) | injects `PGHOST`, `PGDATABASE`, `PGUSER`, `PGPORT` |
| 84-90 | job parameters (`app_model` default `mock`, `judge_model` default `databricks-managed-judge`) | yes | first run needs no model access |
| 150-154 | job `--env SERVING_*_ENDPOINT` | yes | |

## D. Profiles (`config/profiles/`)

| File:line | Key | Value | Why |
|---|---|---|---|
| `databricks-serving.yaml:8` | `extends: databricks` | | everything not overridden below comes from `databricks.yaml` |
| `databricks-serving.yaml:11-12` | `gateway.kind`, `base_url` | `databricks_serving`, `${DATABRICKS_HOST}/serving-endpoints` | direct calls; `DATABRICKS_HOST` is set by the runtime |
| `databricks-serving.yaml:20-24` | `models.*.upstream_model` | `${SERVING_*_ENDPOINT:-...}` | endpoint names; defaults are examples to **verify** |
| `databricks-serving.yaml:34` | `platform.usage_source` | `none` | no gateway system table |
| `databricks.yaml:5` | `environment: databricks` | | enables `workspace.yaml` overrides |
| `databricks.yaml:9` | `registry_uri` | `databricks-uc` | prompts in Unity Catalog |
| `databricks.yaml:10` | `mlflow.experiment` | `${LIGHTHOUSE_EXPERIMENT:-/Shared/...}` | set by the app env (C, line 31) and `workspace.yaml` line 18 |
| `databricks.yaml:13` | `mlflow.experiment_per_use_case` | `${LIGHTHOUSE_EXPERIMENT_PER_USE_CASE:-false}` | keep `false` (one shared experiment) until each `<experiment>-<use case>` grants CAN_EDIT to the app's service principal (ADR-030, US2) |
| `databricks.yaml:18-19` | trace storage catalog and schema | `${LIGHTHOUSE_CATALOG}`, `${LIGHTHOUSE_SCHEMA}` | traces in Unity Catalog |
| `databricks.yaml:24` | `registry.prompt_name` | `<catalog>.<schema>.claim_settlement_review` | the prompt the app and notebooks share |
| `databricks.yaml:64-65` | `defaults.app_model`, `judge_model` | `medium`, `judge` | |
| `databricks.yaml:75-77` | `platform.catalog`, `schema_prefix`, `warehouse_id` | env-driven | all platform tables; empty warehouse = first available |
| `databricks.yaml:85-92` | `dialect: databricks`, `identity: databricks_apps` | | keep |
| `databricks.yaml:90-91` | `platform.scorer_store`, `scorer_root` | `${LIGHTHOUSE_SCORER_STORE:-none}`, empty | where scorer files are kept (US3). `none`: scorers cannot be saved. `uc_volume` + `/Volumes/<catalog>/<schema>/<volume>` (existing volume, READ and WRITE VOLUME for the app's service principal), or `s3` + `s3://bucket/prefix` (read and create objects; `boto3`). Not yet tested on a workspace |
| `local-postgres.yaml` | `platform.dataset_store` | `platform` | evaluation datasets in our own tables with a copy in MLflow (US6). Default `unity_catalog`: MLflow datasets in Unity Catalog, needs a `catalog.schema.name` prompt name |
| `local-postgres.yaml` | `platform.scorer_store`, `scorer_root` | `local`, `.lighthouse/scorers` | git-ignored folder; never commit scorer files |
| `local-oidc.yaml` `access.oidc_*` | issuer, client ID, client secret env, redirect URI | local Keycloak | at the client: the Entra ID / Okta app registration's values, `LIGHTHOUSE_OIDC_CLIENT_SECRET` from the secret store, `LIGHTHOUSE_SESSION_SECRET` shared by all replicas; drop `seed_group_mappings` |
| environment | `LIGHTHOUSE_SECRETS_KEY` | empty | at least 32 random characters from the secret store, the same for all replicas and jobs. Encrypts the gateway key and Admin API token entered on the AI Gateway page (ADR-042); without it they cannot be entered there. After a change they are entered again (`src/lighthouse_poc/platform/secret_box.py`) |
| `databricks.yaml` `access` (not set) | `access.mode`, `access.bootstrap_superadmins` | `off`, empty | before AC12: `audit`, and the first admin as `LIGHTHOUSE_BOOTSTRAP_SUPERADMINS=email:<addr>` in the app environment and for notebook 00 / `lighthouse access bootstrap`, never in the repository: installed as the default superadmin at installation, linked at their first sign-in (ADR-028, ADR-044, `src/lighthouse_poc/config.py` `AccessConfig`; profile `local-postgres` shows the pattern) |
| profile `access` (no profile sets it) | `access.alb_arn` | empty | required with `platform.identity: oidc_header` when `access.mode` is `audit` or `enforce` (unless `trust_unsigned_headers`): the ARN of the one load balancer whose sign-in tokens are trusted, for example `${LIGHTHOUSE_ALB_ARN}` from the deployment's settings, never in the repository; the app does not start without it (`src/lighthouse_poc/config.py:253`) |

## E. Notebook widgets (defaults to check)

| Notebook:line | Widget | Default | Set to |
|---|---|---|---|
| `00_workspace_setup.py:49` | `catalog` | `workspace` | your catalog |
| `00_workspace_setup.py:50` | `schema_prefix` | `dev_<user>_` | same as the bundle `platform_prefix` |
| `00_workspace_setup.py:51` | `warehouse_id` | empty | the warehouse id (same as `warehouse_id` in B) |
| `00_workspace_setup.py:52` | `app_name` | `lighthouse-demo-dev` | same as `workspace.yaml:13` |
| `00_workspace_setup.py:53-54` | `vector_search`, `genie` | `false`, `false` | keep `false` |
| `00_workspace_setup.py:55` | `seed_demo_data` | `true` | `true` for the demo |
| `01_prompt_registry_and_eval.py:33-36` | `prompt_name`, `experiment_name` | from the profile | leave (they follow the profile) |
| `02_ai_marketplace_platform_setup.py:48-54` | `catalog`, `schema_prefix`, `warehouse_id`, `vector_search`, `environment` | | same values as notebook 00; `vector_search=false` |
| `04_observability_dashboard.py:81-83` | `catalog`, `schema_prefix`, `warehouse_id` | | same values as notebook 00 |
| `05_prompt_experiments_guide.py:89-92` | `catalog`, `prompt_schema`, `platform_prefix`, `experiment` | `workspace`, `<prefix>lighthouse`, `<prefix>`, `/Workspace/Users/<me>/...-uc-dev` | `experiment` = `workspace.yaml:18`; `prompt_schema` = the bundle schema |
| `06_demo_app_controls.py:58-62` | `app_name`, `lakebase_project`, `catalog`, `platform_prefix`, `session_store` | `lighthouse-demo-dev`, `lighthouse-demo`, ... `lakebase` | match B and A |
| `06_demo_app_controls.py:67` | `genie` | `off` | keep `off` |

Notebooks use profile `databricks-serving` (`NOTEBOOK_PROFILE` in `notebook_support.py`); set the
environment variable `LIGHTHOUSE_PROFILE=databricks` before running to use Unity Gateway.

## F. Things outside the repository

| What | Where | Check |
|---|---|---|
| Lakebase instance, extension `vector` | Lakebase SQL editor | Observability → Lakebase tab |
| `CAN_QUERY` on the three endpoints for **you** (notebooks, job) and for the **app service principal** | Serving → endpoint → Permissions; the bundle grants the app | `platform doctor` model route rows |
| Catalog grants `USE CATALOG`, `CREATE SCHEMA`; schema grants for the app | `platform access-check`, `platform app grants --authoring` | access check all OK |
| Alembic schema at head (0001-0016) | `platform db current` / `upgrade` | `platform verify` PASSED |

## F2. Agent Registry Marketplace (`config/agent_options.yaml`, `config/evals/*.yaml`)

The choices of the create / edit form and of `agent:` blocks. The shipped values work as they are; another
organization changes the lists here, not the code. The loader (`src/lighthouse_poc/platform/agent_options.py`)
refuses a broken file with the file and key named.

| File:line | Key | Shipped | If wrong |
|---|---|---|---|
| `config/agent_options.yaml:9` | `types` (code, label, description) | assistant, workflow, extractor, knowledge, reviewer | an `agent:` block or form with another type is refused; codes `[a-z0-9_]`, unique |
| `config/agent_options.yaml:26` | `statuses` | draft, live, paused, retired | the codes and their order are fixed (`agent_registry.py:174`; a live agent with the app's runtime opens in the app); only labels and descriptions may change |
| `config/agent_options.yaml:32-56` | `risk_tiers` (`how_to_choose`, `factors`, `tiers`) | low, medium, high and four factors | shown behind the **i** next to *Risk tier*; every tier needs code, label and description |
| `config/agent_options.yaml:58` | `app_interfaces` | `[chat, use_case]` | where an agent of this app opens: the chat, or the Use cases page (the studio) |
| `src/lighthouse_poc/platform/agent_registry.py:41` | `RUNTIMES` | `lighthouse_poc.agents.claims_copilot` (chat), `lighthouse_poc.agents.use_case_studio` (use_case) | the runtimes this app can run and where each opens (code: a runtime is a module of the app) |
| `config/evals/<use case>.yaml` `agent:` | an agent configured as a file | `claim_intake_triage`, `claim_evidence_request`, `studio_scorer_draft`, `studio_dataset_draft` | written by revision 0016 and `lighthouse platform agents sync`; the sync sets the agent fields back to the file, `--new-only` adds only agents that are not registered yet |
| `config/evals/<spec>.yaml` `use_case:` | a use case with several prompts | `use_case_studio` (two specs) | optional; specs with the same value share one MLflow experiment (ADR-033) |
| `config/features.yaml:15` | `agent_marketplace` | `true` | the tab and its routes (`/api/agents/marketplace`) are off |
| `config/features.yaml:14` | `agents_old` | `true` | only the earlier read-only list (`#agentsold`, `/api/agents`) is off; safe to switch off |
| environment | `LIGHTHOUSE_PROMPT_LOOKUP_TIMEOUT` | 8 seconds (`api/settings.py:54`) | how long the page waits for the Prompt Registry per agent; more than 0 and at most 300 |

Models and judge models in the form come from `config/model_catalog.yaml` (roles `app` and `judge`, not
`retired`); evaluation specs from `config/evals/`; prompts from the Prompt Registry; the owner team from the
signed-in person's active organization. Creating needs `agent.create`, editing and deleting `agent.edit`
(`config/access/roles.yaml`; developers only for agents they registered).

## G. Required in the app process (what the platform sets or the bundle passes)

`DATABRICKS_HOST` and `DATABRICKS_APP_PORT` (runtime), `LIGHTHOUSE_PROFILE`, `LIGHTHOUSE_FEATURES`,
`LIGHTHOUSE_EXPERIMENT`, `LIGHTHOUSE_CATALOG`, `LIGHTHOUSE_SCHEMA`, `LIGHTHOUSE_PLATFORM_PREFIX`,
`LIGHTHOUSE_ENVIRONMENT`, `LIGHTHOUSE_APP_NAME`, `LIGHTHOUSE_SESSION_STORE`, `LIGHTHOUSE_LAKEBASE_INSTANCE`,
`LIGHTHOUSE_SQLITE_PATH`, `DATABRICKS_WAREHOUSE_ID`, `SERVING_SMALL/MEDIUM/JUDGE_ENDPOINT`, and the Lakebase
`PGHOST`, `PGDATABASE`, `PGUSER`, `PGPORT`. All except the last two groups come from
`resources/lighthouse.yml:29-46`; the Lakebase ones from the `lakebase` app resource.

## H. Not needed for this scope (safe to ignore)

`gateway.base_url`, `secrets.*`, `services.*` (workspace.yaml 20-34), `genie_space_id`,
`LIGHTHOUSE_VS_ENDPOINT`, `UNITY_GATEWAY_*`, `small/medium/judge_model_service`, `KONG_*`,
`docker-compose.yml`, `kong/`, `.env.example`, the optional usage-sync job.

Not needed until background jobs use Lakebase (item Q3; the profiles default to `ops_store.kind: none`):
`LIGHTHOUSE_OPS_STORE` (`config/profiles/databricks*.yaml`, `ops_store.kind`), `LIGHTHOUSE_OPS_PGHOST`,
`LIGHTHOUSE_OPS_PGUSER`, `LIGHTHOUSE_OPS_PGDATABASE` (`ops_store.host`, `user`, `database`: runs outside the app);
locally `LIGHTHOUSE_OPS_DB_URL` (`config/profiles/local-postgres.yaml`, default the local database).
Optional, not needed: `prompt_index.enabled` and `prompt_index.check_seconds` (`config/profiles/local-postgres.yaml`, `databricks.yaml`; `LIGHTHOUSE_PROMPT_INDEX`, `LIGHTHOUSE_PROMPT_INDEX_CHECK_SECONDS`; PF12, ADR-063): the index of prompts and experiments in the operational store is on while `ops_store.kind` is not `none`, and the worker checks it against MLflow every 300 seconds (0: no schedule; a change made in Nebula is still indexed at once). It needs ops revision `ops_0005` (`lighthouse platform ops upgrade`) and the app's identity granted on the operational schema (`platform ops grant`, which covers the new tables).
Optional, not needed: `access.store` in `config/profiles/databricks.yaml` and `local-postgres.yaml` (PF8, ADR-047): `platform` (default) or `ops`, where people, bindings, group mappings, sessions and the audit live; `ops` needs the operational store above and the copy made by `lighthouse access store move` (runbook, *Access tables on the operational store*). On a deployment change the **profile's default**: `LIGHTHOUSE_ACCESS_STORE` (laptop use) is not passed by `app.yaml` or the bundle, and one process on `ops` with the others on `platform` would check people against different tables.
Optional profile section `jobs` (fair use of background jobs, Q2; `config.py` `_jobs_config`): `per_person` (2) and
`per_org` (8) jobs of one kind running at once, `queued_per_person` (20) waiting, `kinds.<kind>.per_person|per_org`
for one kind; the defaults apply when it is left out. A kind may set its own defaults below the profile's override:
`playground.run` 3 per person and 50 per organization (Q7), `eval.run` 1 and 2. To let more people use the Playground
at once raise `jobs.kinds.playground.run.per_org` and `worker.max_concurrent`, or run more workers.
`jobs.inline.records` (200) and `jobs.inline.bytes` (262144, 256 KB): a dataset upload or preview, or a people
file, up to both is answered inside the request; above either it becomes a background job (Q9,
`config.py` `JobsConfig.inline`). Golden adopt is always a job where the worker reaches the platform tables.
Optional profile section `worker` (Q3; `config.py` `_worker_config`): `mode` (`embedded` default, `service`, `off`),
`dequeue_timeout` (5 s), `heartbeat_timeout` (30 s), `batch_size` (4), `max_concurrent` (8), `idle_stop` (300 s,
embedded only; 0 never stops), `cancel_check` (2 s), `health_port` (8790, service only; 0 none), `health_host` (`127.0.0.1`; set `0.0.0.0` in a
container on a private network: `/health` and `/metrics` have no sign-in), `schedules` (true; false: the worker runs
jobs only, never the schedules, as `scripts/jobs_acceptance.py` sets for its workers). `idle_stop` is 0 or at least 60 s.

## Retiring and prompt releases (`config/lifecycle.yaml`, ADR-037, ADR-038)

All optional: a missing file or field means the shipped default. A wrong value stops the app at start with the field named.

| Key | Default | Used by | If wrong |
|---|---|---|---|
| `retire.protected.use_cases` | `[use_case_studio]` | use cases never retired (the app needs them) | start error |
| `retire.protected.prompts` | the two studio prompts | prompts never retired as a whole; the profile's own prompt always is | start error |
| `retire.protected.default_agent` | `true` | the default agent cannot be retired | – |
| `retire.refuse_while.prompt` | `live_agent, saved_configuration, running_evaluation` | what blocks retiring a prompt or its versions | start error (unknown check) |
| `retire.refuse_while.use_case` | `live_agent, open_prompt, running_evaluation` | what blocks retiring a use case | start error |
| `retire.freeze_retired_use_cases` | `true` | refuse every change under a retired use case | – |
| `statuses.<code>.label` / `.tone` | `live`, `active` green (`ok`); `paused` amber; `retired` red; `draft` grey | how a status badge reads and its colour (brand tones only: ok, warn, bad, accent, muted) | start error |
| `columns.use_cases.status` | `true` | the Status column of the Use cases list | – |
| `filters.agents` / `prompts` / `use_cases` | `all / live / retired`, `all / published / retired`, `all / active / retired`; default `all` | the status filter of each list and where it opens | start error |
| `releases.enabled` | `true` | write `prompt_release` on publish, agent changes and retirements | – |
| `releases.keep_previous` | `true` | keep slot `previous` | – |
| `releases.slots.current` / `previous` | `current` / `previous` | slot names in `prompt_release` | start error when equal |
| `releases.sync_actor` / `app_actor` | `lighthouse-sync` / `lighthouse-app` | `created_by` of rows written by the sync / without sign-in | start error when empty |
