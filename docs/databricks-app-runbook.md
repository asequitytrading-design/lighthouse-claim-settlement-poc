# Run Lighthouse end to end in a Databricks App (no Docker, no Kong, no AI Gateway)

Scope of this guide: **prompt registry, evaluations, observability, Lakebase and scorers** (judges),
running as one Databricks App plus the SQL warehouse, Unity Catalog, MLflow and Lakebase of a client
workspace. Everything else (agents / Claims Copilot, Genie, Vector Search, model catalog, AI Gateway
page, Doctor page) is switched off by feature flags and can be switched back on later:
see [`feature-flags.md`](feature-flags.md). Every required config field with file and line:
[`required-config.md`](required-config.md). Decision record: ADR-027 in [`decisions.md`](decisions.md).

Synthetic data only. A human examiner makes all settlement decisions.

> **Status.** The code paths here are tested offline (unit tests, bundle consistency tests, UI
> type-check). They have **not yet been run on the client workspace**. Treat the first run as the
> proof, and use steps 1 and 3 (access check, doctor) to find what is missing before you deploy.

## How the pieces fit

```
Databricks App (apps/lighthouse_demo/serve.py: FastAPI + built React UI)
  ├─ model calls ──► serving endpoints  <host>/serving-endpoints   (profile databricks-serving, no gateway)
  ├─ platform tables (eval runs, usage, release decisions) ──► SQL warehouse ──► Unity Catalog
  ├─ prompts (Prompt Registry) + eval runs + traces ──► MLflow (Unity Catalog, workspace experiment)
  └─ app state / status card ──► Lakebase (Postgres; sessions, pgvector cache)
Jobs (prompt-eval job) ──► same profile, same code
```

What disappears compared with the local stack: Docker, Kong (+ its Postgres and decK seed), the
local MLflow server, Ollama and the local `demo-pg`. They stay in the repository for local
development but are never deployed (`databricks.yml` `sync.exclude`).

## Shortcut: notebook 08 and the Genie script

Two ways to do steps 2-7 below with less typing:

- **[`notebooks/08_client_setup_standalone.py`](../notebooks/08_client_setup_standalone.py)**: one notebook with every
  setting hard-coded in its `CONFIG` cell (no config file is read for workspace values). Run it with
  `AFTER_DEPLOY = False` for the access pre-flight, model probe, schemas, migrations, model catalog,
  experiment, pgvector extension and `variable-overrides.json` (steps 2-5 and the variables of step 6).
  Deploy from a terminal (step 6; a notebook cannot run the CLI). Then run it again with
  `AFTER_DEPLOY = True` for app grants, demo data and smoke checks (steps 7-8).
- **[`genie-deploy-script.md`](genie-deploy-script.md)**: the same sequence written for Genie Code, with the
  values to use, what a human must do first (serving endpoint names, the `/Workspace/Shared/...` folder,
  catalog rights, the built `dist/`, the Lakebase `vector` extension) and the check after each step.

Keep real workspace values only in your working copy: the repository holds placeholders, and
`scripts/build_handover.py` fails on a workspace host.

## 0. What you need (ask the client admin for these first)

| Need | Why | How to check |
|---|---|---|
| Unity Catalog with a catalog where you may create schemas (`USE CATALOG`, `CREATE SCHEMA`) | prompts, platform tables | Catalog Explorer: **Create schema** enabled |
| A SQL warehouse (serverless preferred) you can use | platform tables, observability | **SQL Warehouses** lists one |
| Serverless compute for notebooks and jobs | notebooks, eval job | a notebook attaches to **Serverless** |
| Databricks Apps | the UI and API | **Compute → Apps** visible |
| Lakebase (Postgres) | the Lakebase demo | **Compute → Lakebase** visible |
| Serving endpoints for the models (Foundation Model APIs) and `CAN_QUERY` for you | model calls and LLM judges | **Serving** lists `databricks-*` endpoints |
| MLflow 3 with prompts in Unity Catalog | prompt registry, evaluations | **Experiments** and a **Prompts** tab |

No Docker, no Kong and no AI Gateway are needed. If the workspace has no serving endpoint you may
query, the demo still runs with the mock model and `databricks-managed-judge` (step 8, "Fallbacks").

## 1. Get the code into the workspace

Either route works (full detail: [`deployment-runbook.md`](deployment-runbook.md), Route A or B).

**Route A, terminal on the virtual desktop** (PowerShell, Python 3.12 and the Databricks CLI 1.24+):

```powershell
Expand-Archive "$HOME\Downloads\lighthouse-claim-settlement-poc.zip" -DestinationPath C:\work -Force
Set-Location C:\work\lighthouse-claim-settlement-poc
python -m venv .venv; .\.venv\Scripts\Activate.ps1
pip install -e ".[platform,app]"
databricks auth login --host https://<workspace-host> --profile client   # choose your own profile name
$env:DATABRICKS_CONFIG_PROFILE = "client"
```

**Route B, workspace only:** import the project folder into **Workspace → Users → you →
lighthouse-claim-settlement-poc** (Git folder or zip upload) and run the notebooks from there.

