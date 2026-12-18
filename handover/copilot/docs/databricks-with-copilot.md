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
4. **Only the developer's own space.** Use the personal prefix `dev_<user>_` and the bundle target `dev`. Never
   run against a workspace, catalog or schema whose name says `prod` or `production`, and never deploy another
   target, unless the maintainers asked for it in writing.
5. **Workspace values live in configuration, not code.** `config/workspace.yaml` (host, app, Lakebase,
   experiment, model routes) and the git-ignored `config/environments/<env>.local.yaml` (catalog, SQL warehouse
   ID, Lakebase project). Never put a workspace host, ID or catalog into code, tests or a commit.
6. **Stop what you started.** After a session, stop the app and the Lakebase compute you started (notebook
   `06_demo_app_controls`, step 4, or the app and Lakebase pages).
7. **The Copilot cloud agent does not deploy.** It has no access to the workspace and must not get any. It
   builds and tests code in pull requests; deploying is done by a developer, with Copilot in agent mode or CLI
   on their machine.

## Order of the setup

Set these once per session (PowerShell shown; in bash use `export NAME=value`):

```powershell
$env:DATABRICKS_CONFIG_PROFILE = "<name>"
databricks current-user me                     # the developer's account
databricks warehouses list                     # pick a SQL warehouse ID
$CATALOG = "<catalog the admin assigned>"; $WAREHOUSE = "<warehouse-id>"
$ME = (databricks current-user me -o json | ConvertFrom-Json).userName
$PREFIX = "dev_" + (($ME.Split("@")[0].ToLower()) -replace "[^a-z0-9]+", "_").Trim("_") + "_"
```

| # | Step | Command (route A of the runbook) | Creates | Agent alone? |
|---|---|---|---|---|
| 0 | Python environment | `python -m venv .venv`, activate, `pip install -e ".[platform,app]"`, `lighthouse --version` | nothing in the workspace | yes |
| 1 | Doctor | `lighthouse --profile databricks platform doctor --catalog $CATALOG --prefix $PREFIX --warehouse $WAREHOUSE --databricks-profile <name>` | `doctor-out/` locally (never commit it) | yes (read-only) |
| 2 | Access check | `lighthouse --profile databricks platform access-check --catalog $CATALOG --prefix $PREFIX --warehouse $WAREHOUSE` | nothing | yes (read-only) |
| 3 | Platform: migrations and checks | `lighthouse --profile databricks platform verify --catalog $CATALOG --prefix $PREFIX --warehouse $WAREHOUSE` | schemas `<prefix>ai_marketplace`, `_ai_observability`, `_ai_knowledge`, `_ai_claims` (Unity Catalog), tables, synthetic data | **ask first** |
| 4 | Models | `lighthouse --profile databricks platform models sync --catalog $CATALOG --prefix $PREFIX --warehouse $WAREHOUSE` | model catalog and prices in Unity Catalog | **ask first** |
| 5 | Default superadmin | with `LIGHTHOUSE_BOOTSTRAP_SUPERADMINS=email:<address>` set by the developer from the environment's secret configuration (never in a file of the project): `$env:LIGHTHOUSE_CATALOG = $CATALOG; $env:LIGHTHOUSE_PLATFORM_PREFIX = $PREFIX`, then `lighthouse --profile databricks access bootstrap` | the first superadmin, invited | **ask first** |
| 6 | Lakebase | in the UI: **Compute → Lakebase Postgres → Create** `lighthouse-demo` (1 CU); in its SQL editor `CREATE EXTENSION IF NOT EXISTS vector;` | Lakebase project | the developer does it |
| 7 | Bundle variables | fill `config/workspace.yaml` (serving endpoint names under `model_routes`, see below), then `lighthouse platform workspace bundle-vars --catalog $CATALOG --warehouse $WAREHOUSE` | `.databricks/bundle/dev/variable-overrides.json` locally | yes |
| 8 | Deploy | `databricks bundle validate -t dev`, then `databricks bundle deploy -t dev` | schema `<prefix>lighthouse` (prompts), MLflow experiments, jobs, the app `lighthouse-demo-dev` | **ask first** |
| 9 | App grants | `$SP = (databricks apps get lighthouse-demo-dev -o json \| ConvertFrom-Json).service_principal_client_id`, then `lighthouse --profile databricks platform app grants --catalog $CATALOG --prefix $PREFIX --warehouse $WAREHOUSE --principal $SP --prompt-schema "${PREFIX}lighthouse" --authoring` | Unity Catalog grants and experiment access for the app | **ask first** |
| 10 | Demo data (optional) | `lighthouse --profile databricks platform seed import --catalog $CATALOG --prefix $PREFIX --warehouse $WAREHOUSE --dir seed/demo --app-name lighthouse-demo-dev --prompt-schema "${PREFIX}lighthouse"` | prompts, datasets, evaluation runs from the release | **ask first** |
| 11 | Start | `databricks bundle run lighthouse_demo -t dev`, then `databricks apps get lighthouse-demo-dev` for the URL | the running app | **ask first** |
| 12 | Check | open the app; notebook `07_workspace_doctor` (or the app's `#doctor` page); `lighthouse --profile databricks platform db current --catalog $CATALOG --prefix $PREFIX --warehouse $WAREHOUSE` shows the revision at head | nothing | yes (read-only) |

Without a terminal, the same steps run in the workspace: notebook `00_workspace_setup` (steps 0-4; the deploy
between steps 2 and 3 is the **Deployments** panel of `databricks.yml`), then notebook `06_demo_app_controls` to
start and stop. Every step is idempotent: re-running is safe.

**What each Databricks service is used for**

| Service | Used for | Set up by |
|---|---|---|
| Unity Catalog | platform tables (`<prefix>ai_*` schemas), prompts (`<prefix>lighthouse`), synthetic data, tool functions | steps 3, 4, 8 |
| MLflow | experiments per use case, evaluation runs and judges, prompt versions, review decisions | step 8 (experiments), the app and the evaluation job |
| Lakebase | chat sessions, semantic cache; the app's Postgres | step 6, bound to the app at deploy |
| Databricks App | the UI and API (`lighthouse-demo-dev`), signed in through the workspace | steps 8, 9, 11 |
| Serving endpoints | chat, judges and embeddings (profile `databricks-serving`) | the workspace; names in `config/workspace.yaml` |

## Models without Kong

Look up the endpoint names in **Serving** (or `databricks serving-endpoints list`). Put them in
`config/workspace.yaml` → `model_routes` (`small`, `medium`, `judge`, `embed-default`) or pass them at deploy with
`--var small_serving_endpoint=<name>` (also `medium_serving_endpoint`, `judge_serving_endpoint`). The app's service
principal needs **CAN_QUERY** on each endpoint (the bundle binds them). Never change code to change a model.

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
- Try a change in the workspace: deploy the branch to the developer's own `dev` target (steps 8 and 11) and use the
  app there. Apply new Alembic revisions first (`lighthouse --profile databricks platform db upgrade --catalog
  $CATALOG --prefix $PREFIX --warehouse $WAREHOUSE`), never after the code.
- Never point tests at the workspace; tests use mocks and the CI Postgres.

## When something fails

Show the developer the failing step, the printed lines (`OK` / `FAIL` / `MISSING` / `SKIPPED`) and any reference in
an error notice of the app. `SKIPPED` with a reason is not a failure (a feature the workspace lacks). The
*Troubleshooting* section of `docs/deployment-runbook.md` covers Lakebase, Genie, Vector Search and model access.
Do not retry a refused permission another way.
