# Setting up and running the platform on Databricks with GitHub Copilot

For developers who let Copilot (agent mode in the editor, or Copilot CLI) drive the setup, and for Copilot itself.
The skill `.github/skills/databricks-setup/` follows this guide step by step. The full reference, with every
command, is `docs/deployment-runbook.md`; this guide says **which** steps, **in which order**, and **what an agent
may do alone**.

## The situation this guide is for

- **Databricks is the backend.** Unity Catalog holds the data and the prompts, MLflow the experiments and
  evaluations, Lakebase (Databricks Postgres) the chat sessions and cache, and a Databricks App serves the UI and
  API. There is **no local stack**: no Docker, no local Postgres, MLflow or gateway on the developer's machine.
- **No Kong gateway yet.** The app and the jobs use the profile `databricks-serving` (the bundle's default):
  model calls go straight to the workspace's **serving endpoints**. Nothing else is needed until Kong exists.
- The project ships **already pointed at Databricks** (`config/environments/dev.yaml`); only the workspace's own
  identifiers are placeholders, and the agent fills them in (next section).
- Developers work on a machine with Python 3.12, the Databricks CLI (1.24.0 or newer), Git and the GitHub CLI.
  Node.js is needed only to change the UI (the release carries the built UI).

## Rules for the agent

1. **A person is signed in, the agent never holds credentials.** The developer runs
   `databricks auth login --host https://<workspace-host> --profile <name>` (OAuth, in the browser) and
   sets `DATABRICKS_CONFIG_PROFILE`. Never write a token, password or secret into a file of the project, a
   command line that is saved, a commit or a pull request. Never ask the developer to paste one into the chat.
2. **Read-only first.** Run the doctor and the access check before anything that creates something. While they
   report `MISSING`, stop and hand the developer the *Ask the workspace administrator* list; do not look for a
   way around a missing permission.
3. **Ask before every step that creates or changes something in the workspace** (migrations, models sync,
   bundle deploy, grants, demo data, starting the app or Lakebase). Say what the step creates, wait for a yes,
   run it, show the result. One step at a time.
4. **Only the environment you were given.** The environment comes from `config/environments/<env>.yaml` (shipped:
   `dev`, profile `databricks-serving`, bundle target `dev`). Never run against a workspace, catalog, schema or
   target whose name says `prod` or `production`, and never deploy another target, unless the maintainers asked
   for it in writing. The `dev` deployment is shared by the team: agree with the maintainers who deploys it.
5. **Workspace values live in configuration, never in code.** The workspace's identifiers go into the
   git-ignored `config/environments/<env>.local.yaml`; `python scripts/lh_env.py render` writes them into the
   generated files, and `python scripts/lh_env.py clean` puts the placeholders back **before every commit**. Never
   commit a workspace host, ID, catalog or warehouse.
6. **Stop what you started.** After a session, stop the app and the Lakebase compute you started (notebook
   `06_demo_app_controls`, step 4, or the app and Lakebase pages).
7. **The Copilot cloud agent does not deploy.** It has no access to the workspace and must not get any. It
   builds and tests code in pull requests; deploying is done by a developer, with Copilot in agent mode or CLI
   on their machine.

## Point the project at Databricks (the agent fills in the details)

The project ships pointed at Databricks, with placeholders: `config/active_env` says `dev`, and
`config/environments/dev.yaml` is the Databricks environment (runtime `databricks_app`, profile
`databricks-serving`, serving endpoint names, Lakebase, experiment). The local stack's settings
(`config/environments/local.yaml`, profiles `local*`) are used only when chosen; never choose them here.
**`lighthouse` uses the profile `local` when none is given**, so every command below passes
`--profile databricks-serving`, and the session sets `LIGHTHOUSE_PROFILE` as a second guard.

The agent finds each value with a read-only command, shows the developer what it found, and writes it only into the
git-ignored files named here:

| Value | Where it goes | How the agent finds it (read-only) |
|---|---|---|
| Workspace host | session variable `DATABRICKS_HOST` (never a file) | `databricks auth describe` (the signed-in profile's host) |
| Catalog | `config/environments/dev.local.yaml` → `workspace.catalog` | `databricks catalogs list`; the developer picks the one the admin assigned (an existing catalog where they may create schemas) |
| SQL warehouse ID | `dev.local.yaml` → `workspace.warehouse_id` | `databricks warehouses list` (prefer serverless, state RUNNING or STOPPED) |
| Lakebase project | `dev.local.yaml` → `lakebase.project` | `databricks database list-database-instances`, or the developer reads it on **Compute → Lakebase** (created in step 6) |
| Serving endpoints (small, medium, judge, embeddings) | `config/environments/dev.yaml` → `models` (names are not secrets) | `databricks serving-endpoints list`; pick chat models for small, medium, judge |
| Experiment path, schema prefix | `config/environments/dev.yaml` → `workspace.experiment`, `workspace.platform_prefix` | keep the shipped values unless the maintainers chose others |

Then, in every new terminal session (PowerShell shown; bash: `export NAME=value`):

```powershell
$env:DATABRICKS_CONFIG_PROFILE = "<name>"          # the developer's `databricks auth login` profile
$env:DATABRICKS_HOST = "https://<workspace-host>"  # from `databricks auth describe`
$env:LIGHTHOUSE_PROFILE = "databricks-serving"
Copy-Item config/environments/_local.example.yaml config/environments/dev.local.yaml   # first time only; fill it in
python scripts/lh_env.py check      # must report no <placeholders> and no missing keys
python scripts/lh_env.py render     # writes config/workspace.yaml, app.yaml, the bundle variables
python scripts/lh_env.py show       # the values every command below uses
```

Take `$CATALOG`, `$PREFIX` (`workspace.platform_prefix`) and `$WAREHOUSE` from `show`. **Pointing check:** `show`
says `runtime: databricks_app` and `profile: databricks-serving`, `config/workspace.yaml` holds no `localhost`, and
`lighthouse --profile databricks-serving platform db current --catalog $CATALOG --prefix $PREFIX --warehouse
$WAREHOUSE` reaches the workspace. If any of these fails, stop and fix the environment before going on.

## Order of the setup

| # | Step | Command | Creates | Agent alone? |
|---|---|---|---|---|
| 0 | Python environment | `python -m venv .venv`, activate, `pip install -e ".[platform,app]"`, `lighthouse --version` | nothing in the workspace | yes |
| 1 | Doctor | `lighthouse --profile databricks-serving platform doctor --catalog $CATALOG --prefix $PREFIX --warehouse $WAREHOUSE --databricks-profile <name>` | `doctor-out/` locally (never commit it) | yes (read-only) |
| 2 | Access check | `lighthouse --profile databricks-serving platform access-check --catalog $CATALOG --prefix $PREFIX --warehouse $WAREHOUSE` | nothing | yes (read-only) |
| 3 | Platform: migrations and checks | `lighthouse --profile databricks-serving platform verify --catalog $CATALOG --prefix $PREFIX --warehouse $WAREHOUSE --no-vectors` (drop `--no-vectors` only when Vector Search is wanted) | schemas `<prefix>ai_marketplace`, `_ai_observability`, `_ai_knowledge`, `_ai_claims` (Unity Catalog), tables, synthetic data; calls each model once through its serving endpoint | **ask first** |
| 4 | Models | `lighthouse --profile databricks-serving platform models sync --catalog $CATALOG --prefix $PREFIX --warehouse $WAREHOUSE` | model catalog and prices in Unity Catalog | **ask first** |
| 5 | Default superadmin | with `LIGHTHOUSE_BOOTSTRAP_SUPERADMINS=email:<address>` set by the developer from the environment's secret configuration (never in a file of the project): `$env:LIGHTHOUSE_CATALOG = $CATALOG; $env:LIGHTHOUSE_PLATFORM_PREFIX = $PREFIX`, then `lighthouse --profile databricks-serving access bootstrap` | the first superadmin, invited | **ask first** |
| 6 | Lakebase | in the UI: **Compute → Lakebase Postgres → Create** (the name in `lakebase.project`, 1 CU); in its SQL editor `CREATE EXTENSION IF NOT EXISTS vector;`; then `lh_env.py render` again. `lighthouse platform lakebase check` says what is still missing. Optional: `lakebase.bind_as_app_resource: postgres` with `lakebase.database_id` binds the project to the app (needs Can Manage on the project) | Lakebase project | the developer does it |
| 7 | Deploy | `python scripts/lh_env.py deploy --profile <name>` (render, `databricks bundle validate` and `deploy` for the environment's target, then clean) | schema for prompts, MLflow experiments, jobs, the app `lighthouse-demo-dev` (profile `databricks-serving` inside the app) | **ask first** |
| 8 | App grants | `$SP = (databricks apps get lighthouse-demo-dev -o json \| ConvertFrom-Json).service_principal_client_id`, then `lighthouse --profile databricks-serving platform app grants --catalog $CATALOG --prefix $PREFIX --warehouse $WAREHOUSE --principal $SP --prompt-schema <workspace.app_prompt_schema from show> --authoring` | Unity Catalog grants and experiment access for the app | **ask first** |
| 8b | Lakebase access for the app | `lighthouse --profile databricks-serving platform lakebase grant-app --app lighthouse-demo-dev` (read-only report), then the same with `--apply` | the app's Lakebase role; schema `lighthouse_app` handed to it; job grants on `lighthouse_ops` | **ask first** (show the report) |
| 8c | Lasting background jobs (optional) | set `lakebase.ops_store: lakebase`; with `LIGHTHOUSE_OPS_STORE=lakebase` and `LIGHTHOUSE_OPS_PGHOST` (the direct host), `LIGHTHOUSE_OPS_PGUSER`, `LIGHTHOUSE_OPS_PGDATABASE` set: `lighthouse platform ops upgrade`, then `lighthouse platform ops grant --principal $SP`; deploy. `/api/health/deep` → `job_queue` shows `in_use: pgqueuer` | schema `lighthouse_ops` in Lakebase; grants for the app | **ask first** |
| 9 | Demo data (optional) | `lighthouse --profile databricks-serving platform seed import --catalog $CATALOG --prefix $PREFIX --warehouse $WAREHOUSE --dir seed/demo --app-name lighthouse-demo-dev --prompt-schema <workspace.app_prompt_schema>` | prompts, datasets, evaluation runs from the release | **ask first** |
| 10 | Start | `databricks bundle run lighthouse_demo -t dev`, then `databricks apps get lighthouse-demo-dev` for the URL | the running app | **ask first** |
| 11 | Check | open the app; notebook `07_workspace_doctor` (or the app's `#doctor` page); `lighthouse --profile databricks-serving platform db current --catalog $CATALOG --prefix $PREFIX --warehouse $WAREHOUSE` shows the revision at head | nothing | yes (read-only); `GET <app-url>/api/health/deep` → `conversation_store` shows `in_use: lakebase` and `fallback: false` (else step 8b, then restart the app) |
| 12 | Before any commit | `python scripts/lh_env.py clean`, then `git status` shows no generated file with workspace values | nothing | yes |

`docs/deployment-runbook.md` writes `--profile databricks` (Unity Gateway). Without Unity Gateway use
`databricks-serving`, as above; the notebooks already do.

Without a terminal, the same steps run in the workspace: notebook `00_workspace_setup` (steps 0-4, profile
`databricks-serving`; the deploy between steps 2 and 3 is the **Deployments** panel of `databricks.yml`), then
notebook `06_demo_app_controls` to start and stop. Every step is idempotent: re-running is safe.

**What each Databricks service is used for**

| Service | Used for | Set up by |
|---|---|---|
| Unity Catalog | platform tables (`<prefix>ai_*` schemas), prompts (`workspace.app_prompt_schema`), synthetic data, tool functions | steps 3, 4, 7 |
| MLflow | experiments per use case, evaluation runs and judges, prompt versions, review decisions | step 7 (experiments), the app and the evaluation job |
| Lakebase | chat sessions, semantic cache; the app's Postgres | step 6, used by the app after deploy |
| Databricks App | the UI and API (`lighthouse-demo-dev`), signed in through the workspace | steps 7, 8, 10 |
| Serving endpoints | chat, judges and embeddings (profile `databricks-serving`) | the workspace; names in `config/environments/dev.yaml` → `models` |

## Models without Kong

Look up the endpoint names with `databricks serving-endpoints list` (or **Serving**) and put them in
`config/environments/dev.yaml` → `models` (`small`, `medium`, `judge`, `embed`); `lh_env.py render` carries them into
`config/workspace.yaml`, the bundle variables and `app.yaml`. The app's service principal needs **CAN_QUERY** on each
endpoint (the bundle binds them). Never change code to change a model.

## When Kong is installed

Today the Databricks profiles reach models through serving endpoints (`databricks-serving`) or Unity Gateway
(`databricks`); the Kong connection that an administrator enters on **AI Gateway → Configure connection** is used
only by a profile whose gateway is Kong. So Kong on Databricks is one planned piece of work, not a setting:

1. A backlog item for a profile that extends `databricks-serving` with `gateway.kind: kong`, and the bundle
   variable `profile` set to it for the environment (a pull request, reviewed like any other).
2. `LIGHTHOUSE_SECRETS_KEY` in the app's secret configuration (the gateway key is stored encrypted with it).
3. A platform team admin or superadmin enters Kong's address, key and Admin API on **AI Gateway → Configure
   connection**; the page shows what is in force and what to ask the Kong team for.
4. Test with the developer's `dev` deployment before anyone else moves.

## Developing without a local stack

- Code and tests run on the developer's machine without Docker: `python3 scripts/check_before_pr.py --no-postgres`
  runs everything except the Postgres platform tests, and says so in its summary; CI (`test`) runs those with its
  own Postgres, so a pull request is still checked completely. With Docker available, leave the option off.
- Try a change in the workspace: with the maintainers' agreement, deploy the branch to the `dev` environment
  (steps 7 and 10) and use the app there; run `lh_env.py clean` before committing. Apply new Alembic revisions first (`lighthouse --profile databricks-serving platform db upgrade --catalog
  $CATALOG --prefix $PREFIX --warehouse $WAREHOUSE`), never after the code.
- Never point tests at the workspace; tests use mocks and the CI Postgres.

## When something fails

Show the developer the failing step, the printed lines (`OK` / `FAIL` / `MISSING` / `SKIPPED`) and any reference in
an error notice of the app. `SKIPPED` with a reason is not a failure (a feature the workspace lacks). The
*Troubleshooting* section of `docs/deployment-runbook.md` covers Lakebase, Genie, Vector Search and model access.
Do not retry a refused permission another way.
