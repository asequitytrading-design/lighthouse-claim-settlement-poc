# Spec: Workspace v2 — navigation, Kong-first with Databricks showcase layers, setup doctor

**Status:** **Track A and Track C (C1, C2) done; B3 done under the AI gateway plan; S1-S3, B1, B2, B4-B10, D1 and E1 dropped 2026-12-20 (X-60)**: superseded by ADR-027 (the app without Kong) and `docs/spec-ai-gateway.md` (Nebula controls the client's own Kong); S3 and E1 continue as the client deployment actions A15-A17. Originally proposed 2026-12-01 (product lead: the Lead). Work is split into items with owners at the
end; each item is a branch from `dev` and a pull request into `dev` (see "How we work").
Decisions marked **D-n** become ADRs (ADR-025 onwards) when the first item that needs them merges.

**Database (decided 2026-12-20):** Postgres is the platform's relational database, with **pgvector** (embeddings, semantic cache) and **PgQueuer** (background jobs). In the POC phase it runs on **Databricks Lakebase**; once the dev environment is ready it runs on **Amazon RDS for PostgreSQL**, as the target architecture (AWS + Databricks + Kong) says. Locally: `local-postgres`.

Three drivers:
1. The left panel has grown page by page; the mock (`demo.html`, 2026-11-24) groups it into
   **Workspace / Build / Operate**. We take the grouping, not every page.
2. The client first asked us to **remove Unity Catalog**, yet the engagement must also **show the
   Databricks offerings** (Unity Catalog, Vector Search, Genie, managed MCP, Lakeview, UC traces,
   Databricks-hosted models, gateway usage tables), most of which sit on Unity Catalog. Resolution
   (2026-12-01): a **base layer** that needs no Unity Catalog and almost no admin, plus
   **Databricks showcase layers** switched on per service as the client grants access; when a
   service is not available, its backup takes over (capability-checked, SKIPPED with the reason).
   Unity Catalog and Vector Search are expected to be granted first. Kong is the organisation's
   chosen AI gateway and the only gateway on every profile.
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
| AI Gateway | Kong locally; Unity Gateway on Databricks; no page | **Add** *AI Gateway* (Kong): routes ↔ logical models, health, last call seen, rate limits, tunnel status in dev. Read-only at first; since 2026-12-17 agents, keys, aliases and budgets are set from the app (`docs/spec-ai-gateway.md`). |
| Observability & Traces | Dashboard | **Rename** to *Observability* with tabs *Usage & cost* (today's dashboard) and *Traces* (recent MLflow traces, link to the MLflow UI). No separate Traces page. |
| — | Developer CLI | Moves to the panel footer as *Developer guide*; since X-7 it sits in the Admin group. |
| — | Roadmap: Use case studio, Scorer library, Agents, Access & roles, Environments | *Agents* becomes real. *Scorer library* stays under Build (marked "soon"). *Use case studio* becomes an action on *Use cases* later (R11), not a page. *Access & roles* and *Environments* go into a collapsed **Admin** group (soon). |

### Target left panel

```
WORKSPACE        Home · Agents (+ copilot conversations) · Use cases
BUILD            Prompts · Playground · Datasets · Evaluations · Review & publish · Scorer library (soon)
OPERATE          Models · AI Gateway · Observability
footer           Admin (Access & roles*, Environments*, Developer guide, Doctor) · status · theme   (X-7)
```

Rules: group headers are labels, not links; the collapsed rail keeps one icon per page with a
divider between groups; old hash routes keep working (`#evals/usecases` → `#usecases`,
`#evals/datasets` → `#datasets`, `#dashboard` → `#observability`); the copy follows the UI rules in
CLAUDE.md (verb-first, sentence case, never "demo"/"POC"); `docs/demo-script.md` and
`docs/demo-usecase-intake-triage.md` change in the same pull requests.

## Track B — Base layer and Databricks showcase layers (Kong-first)

### The rule (D-1)

Every Databricks service below is the **primary** implementation where the client grants it, and a
**backup** implementation takes over where it is not available. Setup decides per service from the
access check (on / SKIPPED with the reason) and writes the choice into `config/workspace.yaml`;
the app shows which one is active (Models, AI Gateway and Observability pages). Both paths sit
behind the existing ports (`docs/portability.md`), so neither is a fork of the code. The base
layer alone must run the full demo; each granted layer adds its Databricks feature on top.

The client's access requests are grouped in three requests (Track D) and sent as one sheet
(`lighthouse-databricks-access-requests.xlsx`, shared outside the repository).

### Services, primary and backup

| Service | Primary (when granted) | Backup (base layer) | Needs | Port | Item |
|---|---|---|---|---|---|
| Model gateway | **Kong** everywhere (D-2). Our dev workspace reaches local Kong through an **ngrok** tunnel (D-3); a client uses its own Kong | – (no backup needed) | Apps egress to the Kong host, secret scope | 1, 2 | B1, B2 |
| Databricks-hosted models | `system.ai.*` models as **Kong upstreams** (Databricks models shown through the client's gateway) | Kong upstreams outside Databricks (Ollama locally, provider APIs) | Request 3 | 1 | B1 |
| Gateway usage | Kong logs → `gateway_usage` (always, D-4) **plus** `system.ai_gateway.usage` shown side by side when readable | Kong logs only | Request 3 (system table) | 3 | B3 |
| Platform tables | Unity Catalog schema (today's code) | **Lakebase** (`dialect: postgres`, proven in R13 step 6) | Request 1 | 4 | B4 |
| Prompt registry | MLflow prompt registry on Unity Catalog (today) | own registry tables (prompt, version, alias, tag) | Request 1 | 6 | B5 |
| Evaluation datasets | MLflow evaluation datasets on Unity Catalog (today) | own records + the existing snapshot table | Request 1 | 5 | B6 |
| Traces | Unity Catalog trace tables (ADR-017) | MLflow experiment storage (existing fallback) | Request 1 (+ preview if the workspace needs one) | 7 | B5 |
| Guidance retrieval | **Mosaic AI Vector Search**, index in our schema, **embeddings from Kong** (self-managed: no Databricks model needed) | pgvector in Lakebase | Request 1 + Request 2 (endpoint) | 9 | B7 |
| Agent tools | Databricks **managed MCP** (UC function, Vector Search index, Genie) | MCP tools served by the app (`tool_provider: mcp_servers`) | Request 2 (+ the services behind it) | 8 | B8 |
| Portfolio questions | **Genie** space on our tables | none until our own text-to-SQL tool (D-6); a catalogued "not available here" notice | Request 1 (warehouse) + Request 2 | 10 | B9 (stretch) |
| Dashboard | **Lakeview** dashboard (`platform/dashboard.py`) **and** the app's Observability page | the app's Observability page | Request 1 (warehouse) | 14 | B10 |
| App permissions | UC grants to the app's service principal (today) | Lakebase role, experiment `CAN_EDIT`, secret scope `READ` | – | 12 | B10 |

**Order follows the expected grants:** Unity Catalog and Vector Search are expected at once, so
their primary paths (today's code) stay the main line and their backups (B4, B6, B7 pgvector) come
after the Kong work. The Kong switch (B1-B3) comes first because it removes the Unity Gateway
dependency in every case.

**D-3, the ngrok route, is for our dev workspace and demos only.** A client workspace never calls a
developer laptop: there the gateway URL is the client's Kong. Tunnel rules: Kong `key-auth` stays
on; the ngrok endpoint also requires a secret header (traffic policy); the key lives in a Databricks
secret scope, never in the bundle; synthetic data only; the tunnel runs only while a demo runs.
**Risk:** Free Edition limits outbound internet from serverless/Apps; spike S1 proves the route with
one call before anything is built on it. Fallback: run the app locally (local mode exists) for the
demo and use the workspace only to show hosting.

**Usage data flow (dev):** app (Databricks Apps) → ngrok → Kong (laptop) → model. Kong writes one
log line per call → `lighthouse platform usage collect` (local `gateway_usage`) → `usage push` →
the active platform store (Unity Catalog schema or Lakebase) → Observability. The app keeps
recording its own `model_invocation` rows, so the dashboard works before the first push.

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

## Track D — Access the client grants: three requests

Sent to the client as one sheet (`lighthouse-databricks-access-requests.xlsx`, kept outside the
repository). Each line names the minimum ask, who can grant it, what it shows and the backup if it
is refused. Setup never blocks on a refused line: the backup runs and the access check reports it.

**Request 1 — one schema and one SQL warehouse (unlocks most of the showcase)**

| Ask | Shows | Backup |
|---|---|---|
| The admin creates one schema (e.g. `lighthouse`) in any catalog, makes the developer its **owner**, and grants `USE CATALOG` on that catalog | UC tables, prompt registry, evaluation datasets, the `get_claim_case` UC function, trace tables; the owner grants the app's service principal itself | Lakebase tables, own registry and dataset store, experiment traces |
| `CAN_USE` on one existing SQL warehouse (serverless preferred) | Genie, Lakeview, SQL from the app | Lakebase (no warehouse), app dashboard only |

**Request 2 — three feature switches**

| Ask | Shows | Backup |
|---|---|---|
| `CAN_USE` on an existing Vector Search endpoint, or the right to create one | Vector Search (index in our schema; embeddings from Kong) | pgvector in Lakebase |
| Genie enabled (on some accounts also the account setting for partner-powered AI features) | Genie on our tables | "not available here" until our own text-to-SQL tool |
| Managed MCP servers enabled (if still a preview on the workspace) | Managed MCP over our function, index and Genie room | MCP tools served by the app |

**Request 3 — admin-only, optional (no Databricks-side workaround)**

| Ask | Who can grant | Why | Backup |
|---|---|---|---|
| `EXECUTE` on the named `system.ai` models (chat, judge, embedding), or `CAN_QUERY` on their serving endpoints | metastore or workspace admin | show Databricks-hosted models, still through Kong | models outside Databricks behind Kong |
| `SELECT` on `system.ai_gateway.usage` (system schema enabled) | metastore or account admin | Databricks' own usage record next to Kong's | Kong logs (already complete for the Observability page) |

**Always needed (base layer)** — Databricks Apps enabled and allowed to create apps (hosting);
Lakebase enabled and allowed to create a project, or `CAN_MANAGE` on one (sessions and the backups);
outbound HTTPS from Apps to the client's Kong host (if serverless egress is restricted); a secret
scope for the gateway key (only if scope creation is restricted). No admin: MLflow experiment in the
user's folder, `CAN_USE` on the app for viewers, serverless notebooks (optional: setup also runs
from a laptop CLI).

The access check (`platform/access_check.py`) reports each line as on / SKIPPED (backup active) /
MISSING (base layer only) and notebook 00 prints the reason next to every request.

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
parallel unless "after" says otherwise. Backups for services expected to be granted at once (Unity
Catalog, Vector Search) are phase 3.

| # | Item | Owner | Size | After | Done when |
|---|---|---|---|---|---|
| **Phase 0 — de-risk and ask** |||||
| S1 | Spike: Databricks App → ngrok → local Kong (one call, key + header) on our dev workspace | TL | S | – | answer recorded in the ledger; fallback chosen if blocked |
| S2 | Spike: MLflow on Databricks without UC (experiment runs, traces, evaluate; registry unavailable) | SDE3 | S | – | what works and what does not, recorded |
| S3 | Send the three requests to the client; record each answer (granted / refused / pending) and the client Kong URL | Lead | S | – | answers in the ledger; layers to build confirmed |
| **Phase 1** |||||
| A1 | Grouped left panel, collapsed rail, route redirects, Developer guide in footer, Admin group | Lead | M | – | panel matches "Target left panel"; old links work; demo docs updated · **done (#18)** |
| A2 | Datasets and Use cases as their own pages (moved out of Evaluations) | Lead | S | A1 | same features, new places · **done in A1 (#18)** |
| A3 | Review & publish queue page | Lead | M | A1 | lists pending versions across prompts with evidence; opens the version review · **done (#19)** |
| B1 | Kong on every profile (Unity Gateway path removed); `system.ai` models as optional Kong upstreams; request tags as Kong headers; key from a secret scope | TL | M | S1 | `databricks` profile calls Kong; tests offline |
| B2 | `scripts/tunnel.py up/down` (ngrok + traffic policy), docs | TL | S | S1 | demo route documented and repeatable |
| B3 | UsageSource `kong_log` + `platform usage collect` / `usage push`; system table shown alongside when readable | Lead (from the TL) | M | – | Kong calls appear in `gateway_usage` locally and after a push; idempotent |
| C1 | `config/workspace.yaml` (D-7) incl. the active implementation per service; profiles, model catalog and bundle read from it | SDE3 | M | B1 | no workspace-specific value outside the file · **done (#25); gateway base URL and model routes of the databricks profile follow B1** |
| **Phase 2** |||||
| A4 | Home page | Lead | M | A1 | counts link to their pages · **done (#20)**; per persona with charts for admins since X-32 |
| A5 | Agents catalogue; Models page; AI Gateway page (shows the active implementation per service) | Lead | M | A1, B1, C1 | read-only pages from config + gateway status · **done (#21) from today's config; the per-service active implementation follows B1/C1** |
| A6 | Observability with Usage & cost and Traces tabs | Lead | S | A1 | traces listed from the experiment or UC · **done (#22): Traces is a third tab next to Overview and Model drill-down** |
| B7a | Vector Search index with Kong embeddings (self-managed vectors) | TL | S | B1 | copilot guidance answers with quotes, no Databricks model |
| C2 | `platform doctor`: code scan, environment scan, report + suggested file; notebook 00 step 0a | SDE3 | M | C1 | a wrong host or model name is reported with file:line and the replacement · **done (#25)**; also shown in the app: **Doctor** page in the Admin group (`GET /api/platform/doctor`, `POST /api/platform/doctor/run`; checks run as the account the app is signed in with) |
| B10 | Access check for the three requests (on / SKIPPED / MISSING), notebook 00 per-service switch, app grants for both paths | SDE3 | M | C1 | a workspace with any subset of grants sets up; the report names the active path per service |
| **Phase 3 — backups** |||||
| B4 | Platform store on Lakebase (`dialect: postgres`, OAuth token) | SDE3 | M | S2 | migrations to head on Lakebase; app reads its tables there |
| B5 | PromptRegistry on our store (new revision), experiment traces, seed pack imports there | SDE3 | L | B4 | Prompt Registry, review and publish work without UC |
| B6 | DatasetStore on our store (records + snapshots) | SDE3 | M | B4 | Datasets and evaluations work without UC |
| B7 | VectorIndex on pgvector | TL | M | B4 | same answers as Vector Search on the golden questions |
| B8 | App-served MCP tools; `tool_provider: mcp_servers` | TL | M | B7 | copilot works with no managed MCP |
| D1 | Docs and rules: CLAUDE.md (Kong-only, layers), ADR-025+, portability map 2.0.0, runbook, metrics | Lead | S | B10 | docs match the code |
| E1 | Zip v3 and a run on the client workspace | Lead + all | S | phase 2 (+ the backups for refused services) | setup completes; findings fixed |
| B9 | (stretch) own text-to-SQL tool for portfolio questions | TL | M | B8 | read-only, allow-listed, row-limited; evaluated |

## KPIs (added to `docs/metrics.md` by the items that build them)

- **Setup time to first answer** (minutes from unzip to the copilot answering on a fresh workspace;
  target < 60).
- **Manual fixes during setup** (edits outside `config/workspace.yaml`; target 0).
- **Showcase coverage** (Databricks services running on their primary path ÷ services requested; reported by the access check).
- **Admin requests per setup** (target: the three requests, sent once).
- **Gateway usage coverage** (calls in `gateway_usage` ÷ calls the app recorded; target ≥ 99 %).
- **Navigation:** clicks from Home to an open review (target ≤ 2).
