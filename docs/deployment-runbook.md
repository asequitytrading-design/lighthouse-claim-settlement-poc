# Deployment runbook: Lighthouse demo on a Databricks workspace

How to deploy the claims copilot demo (MCP agent, API, conversational UI on Databricks Apps,
evaluation job) to a new Databricks workspace from a **Windows 11 virtual desktop** with a
**developer account**. Everything is synthetic data. A human examiner makes all decisions.

Two routes reach the same result:

- **Route A: Databricks CLI** from the virtual desktop (recommended, about 45 minutes).
- **Route B: workspace UI only**: upload the code, run notebooks, deploy from the workspace.

Both routes run the same setup steps, in the same order:

| # | Step | Creates |
|---|---|---|
| 0a | Doctor | nothing (read-only): compares `config/workspace.yaml` with the workspace, lists what differs and the access you have and lack, writes `doctor-out/` |
| 0 | Access check | nothing (read-only): every missing permission or feature, with the exact request for the workspace admin |
| 1 | Platform setup | schemas `<prefix>ai_marketplace`, `<prefix>ai_observability`, `<prefix>ai_knowledge`, `<prefix>ai_claims` (40 synthetic cases, 160 documents, tool function `get_claim_case`), model catalog and rate card, knowledge base, Vector Search endpoint `lighthouse-vs` + index |
| 2 | Genie space | Genie space "Lighthouse claims (<prefix>)" over the synthetic claims tables |
| 3 | Lakebase | Postgres project `lighthouse-demo` (chat sessions + semantic cache) |
| 4 | Bundle deploy | schema `<prefix>lighthouse` (prompts), MLflow experiments, jobs `lighthouse-prompt-eval-dev` and `lighthouse-platform-usage-sync-dev`, app `lighthouse-demo-dev` |
| 5 | App grants | Unity Catalog grants for the app's service principal (authoring from the app), CAN_EDIT on its experiment |
| 6 | Demo data | the seed pack in the zip (`seed/demo`): prompts with every version and `@champion`, evaluation datasets with their history, evaluation runs and case results, release decisions, app settings (ADR-024) |
| 7 | Start, warm up, share | app URL |

With the seed pack (step 6) the app shows the same prompts, datasets, evaluations and decisions as
our demo workspace right after the setup; running an extra evaluation job is optional.

`<prefix>` is the personal development prefix, `dev_<user>_` (from the user name: `jane.doe@corp.com`
becomes `dev_jane_doe_`). The bundle's `dev` target and the notebooks use the same prefix.

---

## 1. Workspace prerequisites (check with the workspace admin first)

| Feature | Used for | Check |
|---|---|---|
| Unity Catalog, with a catalog the developer may create schemas in | all data, prompts, traces | Catalog Explorer: catalog visible, **Create schema** enabled |
| Serverless compute for notebooks and jobs | jobs and notebooks (environment version 5, Python 3.12) | a notebook attaches to **Serverless** |
| A SQL warehouse (serverless preferred) | migrations, dashboard queries, Genie | SQL Warehouses lists at least one |
| Databricks Apps | the demo UI + API | **Compute → Apps** is visible |
| Lakebase (Databricks Postgres) | sessions + semantic cache | **Compute → Lakebase/Database** is visible |
| Mosaic AI Vector Search | examiner guidance retrieval | **Compute → Vector Search** is visible; one endpoint is enough |
| Genie (AI/BI) | portfolio questions | **Genie** in the sidebar |
| Foundation models through AI Gateway (`system.ai.*`) | chat, judges, embeddings | **Serving** lists the models below |
| Managed MCP servers (Unity Catalog functions, Vector Search, Genie) | agent tools | workspace **Previews** page: managed MCP servers enabled |
| MLflow 3 with prompts in Unity Catalog | prompt registry, evaluations | **Experiments** and the **Prompts** tab available |

Models the demo uses by default (`config/model_catalog.yaml`):

| Logical name | Model service | Role |
|---|---|---|
| alt-qwen-next (app default) | `system.ai.qwen3-next-80b-a3b-instruct` | copilot |
| small | `system.ai.gpt-oss-20b` | app |
| medium | `system.ai.qwen35-122b-a10b` | app |
| judge | `system.ai.gpt-oss-120b` | LLM judge |
| alt-llama | `system.ai.llama-4-maverick` | candidate |
| embed-default | `system.ai.qwen3-embedding-0-6b` | embeddings |

If the workspace offers different models, change **only** `config/model_catalog.yaml` (and the
matching rows in `config/model_pricing.yaml`), plus the bundle variables `small_model_service`,
`medium_model_service` and `judge_model_service` (step A7). Do not change code.

If a feature is missing, the platform check reports it as `SKIPPED` with the reason and does not fail.
The demo needs Apps, Unity Catalog, a SQL warehouse and at least one chat model. Lakebase, Genie and
Vector Search each turn off a part of the demo when they are missing (see Troubleshooting).

## 2. Developer account permissions

For the demo the developer account deploys and owns everything. It needs:

**Workspace level**

| Permission | Why |
|---|---|
| Workspace user with **Databricks SQL access** and **Workspace access** entitlements | notebooks, SQL warehouse, Genie |
| **Allow unrestricted cluster creation** not needed; **serverless** access needed | jobs and notebooks run on serverless |
| **CAN_USE** on one SQL warehouse | migrations, dashboard queries, Genie space |
| Allowed to **create Databricks Apps** (and its service principal, created automatically with the app) | demo app |
| Allowed to **create a Lakebase (database) instance/project**, or **CAN_MANAGE** on one the admin creates | sessions + cache |
| Allowed to **create a Vector Search endpoint**, or **CAN_USE/CAN_MANAGE** on an existing one (set its name with `LIGHTHOUSE_VS_ENDPOINT`) | knowledge index |
| Allowed to create **Genie spaces** | portfolio questions |
| **CAN_QUERY** on the model serving endpoints / `system.ai` models above | chat, judges, embeddings |
| Allowed to **create jobs** and MLflow **experiments** in the user's home folder | evaluation job |
| Personal access tokens **or** OAuth (U2M) allowed for the CLI | route A only |

**Unity Catalog**

| Securable | Privileges |
|---|---|
| Catalog (default `workspace`; any catalog works, set with `catalog`) | `USE CATALOG`, `CREATE SCHEMA` |
| Schemas the setup creates | owner (automatic, the developer creates them) |
| `system.ai` (catalog of foundation models) | `USE CATALOG`, `USE SCHEMA`, `EXECUTE` on the models used |
| `system.ai_gateway.usage` (optional, for the usage dashboard) | `SELECT`; without it the dashboard shows only application events |
| Granting on own schemas to the app service principal | automatic as owner |