Node.js (with npm) is only needed when you rebuild the UI (step 6); the zip normally ships the built UI.

## 2. Fill `config/workspace.yaml` (the one per-workspace file)

Open `config/workspace.yaml` and replace every `<...>`:

| Line | Key | Put |
|---|---|---|
| 12 | `host` | `https://<workspace>.cloud.databricks.com` |
| 13 | `app_name` | the app name you will create, e.g. `lighthouse-demo-dev` |
| 15 | `lakebase.project` | Lakebase instance name, e.g. `lighthouse-demo` (created in step 5) |
| 16 | `lakebase.branch` | any value on a provisioned instance (autoscaling projects: the branch, e.g. `main`) |
| 17 | `lakebase.database` | `databricks_postgres` |
| 18 | `experiment` | `/Workspace/Users/<you>/lighthouse-claim-settlement-poc-uc-dev` |
| 28-30 | `model_routes.small/medium/judge` | **serving endpoint names** from Serving → endpoints |
| 31 | `model_routes.embed-default` | any value (only used when the vector feature is on) |

Leave lines 20, 21, 23 (`secrets`, `gateway`) as `not-used` and line 34 (`services`) as `{}`:
there is no gateway key and nothing reads them. Never put a secret value in the file.

## 3. Access check and doctor (read-only)

```powershell
$CATALOG="workspace"; $WAREHOUSE="<warehouse-id>"; $PREFIX="dev_<you>_"
lighthouse --profile databricks-serving platform access-check --catalog $CATALOG --prefix $PREFIX --warehouse $WAREHOUSE
lighthouse --profile databricks-serving platform doctor --catalog $CATALOG --prefix $PREFIX --warehouse $WAREHOUSE --databricks-profile client
```

Each `MISSING` line carries the exact request for the admin (for example `GRANT CREATE SCHEMA ...`).
The doctor also checks that each `model_routes` value is a serving endpoint you can see. Repeat
until nothing is `MISSING`. Notebook route: run `notebooks/00_workspace_setup` steps 0a and 0b.

> Note: at the time of writing, tests for the access check and the notebook doctor have failures
> caused by uncommitted edits in `platform/access_check.py`; resolve those before relying on them.

## 4. Platform tables (migrations)

```powershell
lighthouse --profile databricks-serving platform verify --catalog $CATALOG --prefix $PREFIX --warehouse $WAREHOUSE --no-vectors
lighthouse --profile databricks-serving platform models sync --catalog $CATALOG --prefix $PREFIX --warehouse $WAREHOUSE
```

`verify` applies **all** Alembic revisions up to the head (0001 to 0015; the app refuses to write
rows while the schema is behind head). It creates the schemas `<prefix>ai_marketplace`,
`<prefix>ai_observability`, `<prefix>ai_knowledge`, `<prefix>ai_claims`; the claims and
knowledge tables are unused while those features are off, and harmless. `--no-vectors` skips Vector
Search. Every step must be `PASSED` or `SKIPPED` with a reason.
Notebook route: `00_workspace_setup` step 1 (vector_search = false).

## 5. Lakebase

1. **Compute → Lakebase → Create** a database instance named like `lakebase.project` (smallest size).
2. In its SQL editor, as the owner, once: `CREATE EXTENSION IF NOT EXISTS vector;`
3. The bundle binds it to the app (`resources/lighthouse.yml` resource `lakebase`), which injects
   `PGHOST`, `PGDATABASE`, `PGUSER`, `PGPORT`. The app creates its own schema `lighthouse_app` and
   tables on first start.

No Lakebase on the workspace: set the bundle variable `session_store` to `sqlite` and switch the
`lakebase` feature off (`features: "-lakebase"`); see [`feature-flags.md`](feature-flags.md).

**Background jobs** (ADR-048, operational store `lighthouse_ops` on the same Lakebase):
1. Put the endpoint's **direct** host in `config/environments/<env>.local.yaml` as `lakebase.host` (Compute →
   Lakebase → the branch → Connect; never the host that ends in `-pooler`: its transaction pooler drops
   LISTEN/NOTIFY and the store refuses it). With a host, the bundle sets `ops_store=lakebase`; without one, jobs stay
   in memory as before.
2. As the identity that owns the schema (the one that runs migrations), from a laptop or notebook:
   `LIGHTHOUSE_OPS_PGHOST=<direct host> LIGHTHOUSE_OPS_PGUSER=<you> lighthouse --profile databricks-serving platform ops upgrade`,
   then `... platform ops grant --principal <app service principal's application ID>` (use the schema, read and write
   its tables, also those a later revision adds; never ownership). Run both again after every release with an
   operational-store revision.
