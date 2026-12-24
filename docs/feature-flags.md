# Feature flags: what is switched off, and how to switch it back on

`config/features.yaml` is the one place that shows or hides a tab (one line per tab, `true`/`false`, with the
tab's name in the comment). It ships with **every tab on**; the original client-demo scope (prompt registry,
evaluations, observability, Lakebase and scorers) is what you get with `agents`, `models`, `gateway`, `doctor`,
`cli_guide`, `access` and `roadmap` set to `false`. A switched-off part is **not deleted**. This guide says, for each, what it covers, how to
enable it in the UI and in the backend, what it needs, and how to test it. Decision: ADR-027.

## How switches work

| Layer | What the switch does | Where |
|---|---|---|
| Defaults | one line per feature | `config/features.yaml` |
| Override | `LIGHTHOUSE_FEATURES`, a comma list of `+feature`, `-feature` or `all`; `default` changes nothing (a deployed app's setting is never empty: Databricks Apps refuse an empty value) | app env; bundle variable `features` (default `default`) |
| Backend | routes of a switched-off feature answer `404` with the catalogued notice "This feature is turned off" (`feature_disabled`), and are logged with a reference | `lighthouse_poc/features.py` (`API_PREFIXES`), middleware in `api/app.py` |
| UI | the left panel and links hide the pages; an address such as `#agents` opens Home, and Home asks nothing of a switched-off feature (`src/lib/homeLoads.ts`) | the UI reads the `features` map from `GET /api/bootstrap` before any page loads (`Sidebar.tsx` `FEATURE_OF`; PF4) |
| Infrastructure | resources a feature needs (Genie space, Vector Search, usage-sync job) are not deployed until enabled | `databricks.yml`, `resources/lighthouse.yml`, `resources/optional/` |

**Enable in the UI**: there is no toggle screen on purpose (a switch changes what is deployed). Change the
flag, redeploy, restart the app: the UI follows the backend.

**Enable in the backend** (pick one):

1. Permanent: edit `config/features.yaml` (`agents: true`), redeploy.
2. Per deployment: bundle variable, e.g. in `.databricks/bundle/dev/variable-overrides.json`:
   `{"features": "+agents,-playground"}`, then `databricks bundle deploy -t dev`.
3. Local run: `LIGHTHOUSE_FEATURES="+agents" apps/lighthouse_demo/run_local.sh`.

Check the result: `GET /api/health` or `GET /api/bootstrap` → `features` (and the left panel). An unknown feature name in
`LIGHTHOUSE_FEATURES` stops the app at start with a configuration error naming the valid ones.

## Feature table

| Flag | Default | UI pages | API routes (prefix) | Needs when ON |
|---|---|---|---|---|
| `home` | on | Home | none | none |
| `registry` | on | Prompt Registry | `/api/prompts` | UC prompt schema, `app grants --authoring` |
| `review` | on | Review & publish | `/api/review` | as `registry` |
| `evals` | on | Evaluations | `/api/evals` | warehouse, eval job, model endpoints |
| `datasets` | on | Datasets | `/api/datasets` | `<prefix>ai_marketplace` tables |
| `usecases` | on | Use cases (with *All experiments* for administrators) | `/api/usecases`, `/api/experiments`, `/api/scorers` | as `datasets` |
| `playground` | on | Playground | `/api/playground` | serving endpoints (`CAN_QUERY`) |
| `scorers` | on | Scorers page, judges toggle | `/api/scorer-library` | platform tables; judge endpoint or `databricks-managed-judge` |
| `observability` | on | Observability: Overview, Model drill-down, Traces | `/api/dashboard`, `/api/usage`, `/api/traces` | warehouse, `ai_observability` views |
| `lakebase` | on | Observability → Lakebase tab; Home → Platform | none (status in `/api/health/deep`) | Lakebase instance, `vector` extension |
| `agents` | on | Agent chat: **Open agent** in the Agent Registry and **Open** under *Live agents* on Home | `/api/chat`, `/api/sessions`, `/api/cache` | see "Agents" below |
| `agents_old` | on | Agent Registry Old (`#agentsold`, not in the left panel): the earlier read-only agent list | `/api/agents` | nothing depends on it: the Agent Registry, Home and the chat read `/api/agents/marketplace`; switch it off with `-agents_old` |
| `agent_marketplace` | on | Agent Registry (left panel): every registered agent with the one prompt it runs | `/api/agents/marketplace` (longest prefix: not covered by `agents`) | agents come from `agent:` blocks in `config/evals/*.yaml` (revision 0016, `lighthouse platform agents sync`) or are created, edited and deleted on the page (`agent.create` / `agent.edit`; form choices from `config/agent_options.yaml`, the model catalog, `config/evals` and the Prompt Registry); prompts from the Prompt Registry, waiting at most `LIGHTHOUSE_PROMPT_LOOKUP_TIMEOUT` seconds (default 8) |
| `models` | on | Models, model upgrade | `/api/platform/models`, `/api/platform/model-upgrades` | model catalog synced |
| `model_governance` | on | Model Management → Register, Parameters (and the Council tab): which models may be used (MM8), assessment of a model (MM10) | `/api/platform/model-register`, `/api/platform/model-parameters`, `/api/platform/model-assessments` | revisions 0039 and 0040; the register checks nothing until the profile's `model_register.mode` is `warn` or `enforce` (default `off`) |
| `gateway` | on | AI Gateway | `/api/platform/gateway` | see "AI Gateway" below |
| `doctor` | on | Doctor (not listed in the left panel since X-14; open `/#doctor`, needs `doctor.run`) | `/api/platform/doctor` | `config/workspace.yaml` filled |
| `cli_guide` | on | Developer guide (left panel, Operate) | `/api/cli` | none |
| `access` | on | Access & roles, Organizations (members, group mappings, settings, audit, organizations), in the *Admin* overlay menu, shown only to people with an admin permission (X-14) | `/api/access` | access control on (`access.mode` audit or enforce); sign-in, `/api/me` and `/auth` stay available when off |
| `activity` | on | Background jobs: the *Activity* page (left panel, `job.view`), the header's Activity tray and the finish notices of queue jobs (Q5); `/api/jobs` lists, counts (`/summary`), details, cancels and streams them (Q4). The *Job limits* page (Admin, superadmins, X-68) and `/api/platform/job-limits` belong to it too. Evaluations are background jobs since Q6: with it off they still run, but the screens cannot follow them (no progress, no finish notice); keep it on wherever `evals` is on | `/api/jobs`, `/api/platform/job-limits` | none (in memory); `ops_store` postgres or lakebase for jobs that survive a restart and for live updates across processes |
| `roadmap` | on | Environments ("soon" preview; not listed in the left panel since X-14, open `/#environments`) | none | none |

`/api/bootstrap` (the UI's start call: person, sign-in options, feature map), `/api/health` (liveness),
`/api/health/deep` (the full check, signed in), `/api/models` (model list) and `/api/warmup` are always on; warm-up
skips the copilot steps while `agents` is off.

## Enabling the switched-off features

### Agents (Claims Copilot) — `agents`
1. Enable Vector Search and Genie first (below); the copilot's tools are the managed MCP servers over
   `<prefix>ai_claims` (UC function `get_claim_case`), the knowledge index and Genie (ADR-018).
2. `features: "+agents"`; the session store must work (Lakebase or sqlite).
3. Notebook 00 with `vector_search = true`, `genie = true` (creates the index, 10-20 min the first time, and the Genie space);
   it writes `genie_space_id` into `variable-overrides.json`.
4. Add the Genie app resource back to `resources/lighthouse.yml` under the app `resources:` list and the
   env entry next to `DATABRICKS_WAREHOUSE_ID`:
   ```yaml
   - {name: LIGHTHOUSE_GENIE_SPACE_ID, value: "${var.genie_space_id}"}      # env
   - name: genie-space                                                        # resources
     genie_space: {name: lighthouse-claims, space_id: "${var.genie_space_id}", permission: CAN_RUN}
   ```
5. Embeddings endpoint: set `model_routes.embed-default` (workspace.yaml line 31) to a serving endpoint
   with the same output dimension as the Vector Search index (1024 by default), and add a
   `serving-embedding` app resource like `serving-small`.
6. Notebook 06: `genie = on`, `semantic_cache = on` (live settings in `<mkt>.app_config`).
7. Test: `pytest tests/test_claims_copilot_tools.py tests/test_agent_core.py tests/test_agent_registry.py`; in the
   app, ask one question and check the tool cards.

### Vector Search / knowledge base — no flag, notebook widget
`00_workspace_setup` widget `vector_search = true` (and `02_ai_marketplace_platform_setup`). Needs a Vector
Search endpoint (`LIGHTHOUSE_VS_ENDPOINT`, profile `platform.vector_search_endpoint`, default `lighthouse-vs`)
and an embedding model route. `verify` without `--no-vectors` builds and tests the index.

### Genie — notebook widget plus app resource
See "Agents" steps 3-4. Profile key `platform.genie_space_id` (`databricks.yaml` line 76) can be left empty:
the space is found by title.

### AI Gateway (Unity Gateway) — profile
1. Run the app and jobs with profile `databricks` instead of `databricks-serving`: bundle variable
   `profile` = `databricks`; set `small/medium/judge_model_service` (the `system.ai.*` names).
2. `model_routes` in `workspace.yaml` then hold gateway service names, not endpoint names.
3. Optional usage copy for the cost views: include `resources/optional/gateway_usage_sync.yml` under
   `include:` in `databricks.yml`; the profile's `platform.usage_source` must be `databricks_system_table`
   (`databricks.yaml` line 83; `databricks-serving.yaml` overrides it to `none`).
4. `features: "+gateway,+models"` for the AI Gateway and Models pages.
5. Test: `pytest tests/test_config_and_gateway.py tests/test_usage_tracking.py`.

### Kong (local only)
Kong is the organisation's selected AI gateway for non-Databricks environments but is not deployed
on Databricks. Local use is unchanged: `docker compose up -d`, profile `local` or `local-postgres`
(`docs/local-development.md`). To front Databricks with Kong later, add a `gateway.kind: kong`
profile whose `base_url` is the Kong proxy and fill `workspace.yaml` lines 20, 21, 23 (secret scope,
key, base URL); the doctor then checks them again.

### Models, Doctor, Developer guide, roadmap previews
Flip the flag; no other prerequisites. Doctor needs `config/workspace.yaml` filled in; its notebook
(`07_workspace_doctor`) works with or without the flag.

### Access & roles, Organizations
Needs access control on in the profile (`access.mode: audit` or `enforce`, an `identity` provider and the
platform store; ADR-028). With the flag off the two pages and `/api/access/*` are gone, while sign-in,
`/api/me` and the org switcher stay, because they are part of access control itself. Test:
`pytest tests/test_access_admin_api.py`.

## Switches that are not tabs

| Setting | What it does | Default | Where |
|---|---|---|---|
| `LIGHTHOUSE_SLOW_CALL_MS` | An outside call (SQL, connection wait, Lakebase, MLflow, gateway) that takes longer is written as one `slow_call` line (X-113). | 1000 | environment of the app and worker (`telemetry.slow_call_ms`); `tests/test_telemetry.py` |
| `LIGHTHOUSE_REQUEST_TIMING` | `off` removes the `Server-Timing` response header and the `request_timing` log line (PF0; the counters stay but cost only a context lookup). Nothing else changes. | on | environment of the app (`AppSettings.request_timing`, `api/settings.py`); `tests/test_request_timing.py` |

## Turning a demo feature off
Example: no Lakebase on the workspace. `features: "-lakebase"`, bundle variable `session_store: sqlite`, and
remove the `lakebase` resource from the app in `resources/lighthouse.yml`. The status card and
`/api/health/deep.lakebase` disappear; nothing else changes.

## Tests that guard the switches
`tests/test_features.py` (defaults, overrides, unknown names, path ownership, 404 notice, health map,
warm-up, serving profile, Lakebase status), `tests/test_databricks_bundle.py` (the bundle matches the
profile and flags). When adding a page or route, add it to `API_PREFIXES` in `features.py` and to
`FEATURE_OF` in `Sidebar.tsx`.