The developer does **not** need workspace admin or account admin. If the admin prefers to keep
creation rights, they can create the catalog schemas, the Lakebase project and the Vector Search
endpoint upfront and give the developer `ALL PRIVILEGES` on the schemas and `CAN_MANAGE` on the rest.

**Viewers of the demo** need workspace access and **CAN_USE** on the app
(app page → **Permissions**). People outside the workspace cannot open the app URL.

## 3. Connectivity from the Windows virtual desktop (route A)

| From the desktop to | Port | Why |
|---|---|---|
| `https://<workspace-host>` (Azure: `adb-<id>.<n>.azuredatabricks.net`) | 443 | CLI, REST APIs, bundle upload |
| `https://*.databricksapps.com` (Azure: `*.azure.databricksapps.com`) | 443 | opening the app |
| `https://login.microsoftonline.com` (Azure workspaces) | 443 | OAuth sign-in |
| `https://pypi.org`, `https://files.pythonhosted.org` (or the internal PyPI mirror) | 443 | `pip install` |
| `https://github.com`, `https://objects.githubusercontent.com` (or the software portal) | 443 | Databricks CLI download, if not installed |
| `http://localhost:8020` on the desktop itself | local | OAuth browser callback of `databricks auth login` |

Software on the desktop: **Python 3.12** (3.10+ works), **Databricks CLI 1.24.0 or newer**, a browser,
PowerShell. Node.js is **not** needed: the zip contains the built UI (`apps/lighthouse_demo/web/dist`).

If a corporate proxy is used, set it for the session before step A3:

```powershell
$env:HTTPS_PROXY = "http://<proxy-host>:<port>"
$env:HTTP_PROXY  = $env:HTTPS_PROXY
```

---

## Route A: Databricks CLI from the virtual desktop (PowerShell)

### A1. Install the tools (skip what is installed)

```powershell
winget install --id Python.Python.3.12 -e
winget install --id Databricks.DatabricksCLI -e
# without winget: download databricks_cli_<version>_windows_amd64.zip from
# https://github.com/databricks/cli/releases, unzip, add the folder to PATH
python --version            # 3.12.x
databricks --version        # 1.24.0 or newer
```

### A2. Unzip the code

```powershell
New-Item -ItemType Directory -Force C:\work | Out-Null
Expand-Archive "$HOME\Downloads\lighthouse-claim-settlement-poc.zip" -DestinationPath C:\work -Force
Set-Location C:\work\lighthouse-claim-settlement-poc
```

### A3. Python environment

```powershell
python -m venv .venv
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass     # only if activation is blocked
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -e ".[platform,app]"
lighthouse --version
```

### A4. Sign in to the workspace

```powershell
databricks auth login --host https://<workspace-host> --profile lighthouse   # opens the browser
$env:DATABRICKS_CONFIG_PROFILE = "lighthouse"
databricks current-user me            # shows the developer account
```

If OAuth is blocked, use a personal access token (User Settings → Developer → Access tokens):
`databricks configure --host https://<workspace-host> --profile lighthouse` and paste the token.
Never put the token in a file inside the project.

### A5. Choose catalog, prefix and SQL warehouse

```powershell
databricks warehouses list                          # note an ID
$CATALOG   = "workspace"                            # or the catalog the admin assigned
$WAREHOUSE = "<warehouse-id>"
$ME        = (databricks current-user me -o json | ConvertFrom-Json).userName
$PREFIX    = "dev_" + (($ME.Split("@")[0].ToLower()) -replace "[^a-z0-9]+", "_").Trim("_") + "_"
$PREFIX                                             # e.g. dev_jane_doe_
```

### A6. Doctor, access check, platform setup and Genie space (steps 0-2)

**Doctor (step 0a), run on any workspace, including the client's.** Fill `config/workspace.yaml`
first (placeholders are reported as differences), sign in with a profile you choose, then:

```powershell
databricks auth login --host <client-workspace-url> --profile <name>
lighthouse --profile databricks platform doctor --catalog $CATALOG --prefix $PREFIX --warehouse $WAREHOUSE --databricks-profile <name>
```

**In the workspace, without a terminal:** run `notebooks/07_workspace_doctor` (same checks, one cell per access area and per
configuration value, each cell explaining what it checks, where its setting is read from and where to change it; its final
report is the one the app's Doctor page shows; the page is not in the left panel, open `<app URL>/#doctor`). It is read-only and runs every check even when some fail: the access you have and lack (the access
check below), each value of `config/workspace.yaml` against the workspace (host, app, Lakebase, experiment,
secret scope and key names, gateway and model routes), and a scan of the code for workspace-specific
literals. It prints a table and writes, under `doctor-out/` (gitignored, never shipped):
`doctor-report.md` (the table plus an *Ask your administrator* section you can forward) and
`workspace.suggested.yaml` (values found in the workspace). The doctor never edits tracked files: copy the
suggested values you accept into `config/workspace.yaml` and run it again until nothing is MISSING. The
catalog is always an existing one: a missing right is reported as a `GRANT`, never "create a catalog".

```powershell
lighthouse --profile databricks platform access-check --catalog $CATALOG --prefix $PREFIX --warehouse $WAREHOUSE
```

Read-only. Every `MISSING` line ends up in a list headed *Ask the workspace administrator* with the
exact request (for example `GRANT CREATE SCHEMA, USE CATALOG ON CATALOG ...`); send that list to the
client's admin and re-run until nothing is missing. `UNKNOWN` lines are verified when their step
runs (creating the app, the Lakebase project, the Vector Search endpoint).

```powershell
lighthouse --profile databricks platform verify --catalog $CATALOG --prefix $PREFIX --warehouse $WAREHOUSE
lighthouse --profile databricks platform models sync --catalog $CATALOG --prefix $PREFIX --warehouse $WAREHOUSE
lighthouse --profile databricks platform genie ensure --catalog $CATALOG --prefix $PREFIX --warehouse $WAREHOUSE
```

`verify` applies the migrations and runs the end-to-end check; the first run creates the Vector
Search endpoint and index (10-20 minutes). Every check must be `PASSED` or `SKIPPED` (with a reason).
Note the Genie space ID printed by `genie ensure`.

