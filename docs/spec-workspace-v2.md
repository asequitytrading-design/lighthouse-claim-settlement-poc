# Spec: Workspace v2 — navigation, Kong-first without Unity Catalog, setup doctor

**Status:** proposed 2026-12-01 (product lead: the Lead). Work is split into items with owners at the
end; each item is a branch from `dev` and a pull request into `dev` (see "How we work").
Decisions marked **D-n** become ADRs (ADR-025 onwards) when the first item that needs them merges.

Three drivers:
1. The left panel has grown page by page; the mock (`demo.html`, 2026-11-24) groups it into
   **Workspace / Build / Operate**. We take the grouping, not every page.
2. The client asked us to **remove Unity Catalog**. Unity Catalog (UC) sits under the prompt
   registry, evaluation datasets, platform tables, Vector Search, Genie, managed MCP, trace tables
   and the gateway's usage system table, so this changes most of the platform layer. Kong is the
   organisation's chosen AI gateway, so it becomes the only gateway everywhere.
3. The first setup on the client workspace (zip v2) was slow because workspace names and model
   names had to be found and fixed by hand across several files. Setup must find these differences
   itself and tell the developer exactly what to replace, and where.

## Track A — Navigation (Workspace / Build / Operate)

### What we have vs the mock

| Mock item | We have today | Decision |
|---|---|---|
| Overview | nothing (the app opens on Playground) | **Add** as *Home*: what needs attention (versions pending review, running evaluations, latest runs, live agents, gateway status). Every count links to the page that acts on it. |
| Agents | Claims Copilot (chat); "Agents" is a roadmap placeholder | **Add** as a catalogue of live agents: the published prompt (`@champion`), model route, tools, latest evaluation signal, *Open* → chat. One agent today; the full agent registry stays roadmap R6. |
| Experiments | MLflow experiments behind the scenes; *Use cases & scoring* tab in Evaluations | **Drop.** The mock's "experiment" (a workbench per agent/use case holding prompts, datasets and runs) is what our **use case** already is. Two containers for the same thing confuse authors. *Use cases* moves up to Workspace and grows into the use-case home page (R8); the MLflow experiment stays the evidence store, linked from a run. |
| Prompt Registry | Prompt Registry | Keep. |
| Prompt Playground | Playground | Keep. |
| Data & Evaluation Sets | *Datasets (golden sets)* tab in Evaluations | **Promote** to its own page *Datasets*. The mock's source-sample mapping and "Draft cases with LLM" stay roadmap (R7, R11). |
| Evaluation Runs | Evaluations (runs, compare, jobs) | Keep as *Evaluations* (runs, compare, jobs only). |
| Review & Publish | *Review & publish* tab inside a prompt version | **Promote** to a page: the queue of versions waiting for review across all prompts, with their evidence run; *Review* opens the existing version page on its review tab (no second review UI). |
| Model Management | `config/model_catalog.yaml` + prices in platform tables; no page | **Add** *Models*, read-only: logical name, gateway route, provider, role, price, status. Changes stay in config through a pull request (governed), shown with the command. |
| AI Gateway | Kong locally; Unity Gateway on Databricks; no page | **Add** *AI Gateway* (Kong): routes ↔ logical models, health, last call seen, rate limits, tunnel status in dev. Read-only; no gateway admin from the app. |
| Observability & Traces | Dashboard | **Rename** to *Observability* with tabs *Usage & cost* (today's dashboard) and *Traces* (recent MLflow traces, link to the MLflow UI). No separate Traces page. |
| — | Developer CLI | Moves to the panel footer as *Developer guide*. |
| — | Roadmap: Use case studio, Scorer library, Agents, Access & roles, Environments | *Agents* becomes real. *Scorer library* stays under Build (marked "soon"). *Use case studio* becomes an action on *Use cases* later (R11), not a page. *Access & roles* and *Environments* go into a collapsed **Admin** group (soon). |

### Target left panel

```
WORKSPACE        Home · Agents (+ copilot conversations) · Use cases
BUILD            Prompts · Playground · Datasets · Evaluations · Review & publish · Scorer library (soon)
OPERATE          Models · AI Gateway · Observability
footer           Developer guide · Admin (soon: Access & roles, Environments) · status · theme
```

Rules: group headers are labels, not links; the collapsed rail keeps one icon per page with a
divider between groups; old hash routes keep working (`#evals/usecases` → `#usecases`,
`#evals/datasets` → `#datasets`, `#dashboard` → `#observability`); the copy follows the UI rules in
CLAUDE.md (verb-first, sentence case, never "demo"/"POC"); `docs/demo-script.md` and
`docs/demo-usecase-intake-triage.md` change in the same pull requests.

## Track B — No Unity Catalog; Kong as the only gateway

### Assumption to confirm with the client (item S3)

"Remove Unity Catalog" is read as: **no UC catalogs, schemas, functions, volumes, Delta tables,
grants or system tables**, while Databricks Apps, Lakebase, MLflow experiments, secret scopes and
serverless notebooks stay available. Note: **UC volumes and Delta tables are UC objects too**, so
"upload the metrics to a volume / Delta table" would bring UC back. **D-1:** the Databricks-side
store is **Lakebase (managed Postgres)**: no UC, no SQL warehouse, and our Postgres dialect is
already proven end to end (R13 step 6). If the client means something narrower (for example "no
new catalog, but you may use one schema"), the plan gets smaller, not different.

### Replacements

| Today (needs UC or a Databricks-only service) | v2 | Port | Item |
|---|---|---|---|
| Unity Gateway (`system.ai.*` models, `CAN_QUERY`) | **Kong** on every profile (D-2). Local: Kong OSS on the developer machine. Our dev workspace: the app reaches local Kong through an **ngrok** tunnel (D-3). Client: their Kong. Model names live only in the gateway routes and `config/model_catalog.yaml`. | 1, 2 | B1, B2 |
| `system.ai_gateway.usage` (admin `SELECT`) | **Kong logs** (`file-log` with ai-proxy token statistics, `correlation-id`) parsed into `gateway_usage` locally; `lighthouse platform usage push` uploads new rows to the Databricks-side store, idempotent by request ID (D-4) | 3 | B3 |
| Platform tables in UC schemas + SQL warehouse | Same Alembic chain on **Lakebase** (`dialect: postgres`, OAuth token connection) | 4 | B4 |
| Prompt registry on UC (`databricks-uc`) | Own registry tables (prompt, version, alias, tag) behind `PromptRegistry`; one implementation for every environment; seed pack imports into it (D-5) | 6 | B5 |
| MLflow managed-evals UC datasets | Own dataset records + the existing snapshot table behind `DatasetStore` | 5 | B6 |
| Mosaic AI Vector Search (UC index) | **pgvector** in the same Postgres; embeddings through Kong | 9 | B7 |
| Managed MCP (UC functions, Vector Search, Genie) | MCP tools served by the app itself (`get_claim_case`, `search_guidance`); `tool_provider: mcp_servers` pointing at it | 8 | B8 |
| Genie (UC tables) | **Deferred** (D-6): portfolio questions answer "not available in this environment" (catalogued notice) until an own text-to-SQL tool exists (read-only role, allow-listed views, row limit) | 10 | B9 (stretch) |
| UC trace tables (ADR-017) | MLflow experiment trace storage (the existing fallback) | 7 | B5 |
| Lakeview dashboard (needs a warehouse) | The app's *Observability* page only | 14 | B10 |
| UC grants for the app (`platform app grants`) | Lakebase role for the app's service principal, `CAN_EDIT` on the experiment, `READ` on the secret scope | 12 | B10 |

**D-3, the ngrok route, is for our dev workspace and demos only.** A client workspace never calls a
developer laptop: there the gateway URL is the client's Kong. Tunnel rules: Kong `key-auth` stays
on; the ngrok endpoint also requires a secret header (traffic policy); the key lives in a Databricks
secret scope, never in the bundle; synthetic data only; the tunnel runs only while a demo runs.
**Risk:** Free Edition limits outbound internet from serverless/Apps; spike S1 proves the route with
one call before anything is built on it. Fallback: run the app locally (local mode exists) for the
demo and use the workspace only to show hosting.

**Data flow (dev):** app (Databricks Apps) → ngrok → Kong (laptop) → Ollama / provider APIs. Kong
writes one log line per call → `lighthouse platform usage collect` (local Postgres `gateway_usage`)
→ `usage push` → Lakebase `gateway_usage` → the app's Observability page. The app keeps recording
its own `model_invocation` rows as today, so the dashboard works even before the first push.

## Track C — Setup doctor (finds the differences, says what to replace)

**D-7: one designated file for everything that differs per workspace,** `config/workspace.yaml`:
workspace host, app name, Lakebase project/branch/database, experiment path, secret scope + key
names, gateway base URL, and the logical model → gateway route map. Profiles, the model catalog
and the bundle read from it; nothing workspace-specific lives anywhere else.

`lighthouse platform doctor` (read-only; notebook 00 **step 0a**, before the access check):
1. **Code scan:** workspace-specific literals outside the designated files (hosts, workspace and
   space IDs, e-mail addresses, `system.ai.*` names, catalog names) → "move to
   `config/workspace.yaml` key …".
2. **Environment scan:** compares the file with the workspace it runs in: host, app (exists /
   free name), Lakebase project and database, experiment path writable, secret scope and key
   present, gateway reachable, and each logical model's route answering (route list, no paid call).
3. **Report:** one table `item | file:line | value in the file | found in the workspace | replace
   with`, plus `config/workspace.suggested.yaml` with the values found. The developer replaces the
   values (the doctor never edits tracked files); the notebook stops while a difference remains.

## Track D — Admin access: remove what we can, justify what stays

| Component | Admin needed today | v2 | If kept: why |
|---|---|---|---|
| UC catalog `USE CATALOG` / `CREATE SCHEMA` | often | **removed** (Lakebase) | – |
| SQL warehouse `CAN_USE` | sometimes | **removed** | – |
| `system.ai` models `CAN_QUERY` / Unity Gateway | yes | **removed** (Kong) | – |
| `system.ai_gateway.usage` `SELECT` | yes | **removed** (Kong logs) | – |
| Vector Search endpoint | often | **removed** (pgvector) | – |
| Genie spaces | sometimes | **removed** (deferred, D-6) | – |
| Managed MCP preview | yes (workspace preview) | **removed** (app-served MCP) | – |
| UC trace tables, Lakeview | sometimes | **removed** | – |
| Databricks Apps enabled + allowed to create apps | if disabled | **kept** | the hosting; no Databricks alternative without it. One-time toggle, or the admin creates the app and gives `CAN_MANAGE`. |
| Lakebase enabled + allowed to create a project | if disabled | **kept** | the only Databricks-side database without UC (platform tables, sessions, vectors). Or the admin creates the project and gives `CAN_MANAGE`. |
| Outbound HTTPS from Apps to the gateway host | if serverless egress is restricted (account network policy) | **kept** | the app must reach Kong. Ask to allow one host (the client's Kong). |
| Secret scope for the gateway key | only if scope creation is restricted | **kept** | the gateway key must not sit in code or the bundle. Or the admin creates the scope and grants `WRITE`. |
| Serverless notebooks | if disabled | **kept, optional** | runs notebook 00; the same setup runs from a laptop CLI instead. |
| MLflow experiment in the user's folder, app `CAN_USE` for viewers | no | kept | owner grants these; no admin. |

The access check (`platform/access_check.py`) is rewritten for this footprint, and notebook 00
prints this table's "why" next to every request it sends to the admin.

## How we work (branches)

- `dev` is the default branch. Start every item from `dev`: `git switch dev && git pull && git
  switch -c feat/<item>-<slug>`; open the pull request **into `dev`**; the `test` check must pass;
  the author merges into `dev` after a teammate's look; `dev` is what we test.
- `main` changes only through a pull request **from `dev`**, approved by the Lead (code owner). The
  Lead keeps the admin bypass for their own pull requests. The check *PR into main comes from dev*
  rejects any other source branch.
- Git cannot stop someone from creating a branch off `main`; what is enforced is where it can go:
  feature pull requests target `dev`, and only `dev` reaches `main`.

## Work items and owners

Owners are roles: **Lead** (product owner; approves `main`), **TL** (tech lead), **SDE3**. Names stay out of this public repository.

Sizes: S ≤ 1 day, M 2-3 days, L 4-5 days. Order: phase 0 first; within a phase, items run in
parallel unless "after" says otherwise.

| # | Item | Owner | Size | After | Done when |
|---|---|---|---|---|---|
| **Phase 0 — de-risk** |||||
| S1 | Spike: Databricks App → ngrok → local Kong (one call, key + header) on our dev workspace | TL | S | – | answer recorded in the ledger; fallback chosen if blocked |
| S2 | Spike: MLflow on Databricks without UC (experiment runs, traces, evaluate; registry unavailable) | SDE3 | S | – | what works and what does not, recorded |
| S3 | Confirm with the client what "remove UC" covers (Apps, Lakebase, secrets, experiments allowed?) and the client Kong URL | Lead | S | – | written answer; D-1 confirmed or changed |
| **Phase 1** |||||
| A1 | Grouped left panel, collapsed rail, route redirects, Developer guide in footer, Admin group | Lead | M | – | panel matches "Target left panel"; old links work; demo docs updated |
| A2 | Datasets and Use cases as their own pages (moved out of Evaluations) | Lead | S | A1 | same features, new places |
| A3 | Review & publish queue page | Lead | M | A1 | lists pending versions across prompts with evidence; opens the version review |
| B1 | Kong on every profile; Unity Gateway path removed; request tags as Kong headers; key from a secret scope | TL | M | S1 | `databricks` profile calls Kong; tests offline |
| B2 | `scripts/tunnel.py up/down` (ngrok + traffic policy), docs | TL | S | S1 | demo route documented and repeatable |
| B3 | UsageSource `kong_log` + `platform usage collect` / `usage push` | TL | M | – | Kong calls appear in `gateway_usage` locally and after a push on the Databricks side; idempotent |
| B4 | Platform store on Lakebase (`dialect: postgres`, OAuth token), no SQL warehouse | SDE3 | M | S2, S3 | migrations to head on Lakebase; app reads its tables there |
| **Phase 2** |||||
| A4 | Home page | Lead | M | A1 | counts link to their pages |
| A5 | Agents catalogue; Models page; AI Gateway page | Lead | M | A1, B1 | read-only pages from config + gateway status |
| A6 | Observability with Usage & cost and Traces tabs | Lead | S | A1 | traces listed from the experiment |
| B5 | PromptRegistry on our store (new revision), traces in experiment storage, seed pack imports prompts there | SDE3 | L | B4 | Prompt Registry, review and publish work without UC; seed import complete |
| B6 | DatasetStore on our store (records + snapshots) | SDE3 | M | B4 | Datasets and evaluations work without UC |
| B7 | VectorIndex on pgvector; knowledge build through Kong embeddings | TL | M | B1, B4 | copilot guidance answers with quotes |
| B8 | App-served MCP tools; `tool_provider: mcp_servers` | TL | M | B4, B7 | copilot works with no managed MCP |
| C1 | `config/workspace.yaml` (D-7); profiles, model catalog and bundle read from it | SDE3 | M | B1, B4 | no workspace-specific value outside the file |
| C2 | `platform doctor`: code scan, environment scan, report + suggested file; notebook 00 step 0a | Lead | M | C1 | a wrong host or model name is reported with file:line and the replacement |
| **Phase 3** |||||
| B10 | Setup without UC: notebook 00, app grants (Lakebase role, experiment, secret scope), bundle resources, access check for the v2 footprint (Track D) | SDE3 | M | B5-B8 | fresh workspace set up by notebook 00 with only Track D's kept items |
| D1 | Docs and rules: CLAUDE.md (Kong-only, no UC), ADR-025+, portability map 2.0.0, runbook, metrics | Lead | S | B10 | docs match the code |
| E1 | Zip v3 and a run on the client workspace | Lead + all | S | all above | setup completes; findings fixed |
| B9 | (stretch) own text-to-SQL tool for portfolio questions | TL | M | B8 | read-only, allow-listed, row-limited; evaluated |

## KPIs (added to `docs/metrics.md` by the items that build them)

- **Setup time to first answer** (minutes from unzip to the copilot answering on a fresh workspace;
  target < 60).
- **Manual fixes during setup** (edits outside `config/workspace.yaml`; target 0).
- **Admin requests per setup** (target ≤ 4, Track D's kept items).
- **Gateway usage coverage** (calls in `gateway_usage` ÷ calls the app recorded; target ≥ 99 %).
- **Navigation:** clicks from Home to an open review (target ≤ 2).