3. The worker runs **embedded in the app** (default; on Free Edition the only choice: one app, and an always-on
   worker would keep Lakebase's compute running). On an enterprise workspace it can run as its own continuous
   serverless job: include `resources/optional/worker.yml`, grant the deploying identity as in step 2, deploy, and set
   `LIGHTHOUSE_WORKER_MODE=service` for the app. Test it where it runs: the same task once with `probe` in place of
   `run` (wake-up and throughput, `scripts/worker.py`).

## 6. Build the UI and deploy the bundle

```powershell
# skip the next line if the zip already contains apps\lighthouse_demo\web\dist (check that index.html is there)
cd apps\lighthouse_demo\web; npm ci; npm run build; cd ..\..\..

lighthouse platform workspace bundle-vars --catalog $CATALOG --warehouse $WAREHOUSE
# writes .databricks\bundle\dev\variable-overrides.json: catalog, warehouse_id, lakebase_instance,
# lakebase_database, small/medium/judge_serving_endpoint (and the legacy *_model_service variables)

databricks bundle validate -t dev
databricks bundle deploy   -t dev
```

The defaults deploy the app with profile `databricks-serving` and the shipped feature set
(`features` variable empty). The deploy creates: schema `<prefix>lighthouse` (prompts), two MLflow
experiments, the job `lighthouse-prompt-eval-dev`, and the app `lighthouse-demo-dev` with resources
`sql-warehouse`, `serving-small/medium/judge` (CAN_QUERY) and `lakebase`. The hourly Unity Gateway
usage sync job is not deployed (it lives in `resources/optional/`).

## 7. App grants and demo data

```powershell
$SP = (databricks apps get lighthouse-demo-dev -o json | ConvertFrom-Json).service_principal_client_id
lighthouse --profile databricks-serving platform app grants --catalog $CATALOG --prefix $PREFIX --warehouse $WAREHOUSE `
  --principal $SP --prompt-schema "${PREFIX}lighthouse" --authoring
lighthouse --profile databricks-serving platform seed import --catalog $CATALOG --prefix $PREFIX --warehouse $WAREHOUSE `
  --dir seed\demo --app-name lighthouse-demo-dev --prompt-schema "${PREFIX}lighthouse"
```

`--authoring` lets the app register prompt versions, record reviews and publish. The seed pack
loads prompts with `@champion`, datasets, evaluation runs and decisions so every page has content.
Notebook route: `00_workspace_setup` steps 2 (bundle variables), 3 (grants), 4 (seed).

## 8. Start the app and smoke-test the five features

```powershell
databricks bundle run lighthouse_demo -t dev
python scripts\demo_env.py status          # app state and URL
```

Open the app URL. Checklist (also `GET /api/health/deep`, signed in, which reports `features` and `lakebase`; `/api/health` is liveness only):

| # | Feature | Where | Expected |
|---|---|---|---|
| 1 | Prompt registry | Prompt Registry | the seeded prompt with versions; `@champion` shown |
| 2 | Evaluations | Evaluations → Run evaluation | a run starts; verdict and score appear; Review & publish shows the evidence |
| 3 | Scorers | Evaluations → judges toggle; Prompt Scorers | LLM judges score the run; the Prompt Scorers page lists every scorer with its latest pass rate |
| 4 | Observability | Observability → Overview, Traces | model calls from the evaluation (app-recorded; no gateway rows) |
| 5 | Lakebase | Observability → Lakebase tab; Home → Platform | `connected`, schema `lighthouse_app`, `pgvector installed`, table counts |
| - | Switched off | `/#agents`, `/#gateway`, `/#doctor` | not in the left panel; the address opens Home |

**Fallbacks** when models are not reachable: run the job with the mock model and the managed judge:
`databricks bundle run lighthouse_prompt_eval -t dev` (defaults: `app_model=mock`,
`judge_model=databricks-managed-judge`). With a real model:
`--params app_model=medium,scorer_mode=llm-judges,judge_model=judge`.

## 9. Suggested demo order (10 minutes)

1. Home: what needs attention. 2. Prompt Registry: versions, aliases, the diff. 3. Run an evaluation:
hard gates, rubric, judges, one review score. 4. Review & publish: evidence bound to the approval;
the human decision moves `@champion`. 5. Observability: calls, tokens, latency, cost per model, traces.
6. Lakebase tab: the live store. The presenter says "demo" and "synthetic"; the UI does not.

## 10. Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `bundle validate` or deploy: serving endpoint not found | the endpoint name in `variable-overrides.json` is wrong; copy it from Serving → endpoints |
| Model call `403`/`PERMISSION_DENIED` | the app's service principal lacks `CAN_QUERY`: confirm the `serving-*` app resources deployed, or grant it on the endpoint page |
| Model call `404` / endpoint not found | `model_routes` holds a Unity Gateway name (`system.ai.*`) or a wrong endpoint; use endpoint names |
| Observability shows no rows | no model call has run yet, or the schema is behind head: `lighthouse platform db current`, then `db upgrade` |
| Lakebase card says `fell back to sqlite` | instance stopped, not bound, or `PGHOST` missing; start it, redeploy, read the app log line `session_store_fallback` |
| Lakebase `pgvector missing` | run `CREATE EXTENSION IF NOT EXISTS vector;` as the instance owner |
| Left panel shows too much or too little | `features` bundle variable or `config/features.yaml`; see `feature-flags.md` |
| Experiment not writable | `experiment` in `workspace.yaml` points at a folder you cannot write; use your own `/Workspace/Users/<you>/...` |