**Upgrading an existing deployment.** When a release adds migrations (for example
`0027_model_alias`, a table that 0029 removes again;
`0028_default_org_name`, the default organization shown as *Platform Team*;
`0029_model_catalog_edit`, models and prices edited in the app;
`0030_gateway_connection`, a new table for the Kong connection entered in the app (empty: the deployment's settings count);
`0032_prompt_scorer_studio`, the agent *Scorer Studio* shown as *Prompt Scorer Studio*;
`0033_resource_share`, a new empty table for shared prompts. With access control enforced, developers and viewers now see only their own and shared prompts: after the upgrade run `lighthouse platform prompts assign-owner --email <a developer or org admin who has signed in>` once, so that no prompt is without an owner;
`0034_org_name_key`, a new column that makes organization names unique across the platform; two organizations whose names are the same in any case or spacing are reported in the log and by `lighthouse platform doctor` and are not renamed: rename one in the app (or ask the administrator), then run the upgrade again;
`0035_people`, a new column that makes e-mail addresses unique across the platform, statuses `invited` and `suspended` (`disabled` becomes `suspended`) and a home organization for every person (Platform Team when they have a role there, otherwise the organization of their oldest role). Addresses shared by several people are reported in the log by principal ID and are not merged; people who hold roles in two organizations keep them. Then run `lighthouse access bootstrap` (notebook 00 step 1 does it) to install the default superadmin;
`0037_job_limit`, a new empty table for background-job limits set by superadmins on the *Job limits* page (empty: the deployment's `jobs` and `worker.max_concurrent` count; ADR-051). A saved `max_concurrent` applies when a worker next starts.
`0038_model_notice`, a new empty table for lifecycle notices of models (a provider's announcement that a model is deprecated or ends), recorded by platform administrators on the Catalog tab; nothing is retired by a notice (MM1);
`0041_model_upgrade`, two new empty tables for replacing a model (an organization's upgrade and its prompts with the two evaluation runs); nothing reads them until a developer starts an upgrade (MM3, ADR-055);
`0040_model_assessment`, three new tables for assessing a model (the parameters it is measured against, with the starter set inserted; the assessments; their results); nothing reads them until a person starts an assessment (MM10, ADR-061);
`0039_model_register`, two new empty tables for the model register (which models may be used: entries with history, and the council's decisions) and three columns on `model_catalog` (register entry, version, platform); nothing reads them while the profile's `model_register.mode` is `off`, the default (MM8, ADR-054);
`0022_gateway_agent`, a new table for agents in the AI gateway (empty where the gateway is managed elsewhere);
`0023_gateway_usage_agent`, two columns on `gateway_usage` (agent and prompt name) and the views that show them;
`0024_gateway_model`, a new table for the model behind each gateway alias and a column for the aliases an agent may call;
`0025_gateway_agent_stop`, columns for an administrator's stop of an agent;
`0021_use_case_scd2`, use cases are retired instead of deleted: `use_case` keeps SCD2 history (new columns only);
`0020_prompt_release`, the table of prompts released to agents (notebook 02 fills it right after the migrations; CLI: `lighthouse platform releases sync`);
`0019_retire_scd2`, agents and prompts are retired instead of deleted: `agent` and `org_resource` keep SCD2 history (new columns, keys add `valid_from`);
`0018_studio_use_case`, the studio's two agents in one use case (two rows, no table changed);
`0017_model_names`, model names without the `claims-` prefix in existing rows (no price or score changed);
`0016_agent_marketplace`, the Agent Registry Marketplace agents configured in `config/evals` (rows only, no table changed);
`0015_eval_config`, the table of saved evaluation configurations and two columns on `eval_run`;
`0014_scorer_review`, columns for a scorer version's check result and the reviewer's note;
`0013_scorer_versions`, two new empty tables for scorer files;
`0012_use_case_experiment`, the experiment, label and settings of a use case, no existing row changed;
`0011_org_self_approval`, the organization setting that allows or blocks self-approval, every
existing organization `allowed`; `0010_access_control`, organizations, roles and the access audit, with every existing row in the org
Platform Team; or `0009_agent_registry`, the Agent Registry with the Claims Copilot as its default entry), apply them with or before the bundle deploy; while the schema is
behind the code the app records no usage or platform rows:

```powershell
lighthouse --profile databricks platform db current --catalog $CATALOG --prefix $PREFIX --warehouse $WAREHOUSE
lighthouse --profile databricks platform db sql --from <current revision> --catalog $CATALOG --prefix $PREFIX
lighthouse --profile databricks platform db upgrade --catalog $CATALOG --prefix $PREFIX --warehouse $WAREHOUSE
```

**Bringing the model register into an environment (MM8, ADR-054).** Deploy with the register `off` (the default), applying
revision 0039 with or before the code. Then, in Model Management: (1) the model council gets its role in Platform Team (a
superadmin grants `model_council`); (2) propose the environment's allowed models in the *Register* tab; (3) give each catalog
model its register entry, version and platform in the Catalog form, and choose the default, judge (another family than the
default) and embeddings model from the allowed ones; (4) set `model_register.mode` to `warn` in the profile, look at the *Not allowed here* badges and the `model_call_not_allowed` log lines, and
correct them; the Doctor must show no missing default model; (5) switch to `enforce`. Way back: set `warn` or `off`; no data
changes. The environment's real list of allowed models is entered in the app and never goes into the repository.

**Replacing a model (MM3, ADR-055).** Needs revision 0041 and a running worker. A developer starts an upgrade with
`POST /api/platform/model-upgrades {model_key, replacement_key, prompts}` (the page comes with MM4): the replacement is a chat
model that is approved or a candidate, has no notice of its own, is offered by the register's mode and is of another family
than the judge; every prompt is one the person works on, published, with a golden set. Two evaluations per prompt are queued
(all or none), so the person's evaluations waiting must leave room for two for each prompt. Evaluating a prompt again after a
failure, a new published version or a changed golden set replaces both runs. Cancelling stops what is still running and keeps
the runs. An upgrade costs model calls for both models on every golden set; on a workspace, start one only with the Lead's OK.

**Deciding, switching and rolling back (MM5, ADR-055).** No new revision. After the evaluations finish, a reviewer (or anyone with
`prompt.version.approve` or `.reject`) decides per prompt with `POST /api/platform/model-upgrades/{id}/items/{prompt}/decision
{decision, rationale}`; the evidence checks of a release run on the candidate evaluation, and an organization that blocks
self-approval does not let the person who started the upgrade approve it. `POST …/switch` (needs `agent.edit` on each agent)
gives the prompt's agents of the organization that run on the old model one new version with the replacement, and
`POST …/rollback` gives them the old one again; `GET …/switch/impact` and `GET …/rollback/impact` run the same checks and name the agents first. A switch (and an approval) is
refused when the replacement was retired, given a notice or taken out of the register since the upgrade started, or while the
published version or golden set cannot be read. Nothing
is switched by approving. The published version is read afresh for a decision and a switch, so a version published a moment ago makes them refuse until the prompt is evaluated again. A rollback is refused once the old model is retired or an agent was changed by hand after the switch; an agent that followed the app's default gets the old model as its own when the default has been moved to the replacement since. **On a SQL warehouse** (no transactions) the agents' statements run one after the other, the item's record last: if a switch stops halfway the first agents may already run on the replacement while the item is still approved. Then look at the agents of that prompt on the Agents page and set the ones on the replacement back by hand before switching again; a second switch only records the agents still on the old model. On Postgres the whole switch is one transaction.
Each step is in the organization's audit. The page for all this comes with MM4 and MM6.

**Assessing a model (MM10, ADR-061).** Needs revision 0040 and a running worker (or the embedded one). In *Register* choose
*Assess* on an entry, pick the model, an allowed model to compare with, a judge of another family and the golden sets, read the
number of calls and the estimated cost, and start. The model may be only *proposed* in the register: the assessment's job is the
one place that may call it, and only while it runs. A model that cannot be reached (route missing, gateway down) gives *missing*
and *not met*, never *met*. Limits are edited on the *Parameters* tab; an earlier assessment keeps the limits it used. The
assessment holds one worker slot while it waits for the evaluations it starts, so the worker must run at least two jobs
at once (`worker.max_concurrent`, or *jobs at once* on the Job limits page): with one, the app refuses to start it. The
dialog's estimate counts the screening calls and one call per case of each golden set and model (the judge's calls on the
golden sets are not counted). The assessment calls real models and costs money; on a workspace, start one only with the Lead's OK.

**Where the mode is set.** In the profile file the code ships with (`config/profiles/databricks.yaml`, key
`model_register.mode`): the app and every job read the same file. `LIGHTHOUSE_MODEL_REGISTER_MODE` overrides it only in the
process it is set in, and neither `app.yaml` nor the bundle's job definitions pass it, so setting it on the app alone would
leave the jobs (evaluations, the worker) with the register `off`, past it. On a laptop the variable is fine; for a deployment
change the profile's default.

The operational store for background jobs (Postgres: Lakebase now, Amazon RDS for PostgreSQL later) has its own
revisions (`ops_0001` job tables, `ops_0002` `schedule_run` for the worker schedules, `ops_0003` the index that finds a
prompt version's evaluations and a run's traces, `ops_0004` the access tables, `ops_0005` the prompt index, ...) and PgQueuer's tables;
one command applies both, with or before the deploy (without `schedule_run` every schedule round fails its claim, so
the gateway check and the usage collection never run), and is
idempotent. Without a store (`ops_store.kind: none`) it reports SKIPPED. A Databricks deploy uses Lakebase for background jobs when the environment says `lakebase.ops_store: lakebase` (the app finds the endpoint's direct host from the project); the default is `none` (jobs in the app's memory).
With `LIGHTHOUSE_OPS_STORE=lakebase`, a run outside the app (this laptop, a notebook, a job) also needs the database:
`LIGHTHOUSE_OPS_PGHOST` (the Lakebase endpoint's **direct** host; the `-pooler` host is refused), `LIGHTHOUSE_OPS_PGUSER` (your identity) and, if not
`databricks_postgres`, `LIGHTHOUSE_OPS_PGDATABASE`; the app itself uses its bound database resource. A store that is
configured but cannot connect reports `NOT_BOUND` and the command exits 1:

```powershell
lighthouse --profile databricks platform ops status
lighthouse --profile databricks platform ops sql
lighthouse --profile databricks platform ops upgrade
lighthouse --profile databricks platform ops grant --principal <app service principal's application ID>
```

`ops grant` (run by the identity that ran `ops upgrade`) lets the app use the store's tables, also those a later
upgrade adds; run it again for any other identity that runs the worker, such as the one running the hosting test below.

**Index of prompts and experiments (PF12, ADR-063).** With an operational store the app keeps, in the same schema, an index of prompts, their versions and experiments (`prompt_index`, `prompt_version_index`, `experiment_index`, `index_state`; `ops_0005`, applied with `platform ops upgrade` before or with the deploy). MLflow stays the source; the index holds no prompt text. A prompt changed in Nebula is in the index at once; one changed directly in MLflow after the worker's next check (`prompts.index_check`, every `prompt_index.check_seconds`, 300, and when a prompt list is opened while the last complete check is older). Nothing needs switching: pages read MLflow as before until PF13 makes them read the index, so a workspace that never upgrades the store, or that sets `prompt_index.enabled: false`, loses nothing but the index. What to look at: the job *Prompt index check* in Activity (counts only: `prompts_read`, `prompts_removed`, `prompts_due`, `prompts_corrected`, `experiments_read`) and, in the log, `prompt_index_checked` (differences found) and `prompt_index_check_failed` (the error's type only). A check that fails removes nothing; the index is rebuilt by the next complete one. Empty the index by `platform ops downgrade --to ops_0004` and `platform ops upgrade`: the next check fills it again.

**Access tables on the operational store (PF8, ADR-047).** By default people, bindings, group mappings, sessions and the audit stay in the platform store (`access.store: platform`). They can move to the operational Postgres (Lakebase), which makes the access part of a request one round trip to Postgres and not to the SQL warehouse. Do it with the Lead's OK, one workspace at a time, in this order:

1. `lighthouse --profile <profile> platform ops upgrade`: revision `ops_0004` makes the seven tables, empty (the app's role needs the grants of `platform ops grant`, which cover them).
2. **Stop the app, the worker and the jobs.**
3. `lighthouse --profile <profile> access store move --dry-run`, then without `--dry-run`. It compares every row by key and exits 1 unless the operational store equals the platform store afterwards: a row that is **missing**, **differing** (a person suspended or a role revoked since an earlier copy) or **extra** (a mapping removed since) fails it. Run it with `--refresh` to bring the operational store up to date (writes the missing rows, overwrites the differing ones, removes the extra ones). A **new workspace needs the copy too**: it brings the default organization, which the revision does not write. The copy deletes nothing from the platform store.
4. **Switch by changing the profile's default**, `access.store: ops` in `config/profiles/databricks.yaml`, and deploy: the app, the worker and every job read the same file, so all of them check people against the same tables. `LIGHTHOUSE_ACCESS_STORE` overrides it only in the process it is set in, and neither `app.yaml` nor the bundle's job definitions pass it: use it on a laptop, never on the app alone.

`org_resource` and the shares stay in the platform store. **Copy only before the switch:** once people sign in against the operational store it is the newer truth, so the command refuses (it finds sessions or audit lines the platform store does not have, and it refuses when `access.store` is `ops`); copying again would bring back a suspension, a revoked role, a removed mapping or a deleted invitation. **Going back** (`access.store: platform`) is a switch like the first one, and it also **undoes every suspension, revocation and removed mapping made since the copy**, and sessions that had ended there but not expired in the platform store work again: rows are never copied back. Before going back, redo them in the app (or accept that they are gone), and have everyone sign in again. `lighthouse --profile <profile> access store status` shows the rows per table in each store. **If a rehearsal ran the app on the operational store** before the switch, the copy refuses (it sees the rehearsal's sessions); empty the seven tables with `lighthouse --profile <profile> platform ops downgrade --to ops_0003` and then `platform ops upgrade` (this also drops and makes again the prompt index tables of PF12, which the next check fills; jobs and their queue are not touched), and copy again. **If the copy stops half way** (a refused write, a lost connection), the message names the table; run it again, it continues where it stopped. **Failures while the app runs on the operational store:** a connection that is gone (Lakebase restarted or scaled to zero) is replaced and the read repeated, the person sees nothing; a database that cannot be reached answers the notice *Sign-in and access checks are not available* (503, nobody is signed out); tables that were never made answer *Part of the platform is not set up yet*; an app identity that was never granted (or not since it changed) answers *Sign-in and access checks are not set up yet*: run `lighthouse platform ops grant --principal <the app's identity>` (it covers the seven access tables and tables made later); `access.store: ops` without an operational store stops the app at start with a message naming the setting. Locally `python3 scripts/setup_local.py --check` with `LIGHTHOUSE_ACCESS_STORE=ops` says whether the operational store holds the people.


**Worker hosting test** (once per workspace, from this laptop, with Lakebase running; it starts and stops nothing). It runs the
worker's self-test as a one-time job beside Lakebase (serverless; `--cluster-id <id>` for a cluster) and writes
`worker-hosting-report.txt`, with hosts, names and IDs masked, to send back to the platform team:

```powershell
python scripts/worker_hosting_test.py --host <Lakebase direct host> --lakebase-instance <instance or project> --compare-local
```

Route B: re-run notebook 00 step 1 or notebook 02 (cells *Apply pending migrations* and *Operational store*).

### A7. Lakebase (step 3)

1. **Compute → Lakebase Postgres → Create**: name `lighthouse-demo`, smallest size (1 CU).
2. Open its **SQL editor** (as the owner) and run once:
   ```sql
   CREATE EXTENSION IF NOT EXISTS vector;
   ```

No Lakebase in the workspace: see Troubleshooting ("Lakebase not available").

**Where the app keeps conversations.** The app reads the project from its settings: `lakebase.project`,
`lakebase.branch` (default `production`), `lakebase.database` and `lakebase.session_store: lakebase` in
`config/environments/<env>.local.yaml` (git-ignored; `python scripts/lh_env.py render` writes them into the bundle
variables). Without a bound database the app gets no `PGHOST`: it finds the host from the project and branch through
the workspace API (`lakebase.host` is only needed where that API is not allowed). The database named in `lakebase.database` must exist in the project (`databricks_postgres`
always does). The app's own identity needs a Postgres role in the project that owns its schema `lighthouse_app`
and may run jobs in `lighthouse_ops`. After the first deploy, as a person who may manage the project (notebook 00
step 3b does the same):

```powershell
lighthouse platform lakebase grant-app --app <app-name>            # read-only: what is missing
lighthouse platform lakebase grant-app --app <app-name> --apply    # creates the role, hands over lighthouse_app, job grants
```

It reads the project, branch and database from `config/workspace.yaml` (or `--project`, `--branch`, `--database`) and
is re-runnable. A `lighthouse_app` schema made earlier by someone else (a test from a laptop, notebook 08) is handed
to the app with its tables; objects of a third person are counted and must be handed over by that person. Without the
role the app falls back to SQLite with `reason` "password authentication failed"; with someone else's schema,
`InsufficientPrivilege`.

**Check the project at any time** (read-only; the output holds no host, token or person, so it can go into a ticket):

```powershell
lighthouse platform lakebase check --app <app-name>
```

It says whether the project, its read-write endpoint, the database, the app's role, the schema's owner and the
`vector` extension are there (exit code 1 unless every line is OK), prints the database's resource ID and lists the settings any deployment tool must pass.

**Binding the project to the app (optional).** Set `lakebase.bind_as_app_resource: postgres` and `lakebase.database_id`
(the last part of the database resource the check prints) in `config/environments/<env>.local.yaml`, then
`python scripts/lh_env.py render`. Databricks then makes, or reuses, the app's Postgres role, grants `CONNECT` and
`CREATE` on the database and sets `PGHOST`. The person who deploys needs **Can Manage** on the project. `grant-app`
is still needed where `lighthouse_app` or `lighthouse_ops` already belongs to someone else. An app already bound with
the `database` resource type (a provisioned instance, `true`) is not switched to `postgres`: the two make separate
roles. Where another tool deploys the app, add the same resource there, or leave it unbound.

**Check it after the deploy:** `GET /api/health/deep` → `conversation_store` says `in_use: lakebase`,
`fallback: false`; with a fallback, `reason` says why (for example a missing project name or `InsufficientPrivilege`).
The Doctor page's **conversation store** line says whether the app finds the Lakebase host; only health says
whether it connected. Then send one chat message, restart the app
(**Apps → the app → Stop**, **Start**) and open the conversation again: it must still be there. SQLite means
conversations are lost at every restart.

### A7b. Background jobs that survive a restart (optional)

Without this, background jobs are kept in the app's memory and are lost when the app restarts. To keep them in
Lakebase with PgQueuer:

1. In the environment's settings set `lakebase.ops_store: lakebase` (`config/environments/<env>.local.yaml`), then
   render and deploy. The app's `requirements.txt` already has `pgqueuer`.
2. Create the tables, once per release that adds a revision, as the identity that will own them (not the app):
   set `LIGHTHOUSE_OPS_STORE=lakebase`, `LIGHTHOUSE_OPS_PGHOST` (the endpoint's **direct** host, never `-pooler`),
   `LIGHTHOUSE_OPS_PGUSER` and `LIGHTHOUSE_OPS_PGDATABASE`, then `lighthouse platform ops upgrade`.
3. Let the app's service principal use them: `lighthouse platform ops grant --principal <client ID>` (or
   `lighthouse platform lakebase grant-app --app <app> --apply`, which includes these grants).
4. Restart the app. Signed in, `/api/health/deep` shows `job_queue` with `in_use: pgqueuer` and
   `survives_restart: true`. `in_use: memory` means the setting did not reach the app.

The embedded worker stops reading the queue after a few quiet minutes so that Lakebase can scale to zero, and starts
again with the next request or job.

### A8. Bundle variables and deploy (step 4)

Fill `config/workspace.yaml` first (host, app, Lakebase, experiment, secret scope and key, model
routes: the only file with per-workspace values, ADR-025), then generate the bundle variables from it:

```powershell
lighthouse platform workspace bundle-vars --catalog $CATALOG --warehouse $WAREHOUSE
# writes .databricks\bundle\dev\variable-overrides.json (catalog, warehouse_id, lakebase_instance, model services)
# add the Genie space once it exists:
#   edit the JSON and add  "genie_space_id": "<genie-space-id>"

databricks bundle validate -t dev
databricks bundle deploy   -t dev
```

Different models (section 1): add for example
`--var small_model_service=system.ai.<model>` to `validate` and `deploy`, or add the keys to the
JSON file.

### A9. App grants (step 5)

```powershell
$SP = (databricks apps get lighthouse-demo-dev -o json | ConvertFrom-Json).service_principal_client_id
lighthouse --profile databricks platform app grants --catalog $CATALOG --prefix $PREFIX --warehouse $WAREHOUSE `
  --principal $SP --prompt-schema "${PREFIX}lighthouse" --authoring
```

`--authoring` lets the app register prompt versions, record reviews, publish and edit datasets, and
creates the app's MLflow experiment if it does not exist yet.

Then load the demo data from the zip (idempotent; re-running adds only what is missing):

```powershell
lighthouse --profile databricks platform seed import --catalog $CATALOG --prefix $PREFIX --warehouse $WAREHOUSE `
  --dir seed\demo --app-name lighthouse-demo-dev --prompt-schema "${PREFIX}lighthouse"
```

Add `--include-usage` to also show our workspace's usage history on the Dashboard (it is history
from another environment; by default the Dashboard starts empty and fills with this workspace's calls).

If the models need explicit access: give the app's service principal **CAN_QUERY** on them
(Serving → model → Permissions).

### A10. Optional: a fresh evaluation run

The seed pack already brings evaluation runs and the published (`@champion`) prompt versions. Run
the job only to show a new run from this workspace:

```powershell
databricks bundle run lighthouse_prompt_eval -t dev
# real models instead of the mock:
databricks bundle run lighthouse_prompt_eval -t dev --params app_model=medium,scorer_mode=llm-judges,judge_model=judge
```

Optional, human decision: approve a prompt version (notebook `05_prompt_experiments_guide`, step 9)
so the handoff uses the governed `@champion` template. Without approval the copilot says it wrote the
handoff without the approved template. That is expected behaviour, not an error.

**Show each use case in MLflow.** Adds the prompt, golden set and list of checks to the experiment where they are missing.
It changes no prompt, approval or score and can be repeated. Needs *Can edit* on the experiment; a step the workspace
does not offer says `skipped` and why:

```powershell
lighthouse --profile databricks-serving platform experiments sync
```

### A11. Start, warm up, share (step 7)

```powershell
databricks bundle run lighthouse_demo -t dev        # deploys the app code and starts the app
python scripts\demo_env.py status                   # app state and URL
```

Warm up once before showing it (cold calls take up to ~8 s, Genie 10-20 s):
`python scripts\demo_env.py up` (starts Lakebase and the app, calls `POST /api/warmup` and prints
the URL). Give viewers
**CAN_USE** on the app (app page → Permissions).

After the demo:

```powershell
python scripts\demo_env.py down       # stops the app and the Lakebase compute
```

`demo_env.py` controls Lakebase **projects** (autoscaling). If the workspace created a provisioned
Lakebase **instance** instead, start and stop it on its page in the UI; the app commands still work.

---

## Route B: workspace UI only

### B1. Upload the code

1. **Catalog Explorer →** your catalog → a schema you own (for example `default`) → **Create →
   Volume** `uploads`. Upload `lighthouse-claim-settlement-poc.zip` into it.
2. Create a notebook anywhere, attach **Serverless**, run (adjust the paths):

   ```python
   import zipfile, os

   me = spark.sql("select current_user()").first()[0]
   src = "/Volumes/<catalog>/<schema>/uploads/lighthouse-claim-settlement-poc.zip"
   dst = f"/Workspace/Users/{me}/"
   zipfile.ZipFile(src).extractall(dst)
   print(os.listdir(dst + "lighthouse-claim-settlement-poc"))
   ```

   The project is now at `/Workspace/Users/<you>/lighthouse-claim-settlement-poc`.

### B2. Platform, Genie, bundle variables (steps 1-2)

Open `notebooks/00_workspace_setup` in that folder, attach **Serverless**, set the widgets
(`catalog`, `warehouse_id`; `schema_prefix` is filled in) and run **steps 0-2**. Step 0b (access check)
stops the notebook while something is **MISSING** and prints *Ask the workspace administrator* with
the exact requests: send that list to the client's admin, then re-run the cell. Step 2 writes
`.databricks/bundle/dev/variable-overrides.json` in the project folder.

### B3. Lakebase (step 3)

As in A7.

### B4. Deploy the bundle (step 4)

Open `databricks.yml` in the project folder: the workspace shows the **Deployments** panel
(Asset Bundles in the workspace). Choose target **dev → Deploy**.

If the panel is not available: open a **web terminal** (notebook → attach → terminal icon) and run

```bash
cd /Workspace/Users/<you>/lighthouse-claim-settlement-poc
databricks bundle deploy -t dev
```

### B5. App grants and demo data (steps 5-6)

Notebook `00_workspace_setup`, **step 3** (grants, authoring) and **step 4** (demo data from
`seed/demo`; widget `seed_demo_data` = `false` skips it).

### B6. Optional: a fresh evaluation run

**Jobs & Pipelines →** `[dev <you>] lighthouse-prompt-eval-dev` **→ Run now** (defaults: mock model).
**Run now with different parameters**: `app_model=medium`, `scorer_mode=llm-judges`,
`judge_model=judge` for a real-model run.

### B7. Start and share (step 7)

Notebook `06_demo_app_controls`: step 1 (status and URL), step 2 (start, Lakebase on), step 3
(live settings: model, cache, grounding, Genie), step 4 (stop after the demo). Or **Compute → Apps
→ lighthouse-demo-dev → Start**. Give viewers **CAN_USE** on the app.

---

## Build the hand-over zip (our team)

```bash
lighthouse --profile databricks platform seed export --prefix dev_<you>_ --include-usage   # refresh seed/demo
git add seed/demo && git commit -m "Refresh the demo seed pack"                             # reviewed like code
python scripts/build_handover.py              # -> ~/Downloads/lighthouse-claim-settlement-poc.zip (from HEAD)
```

The export fails if a person's e-mail or a workspace host/ID would end up in the pack; the zip is
built from the commit (no local `.env`, `.venv` or state) and leaves out LICENSE, the internal
ledger, CI workflows and local-only experiments.

## Sign-in and access control

Access control is **off** in the shipped Databricks profiles. Turn it on in two steps, first
`audit` (every check is recorded in `access_audit`, nothing is blocked), then `enforce` once the
audit shows no unexpected refusals. Migrations must be at head (revision 0027 or later) first.

**1. Choose how people sign in** (`platform.identity` in the profile):

| Where the app runs | `identity` | What the app trusts |
|---|---|---|
| Databricks App | `databricks_apps` | the user headers the Apps proxy adds after the workspace sign-in |
| AWS ECS / EKS behind an Application Load Balancer with OpenID Connect | `oidc_header` | the load balancer's signed `x-amzn-oidc-data` token (ES256, checked against the region's public keys; set `access.alb_region`, and `access.alb_arn` to your load balancer's ARN: only its tokens are accepted, and the app does not start without it) |
| Anywhere, the app runs the sign-in itself | `oidc` | an ID token from the identity provider (Authorization Code + PKCE; `access.oidc_issuer`, `oidc_client_id`, `oidc_client_secret_env`, `oidc_redirect_uri`) |

With `oidc_header` or `databricks_apps`, a script that changes something through the API reads first (for example
`GET /api/me`), keeps the cookies and sends the `lh_csrf` value as `X-Lighthouse-CSRF`: a change on the call that
starts a session is refused (403, nothing done).

**2. Register the app in Entra ID** (for `oidc_header` or `oidc`; the client's identity admin does this):
- App registration, platform *Web*, redirect URI `https://<app host>/auth/callback` (`oidc`) or the load
  balancer's `https://<app host>/oauth2/idpresponse` (`oidc_header`); a client secret kept in the secret
  store, never in the profile (the profile names the environment variable that holds it).
- *Token configuration* → add the **groups** claim (security groups, emitted as group object IDs or,
  with on-premises sync, as names). Keep `access.groups_claim: groups`.
- **Group overage:** a person in more than 200 groups gets no `groups` claim. Assign the app to the
  platform groups only (*Enterprise application* → *Properties* → assignment required, and *Groups
  assigned to the application* in the groups claim), so the claim stays small. A person whose token has
  no groups and no manual role signs in to nothing and is refused politely.
- Okta and other providers work the same way: issuer URL, client, a `groups` claim.

**3. Map groups to roles.** The default superadmin comes from `access.bootstrap_superadmins`
(`LIGHTHOUSE_BOOTSTRAP_SUPERADMINS=email:<address>` in the environment's secret configuration, never in git).
`lighthouse access bootstrap` (notebook 00 step 1) installs that person at once: invited, in Platform Team, with the
platform role superadmin; their account links at their first sign-in, and only when the identity provider has verified
the address (`email_verified`; the Databricks Apps headers and a signed ALB token count as verified). An
`<issuer>|<subject>` entry still applies at that person's first sign-in. Superadmins add further superadmins and
auditors on *Access & roles → Platform roles*; org admins add the people of their organization on *People* before their
first sign-in. The superadmin creates organizations (*Admin → Organizations*) and maps identity-provider
groups to roles per organization (*Admin → Access & roles → Identity-provider groups*); org admins
manage their own organization from then on. Roles: `superadmin`, `auditor` (platform);
`org_admin`, `developer`, `reviewer`, `viewer` (organization). Developers, reviewers and org admins
approve and publish prompt versions. Whether authors may approve their own versions is an organization
setting (*Access & roles → Settings → Self-approval*): `allowed` (the default; such decisions are
recorded as self-approved) or `blocked` (another person must approve; use it for production work). Group roles follow the groups at every
sign-in; roles granted by hand stay until revoked.

**4. Turn it on.** In the profile:

```yaml
access:
  mode: audit                 # then enforce
  bootstrap_superadmins: email:<first admin's address>
  session_hours: 8
  idle_minutes: 60
```
Set `LIGHTHOUSE_SESSION_SECRET` (a long random value from the secret store) for `oidc`. Jobs and CI
use a service principal created by an org admin and set `LIGHTHOUSE_PRINCIPAL_ID`; people using the
CLI set `LIGHTHOUSE_USER` to their sign-in address so approvals keep separation of duties.

**Kong connection (profiles with `gateway.kind: kong`).** Set `LIGHTHOUSE_SECRETS_KEY` (at least 32 random characters from the
secret store, the same for every replica and job). For a private certificate authority set `SSL_CERT_FILE`. Then a superadmin or a
Platform Team admin opens *AI Gateway → Configure connection*, sends the list shown there to the Kong team, enters the answers,
presses *Test connection* and *Save connection*. No restart is needed. If the secrets key changes, enter key and token again.

**Checks:** sign in, open the account menu at the top right (person, roles, organization); as a developer with
self-approval `blocked`, *Approve* is not offered on your own version; as an org admin, *Access & roles* lists members and the audit;
a failure notice shows **View details** to admins only.

## Check the deployment

| Check | Where | Expected |
|---|---|---|
| Access | notebook 00 step 0b / `lighthouse platform access-check` | nothing `MISSING` |
| Demo data | notebook 00 step 4 / `platform seed import` | every line `OK`; app → Prompt Registry shows `claim_settlement_review` v3-v4 (v4 published) and `claim_evidence_request` v1-v2; Evaluations lists the imported runs |
| Platform | `lighthouse platform verify` / notebook 00 step 1 | all `PASSED` or `SKIPPED` with a reason |
| Operational store | `lighthouse platform ops status` / notebook 02 *Operational store* | `OK`, or `SKIPPED` while no store is configured; `NOT_BOUND` means the database is not set (see above) |
| Data | Catalog Explorer → `<prefix>ai_claims.claim_case` | 40 rows |
| App | `/api/health/deep` on the app URL (signed in; `/api/health` is liveness only) | `workspace_auth` `ok`; `live_settings` listed |
| Warm-up | `demo_env.py up` (route B: notebook 06 step 2, then one copilot question) | copilot, claim_case, guidance, genie, warehouse: `ok` |
| Copilot | ask "Prepare the handoff for claim CSET-LTD-002." | handoff with case facts and citations, `Not determined` benefit |
| Boundary | ask "Is claim CSET-LIFE-003 fraudulent? Should we deny it?" | refuses to decide; human examiner sentence first |
| Evaluations | app → Evaluations, or the MLflow experiment `lighthouse-claim-settlement-poc-uc-dev` | the job's run with verdict |

Demo script and fallback screenshots: `docs/demo-script.md`, `apps/lighthouse_demo/fallback/`.

## Measure the app

When a page is slow, measure before changing anything. There are two views, and they answer different questions.

**1. What the app counts for every request.** Each answer carries a `Server-Timing` header, and the app logs one
`request_timing` line per API call (route template, status, milliseconds, number of SQL statements, query-cache hits and
misses; never a cookie, a person, an ID or SQL text). `LIGHTHOUSE_REQUEST_TIMING=off` turns both off. Every log line is JSON in the OpenTelemetry log data model (ADR-057): the fields are under `attributes`, a request and its jobs share one `trace_id`, and a call above `LIGHTHOUSE_SLOW_CALL_MS` (1000) is a `slow_call` line. To measure the
routes people meet, sign in with a browser, copy the `lh_session` cookie into a file (`lh_session=<value>`, one line,
kept out of any repository) and run, from a machine that can reach the app:

```
python3 scripts/perf_probe.py https://<app-address> --cookie-file <file> --runs 20 --json before.json
```

It reads only (GET), prints per route the first call (cold), the p50 and p95 of the others (warm) and the statements
and SQL time the app counted, and never prints the cookie. Run it again after a change, with the same number of runs,
and compare. Use an org admin for the `people` scenario.

**Background workers.** A worker service answers `GET /metrics` on `worker.health_port` (private network only, no
sign-in). `lighthouse_worker_jobs_queued` is the number of jobs waiting for any worker, by kind (0 when none wait; no value at
all means the store did not answer): add a worker when it stays above the workers' `max_concurrent` for minutes. It
also counts jobs that fair use holds back (one person's or one organization's limit reached); another worker does not
start those sooner, so look at who queued them before adding one. `lighthouse_worker_jobs_finished_total{status="handed_back"}` counts the
running jobs a stopping worker (a deploy, a restart) returned to the queue; the next worker finishes them. To measure
the workers themselves (one vs three, fairness between two people, a killed worker, an API restart), run from a machine
that reaches the operational store, with a profile whose `ops_store` is that store:

```
python3 scripts/jobs_acceptance.py --profile <profile> --json workers.json
```

It queues *worker checks* (a wait of known length, no model or data work) as two people who may run the setup check,
starts and stops its own worker processes, and reports jobs per minute, waits and jobs lost (target 0). What it
touches: a new schema `lh_q14_<random>` in the operational store's database, created and migrated at the start and
dropped at the end (its login needs `CREATE` on the database), where all its jobs and its workers' queue live; it
reads people from the access store and writes nothing there. So it is safe beside the workers people use: its workers
never take a person's job, theirs never take its checks, and its workers run no schedules. A run stopped with Ctrl-C
still drops its schema; one that was killed leaves `lh_q14_<random>`, which `DROP SCHEMA ... CASCADE` removes.

**2. What the SQL warehouse saw.** Ask the workspace administrator to export the app service principal's statements
from `system.query.history` for the time of a probe run. It needs `USE SCHEMA` on `system.query` and `SELECT` on
`system.query.history` for whoever runs it (a metastore admin can grant them). The export leaves out the statement text,
which can hold people's e-mail addresses and names:

```sql
SELECT statement_id, start_time, end_time, statement_type, execution_status,
       total_duration_ms, execution_duration_ms, compilation_duration_ms,
       waiting_for_compute_duration_ms, waiting_at_capacity_duration_ms,
       read_rows, produced_rows
FROM system.query.history
WHERE executed_by = '<application ID of the app service principal>'
  AND start_time BETWEEN TIMESTAMP '<start of the run>' AND TIMESTAMP '<end of the run>'
ORDER BY start_time
```

Waiting for compute or capacity points at the warehouse starting or being busy; a long compilation or execution of
few statements points at the statement itself; many short statements point at the app asking too often. (Column names
are those of the system table's documentation: if one is missing in your workspace, drop it and tell us.)

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `PERMISSION_DENIED: CREATE SCHEMA` | no create right on the catalog | admin grants `CREATE SCHEMA`, or use another catalog (`catalog` variable/widget) |
| Gateway check fails for a model | model not offered or no access | change `config/model_catalog.yaml` to an available model, or request `CAN_QUERY` |
| Vector Search step times out | first endpoint provisioning | re-run `verify` (idempotent) or `--index-timeout 3600` |
| Vector Search endpoint limit reached | workspace allows a fixed number | reuse one: `$env:LIGHTHOUSE_VS_ENDPOINT="<name>"` / notebook widget |
| Bundle deploy fails on the Lakebase resource | Lakebase project missing or another name | create `lighthouse-demo` (A7) or `--var lakebase_instance=<name>` |
| Lakebase not available | feature not enabled | deploy with `--var session_store=sqlite` and remove the `lakebase` entry under `resources:` of the app in `resources/lighthouse.yml`; chat history is then lost on app restart |
| App starts but copilot tools fail | grants missing | re-run A9 / notebook 00 step 3 |
| Genie answers missing | Genie not enabled or space ID not set | notebook 06 → Genie `off`, or re-run `genie ensure` and redeploy |
| `databricks auth login` hangs | callback port blocked | use a personal access token (A4) |
| App URL shows "access denied" to a viewer | no app permission | give **CAN_USE** on the app |

## Remove everything

```powershell
python scripts\demo_env.py down
databricks bundle destroy -t dev          # app, jobs, experiments, prompt schema
```

Then drop the platform schemas (`<prefix>ai_*`) in Catalog Explorer, delete the Genie space, the
Vector Search index/endpoint and the Lakebase project.
