# Environments: local and dev (and later stg, prod)

One place holds every per-environment value: `config/environments/<env>.yaml`.

| Environment | Where it runs | Runtime | Workspace | Models |
|---|---|---|---|---|
| `dev` | client Azure Virtual Desktop | Databricks App (no Docker) | client enterprise workspace | client serving endpoints |
| `local` | your laptop | Docker (`docker-compose.local.yml`) | your Databricks Free Edition | Free Edition endpoints |

Everything else is identical: profile `databricks-serving` (direct serving endpoints, no Kong, no Unity Gateway),
the same code, the same switches.

**Database (decided 2026-12-20):** Postgres is the platform's relational database, with **pgvector** (embeddings, semantic cache) and **PgQueuer** (background jobs). In the POC phase it runs on **Databricks Lakebase**; once the dev environment is ready it runs on **Amazon RDS for PostgreSQL**, as the target architecture (AWS + Databricks + Kong) says. Locally: `local-postgres`.

## Choose the environment

`--env <name>` > `LIGHTHOUSE_ENV` > `config/active_env` (committed value: `dev`).

```
python scripts/lh_env.py show                 # what is active and its values
python scripts/lh_env.py --env local check    # validate a file (missing keys, <placeholders>, bad choices)
python scripts/lh_env.py --env local render   # generate the files for it
```

`render` for a `databricks_app` environment writes `app.yaml` (read by the **Deploy** button in the Databricks Apps UI),
`config/workspace.yaml`,
`.databricks/bundle/<target>/variable-overrides.json`, `resources/generated/lakebase.yml` and the settings
block of notebook 08. For a `docker` environment it writes **only** gitignored files (`.env`,
`.lighthouse/workspace.<env>.yaml`), so working on `local` never changes what you ship to the client.
Generated files say so in their header: edit the environment file, then render.

## Local (Docker, Free Edition)

```
export DATABRICKS_TOKEN=<personal access token>      # or put it in .env once; it is never in config/
python scripts/lh_env.py --env local render
docker compose -f docker-compose.local.yml up --build      # http://localhost:8787, /api/health
```

First run on a new Free Edition workspace: create the platform tables once (the container has the CLI):

```
docker compose -f docker-compose.local.yml exec lighthouse-app python - <<'PY'
import os, sys; sys.path.insert(0, "/app/src")
from databricks.sdk import WorkspaceClient
from lighthouse_poc.cli import main
wh = os.environ["DATABRICKS_WAREHOUSE_ID"]
WorkspaceClient().statement_execution.execute_statement(warehouse_id=wh, wait_timeout="50s",
    statement="CREATE SCHEMA IF NOT EXISTS `workspace`.`local_lighthouse`")
C = ["--catalog", "workspace", "--prefix", "local_", "--warehouse", wh]
main(["--profile", "databricks-serving", "platform", "verify", *C, "--no-vectors"])
main(["--profile", "databricks-serving", "platform", "models", "sync", *C])
PY
```

Free Edition has a daily compute limit: when it is used up the warehouse and the model endpoints answer
"could not be processed" / "Cannot create or query foundation model endpoints" until it lifts.

## Dev (client VM)

1. On your laptop (host not needed; `config/environments/dev.local.yaml` present, see below):
   `python scripts/package_release.py` → `dist-release/lighthouse-dev-<sha>.zip`. The zip carries the generated
   files rendered with the workspace's identifiers and `dev.local.yaml` itself, the built UI and `RELEASE.txt`;
   it refuses to build if the tracked generated files are not in their committed form (`lh_env.py clean`).
2. On the VM: delete the old folder, unzip the new one, authenticate the Databricks CLI, then
   `export DATABRICKS_HOST=https://<client-workspace>` and `python scripts/lh_env.py deploy --profile <your-profile>` (render, `bundle validate`, `bundle deploy`;
   `--run` also starts the evaluation job). The environment is `dev` unless `LIGHTHOUSE_ENV` says otherwise.
3. First deploy or a schema change: run notebook 08 (its settings are generated from `dev.yaml`) so the
   Alembic migrations are applied before the new code runs.

## Add stg / prod

Copy `config/environments/_template.yaml` to `stg.yaml`, replace every `<...>`, add the bundle target in
`databricks.yml` if it needs its own app name, then `lh_env.py --env stg check`.

## What differs per environment (all in the file)

Workspace host, catalog, warehouse, schemas and prefix, experiment, Lakebase, session store, the three serving
endpoints, features, and the deviations Genie introduced for the client workspace:
`platform.gateway_usage_source` (`none` = empty `v_gateway_usage`, no USE SCHEMA on `system.ai_gateway`;
read by migrations 0001/0004 through `LIGHTHOUSE_GATEWAY_USAGE_SOURCE`), `platform.embeddings: skipped`
(notebook 08 accepts the embedding verify steps failing) and `lakebase.bind_as_app_resource: false`
(autoscaling Lakebase projects cannot use the `database` app resource type).

## Workspace identifiers are not stored in git

The repository is public, so no environment file and no tracked generated file holds a workspace's identifiers:

- **Host:** `workspace.host` is a placeholder; `render` and `deploy` fill it from the `DATABRICKS_HOST` variable
  of your shell (docker environments also read the gitignored `.env`): `export DATABRICKS_HOST=https://<workspace>`
  on the VM before `lh_env.py deploy`. The zip builders remove `DATABRICKS_HOST` first, so a zip never carries a host.
- **Catalog, SQL warehouse ID, Lakebase project** (`LOCAL_ONLY` in `scripts/lh_env.py`): `<placeholders>` in
  `<env>.yaml`; the real values go in **`config/environments/<env>.local.yaml`** (git-ignored, merged over
  `<env>.yaml`; start from `_local.example.yaml`). Without it, `render`, `deploy` and `check` say which key is
  missing and where it goes.

`render` writes the real values into the generated files, including tracked ones (`app.yaml`,
`config/workspace.yaml`, notebook 08), because a workspace UI upload needs them. **Before committing, run
`python scripts/lh_env.py clean`**: it writes the tracked files back with placeholders (`tests/test_environments.py`
fails until you do). `deploy` cleans up by itself after `bundle deploy`.
