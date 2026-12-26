# Spec: Nebula on Databricks is slow with little data (PF)

**Status:** planned 2026-12-20 (product owner: the Lead), all items P0. Source: a read-only performance review of
the app on the client's Databricks workspace (2026-12-18, release v6), checked against `dev` on 2026-12-20: every
mechanism below is still in the code. **Part B** (harness, listing pages on Postgres, PF10 to PF18) was planned on 2026-12-25 and
stands below part A. Items, owners and order are under *Work items*; their rows are on the Work
board (`docs/ledger/board.md`). Shared numbers claimed here: **ADR-046** (PF1), **ADR-047** and **revision 0036**
(PF8, if built; built as ops revision `ops_0004`, see the PF8 status), coupling map **1.23.0** (PF7) and **1.45.0** (PF8, 1.24.0 was passed).

**Database (decided 2026-12-20):** Postgres is the platform's relational database, with **pgvector** (embeddings, semantic cache) and **PgQueuer** (background jobs). In the POC phase it runs on **Databricks Lakebase**; once the dev environment is ready it runs on **Amazon RDS for PostgreSQL**, as the target architecture (AWS + Databricks + Kong) says. Locally: `local-postgres`.

## What the review found

Interactive pages are slow although the workspace holds almost no data. The time goes into **synchronous SQL
warehouse round trips on every request**, not into data volume or compute:

| # | Finding | Where (on `dev`) |
|---|---|---|
| F1 | Every request with a session cookie resolves the session through about five warehouse reads (session, principal, bindings, organizations, an organization count nobody uses) before the route runs; the permission check, `/api/me` and prompt scope read the bindings again. An idle evaluation poll costs at least seven reads. | `api/auth.py` (middleware), `access/signin.py` (`list_orgs` count), `access/authorizer.py`, `api/org_scope.py`, `access/sharing.py` |
| F2 | The evaluation-jobs provider wraps the whole app and polls every 20 s while idle (2 s with a job), with no hidden-tab pause, no in-flight guard and no backoff: 140 of 150 logged API calls in 46 minutes. | `web/src/components/EvalJobs.tsx`, `App.tsx` |
| F3 | Session activity and audit writes go through the same writer that clears the whole feature-query cache, so normal use evicts dashboard and usage results and the next page read is cold. | `access/runtime.py` (store built on `services.platform_sql()`), `api/services.py` (`_execute`) |
| F4 | Start-up waits for the access load, then the shell and Home start their own loaders (up to 13 requests on Home, the model list twice), some before feature flags are known; `/api/health` refreshes configuration. | `web/src/components/Access.tsx`, `App.tsx`, `Home.tsx`, `api/app.py` (`/api/health`) |
| F5 | The People endpoint repeats management checks; "has an active org admin" loads principals one by one. | `api/access_people.py`, `access/admin.py` (`has_active_org_admin`) |
| F6 | One 1.26 MB JavaScript bundle, every page imported eagerly. | `web/src/App.tsx`, `web/dist/assets` |
| F7 | The conversation store falls back to SQLite silently when Lakebase is not reachable (`PGHOST` missing at the last check). | `sessions/factory.py` |

Individual warehouse statements in the review's sample took 46 ms to 3.7 s. They are context, not endpoint
timings: no per-request timings or app service-principal SQL history were available. Measuring comes first.

## Decisions

| # | Decision | Why |
|---|---|---|
| PD-1 | **Measure first, on every item.** Each item reports statements per request, SQL wall time and route latency before and after (PF0's tools), for the same scenarios. Success is never claimed from `RUNNING` or HTTP 200. | The review could not attribute seconds to causes. |
| PD-2 | **Access stays exactly as strict.** A revoked session or suspended person is refused on the next request; a role change shows on the next request; organization isolation unchanged. Reuse happens **within one request** only; no cross-request permission cache, no TTL on bindings, no bypass of identity or permission checks for data routes (a reviewed allow-list of static files may skip session resolution). | Speed must not cost access control (ADR-028). |
| PD-3 | **No bigger compute first.** No warehouse resize, more clusters, longer auto-stop or extra app workers until PF0 shows saturation or queueing; caches and evaluation jobs are process-local, so more workers need their own design. | The review found repeated work, not saturation; polling also keeps the warehouse from idling. |
| PD-4 | **Targets** (agreed with the Lead; measured with PF0 on the client's workspace in PF9): warm core API routes p95 ≤ 1 s; warm Home shell usable ≤ 2 s (optional cards later); warm People page p95 ≤ 2 s; no overlapping polls and no hidden-tab polling; an active evaluation shows progress within 2-5 s; a session touch alone never evicts analytical page results. | From the review's acceptance plan. |
| PD-5 | **PF8 was gated; the gate is met (2026-12-23).** The access store moves to Lakebase only if PF0-PF5 together still miss PD-4 on the client's workspace (PF9's interim numbers). The Lead's measurements of 2026-12-23 (log entry *X-107 to X-113 planned*) show the time is round trips to the warehouse, so PF8 started with ADR-047. | It is the largest change; the cheaper fixes were tried first. |
| PD-6 | **Order.** X-17 (formatting) merges before any PF branch starts; then PF0 first (measurement), PF1 and PF3 on the backend, PF2 → PF4 → PF6 on the front end (same files, one after the other), PF5 after PF1. | Avoids conflicts and gives every item a baseline. |
| PD-7 | **Logs stay clean.** Timing lines carry route template, request ID, status, durations and counts; never tokens, cookies, SQL literals, e-mails or prompt text. | CLAUDE.md logging rules. |

## Work items

All **P0**. Sizes: S ≤ 1 day, M 2-3 days, L about a week.

| Item | What | Owner | Size | After |
|---|---|---|---|---|
| PF0 | Measure: per-request timing, SQL count and time, cache hits; `scripts/perf_probe.py` | TL | S-M | X-17 |
| PF1 | One access context per request (ADR-046) | TL | M | PF0 |
| PF2 | Polling under control | SDE3 | S-M | X-17 |
| PF3 | Cache invalidated by domain, fewer session writes | TL | M | PF0 |
| PF4 | Lighter start: bootstrap, shared models, flags first, deferred cards, cheap liveness | SDE3 | M | PF2 |
| PF5 | People page: reuse within the request, joined active-admin query | SDE3 | S-M | PF1 |
| PF6 | Smaller first load: lazy pages, compression and cache headers, bundle budget | SDE3 | M | PF4 |
| PF7 | Lakebase conversation store verified and fixed | Lead | S-M | the Lead's OK on Databricks |
| PF8 | Access store on Lakebase (ADR-047), only if PD-5 says so | TL | L | PF9 interim numbers |
| PF9 | Benchmark on the client's workspace: now the *before* report of part B (*after*: PF18) | Lead | S | see part B |

### PF0: measure

**Status (2026-12-21, #179): built locally** (`api/request_timing.py`, `scripts/perf_probe.py`, runbook section *Measure the app*); the local baseline is in the Progress log. Not run on the client's workspace: that is PF9.

**Builds:** a middleware timing layer: per request the route template, status, total duration, time resolving
access, SQL statements and their wall time (counted in `Services` query/execute and the access store), feature-cache
hits, misses and evictions; one structured log line `request_timing` and a `Server-Timing` response header (both
without identities, PD-7). A switch to turn it off. `scripts/perf_probe.py <app-url> --cookie-file <path>`: runs the
scenarios of PD-4 (bootstrap, Home, People, Organizations, prompt list, idle `/api/evals/jobs`) N times, warm and
cold, and prints p50/p95 per route plus statements per request from the header; read-only, never prints the cookie.
`docs/deployment-runbook.md`: how the client's Databricks administrator exports the app service principal's
`system.query.history` (the query and the grant it needs). **Tests:** counts are right for a route with a known
number of statements; no token, cookie or literal in the log line; the probe parses headers and reports percentiles.
**Done when:** the baseline for every scenario exists locally (`local-postgres`, enforce) and the probe runs against
any app URL.

### PF1: one access context per request

**Status (2026-12-21, #184): built locally** (ADR-046: `AccessStore.resolve_session`, `access/request_scope.py`, the `/assets/` allow-list). An idle `/api/evals/jobs` poll asks the store once (from five locally); numbers per route are in the Progress log. Not run on the client's workspace: that is PF9.

**Builds:** ADR-046. The middleware resolves the session once into a request-scoped context (session, principal,
effective bindings, the person's organizations) and the authorizer, `/api/me`, `org_scope` and prompt scope read
from it instead of the store; session, principal and bindings read with as few statements as the dialect allows
(a join where possible); the unused organization count goes (`list_orgs` without the count for this caller). Every
check of validity, expiry, suspension and revocation stays. A static-file allow-list skips session resolution
(reviewed list, data routes never). **Tests:** statements per request for `/api/evals/jobs`, `/api/me` and a prompt
list capped (a counting store); all access tests unchanged and green; a revoked session and a suspended person are
refused on the very next request; a role granted shows on the next request. **Done when:** an idle evaluation poll
needs at most two statements (from at least seven) and the access tests pass on local Postgres.

### PF2: polling under control

**Status:** built 2026-12-21 (#182, in review).

**Builds:** the jobs provider polls only while a job it knows of is running or the Evaluations page is open; nothing
in hidden tabs (resume on `visibilitychange`); the next poll is scheduled after the previous one finishes, never two
at once; on failure a bounded backoff and, after repeated failures, a catalogued notice instead of silence; a manual
refresh stays. The other timer in `EvalJobs.tsx` (2.5 s) follows the same rules. **Tests:** UI unit tests for idle
(no calls), hidden tab (no calls), active job (2-5 s), slow response (no overlap), failures (backoff, notice).
**Done when:** five idle minutes make no `/api/evals/jobs` calls outside the Evaluations page, and a started
evaluation still shows progress within 2-5 s.

### PF3: cache invalidated by domain

**Status (2026-12-21, #185): built locally** (`api/query_cache.py`: domains of tables; `AppServices.access_sql`, the access store's own writer; one session touch per interval in `SignInService`; counters in `GET /api/cache`, `cache_evict_reasons` in the `request_timing` line). Not run on the client's workspace: that is PF9.

**Builds:** the access store gets its own writer that does not touch the feature cache; feature writes clear only the
cache domains they change (named domains, e.g. prompts, datasets, evaluations, usage); session activity is written
at most once per interval per session with the idle-expiry rule unchanged (concurrent requests do not each write);
cache counters (hits, misses, evictions with reason) reported by PF0. **Tests:** a session touch and an audit write
leave a cached dashboard read in place; a prompt write clears prompt reads only; idle expiry still ends a session on
time; a suspension still ends sessions at once. **Done when:** a warm page stays warm through normal signed-in use.

### PF4: lighter start

**Status (2026-12-22, #188): built locally** (`GET /api/bootstrap`; `/api/health` as liveness and `/api/health/deep`
for the full check; `src/lib/shared.ts` + `useModels`, `src/lib/homeLoads.ts`, `src/lib/abortScope.ts`). Locally the
shell waits for one call instead of two, the model list is fetched once, leaving Home aborts its card calls; numbers
are in the Progress log. Not run on the client's workspace: that is PF9.

**Builds:** one bootstrap call returns what the shell needs before anything else (identity and permissions, features,
sign-in providers); the model list is fetched once and shared; optional loaders start only after the features are
known and never for a switched-off feature; Home renders its shell at once and its cards load on their own,
cancelled on navigation, each with its own notice on failure; `/api/health` becomes a cheap liveness check, and the
configuration refresh moves to `/api/health/deep` (Doctor and setup use it). New routes in `ROUTES` and
`API_PREFIXES` as the rules say. **Tests:** Home makes no call for a switched-off feature; the model list is fetched
once per load; leaving Home cancels its card calls; liveness does no configuration work. **Done when:** Home's
shell shows after one round of calls and the cards follow.

### PF5: People page

**Status (2026-12-22, #191): built locally** (`AccessQueries.active_org_admin`: one joined existence read, once per
request; `AccessStore.people_page`: the total from the counts by status unless a search needs its count; `list_orgs`
keeps the organizations it read for the rest of the request). A People page takes 5 statements for an org admin or a
developer and 6 for a superadmin, with 0 or 10 inactive admins (from 6, 7 and 10); numbers are in the Progress log.
Not run on the client's workspace: that is PF9.

**Builds:** the People endpoint reads the organization, the actor's bindings and the active-admin status once per
request (from PF1's context where it applies); `has_active_org_admin` becomes one joined existence query (named
query, every dialect); compatible counts in one statement where filtering and paging stay the same. **Tests:**
statements per People request capped; last-admin protection, visibility, paging and filters unchanged on local
Postgres. **Done when:** a People page with ten rows needs a fixed, small number of statements, whatever the number
of admins.

### PF6: smaller first load

**Status (2026-12-22, #197): done locally.** Every page but Home loads its code when first opened (`lazyPage()` in
`components/LazyPage.tsx`, a loading state, one retry and a "could not be loaded" notice with a reload); the
administrators' Home charts load only for them (`HomeCharts.tsx`), so the chart library is out of everybody's first
load. The built UI is served by `api/app.py` (there is no `serve.py`): `/assets` sends the brotli or gzip copy written by
`npm run build` (`api/static_assets.py`), cached for a year as `immutable`; `index.html` stays `no-cache`. The build fails
above the budget in `bundle-budget.json` (half of the 2026-12-20 bundle). Locally a cold first load transfers 78 KB of
JavaScript for a developer and 175 KB for an org admin, from 1,285 KB; numbers are in the Progress log. `npm run a11y`: no findings on 25 pages. Not run on
the client's workspace: that is PF9.

**Builds:** heavier pages (studio, evaluations, observability, access admin, prompt registry) load when first opened,
with a loading state; `serve.py` sends compressed assets with long-lived cache headers for hashed files and
revalidation for `index.html`; a CI check fails when the initial JavaScript exceeds a budget agreed in the item
(start: half of today's 1.26 MB). Brand and a11y rules apply to the loading states. **Tests:** the budget check; the
headers; every page still opens (the existing UI tests and `npm run a11y`). **Done when:** the cold first load
transfers less than half of today's JavaScript.

### PF7: Lakebase conversation store

**Status:** built (#207): host found from the project, store reported in health and the Doctor; proven against Lakebase from a laptop; the app restart on a workspace is checked at the client's deploy (runbook A7).

**Builds:** health and the Doctor page report the effective conversation store (Lakebase, Postgres or the SQLite
fallback, with the reason); the app's Lakebase resource and environment mapping fixed where `PGHOST` was missing;
setup and `docs/deployment-runbook.md` say how to check it. **Tests:** the fallback is reported, never silent.
**Done when:** on a Databricks workspace (with the Lead's OK) conversations survive a controlled app restart.

### PF8: access store on Lakebase (gated, PD-5)

**Status (2026-12-25, #281): built locally** (ADR-047; `platform/alembic_ops/versions/ops_0004_access_tables.py`, `platform/access_sql.py`, `platform/access_move.py`, `access.store` in the profiles, `lighthouse access store move`, seed pack follows). Run on the local stack with `LIGHTHOUSE_ACCESS_STORE=ops`: sign-in, logout, people, organizations, shares, a suspended person refused on the next request, the audit. **Not run on Databricks or Lakebase** (needs the Lead's OK) and no before and after numbers yet: that is PF9.

**Builds:** ADR-047 first. Seven access tables (sessions, identities, principals, bindings, organizations, group mappings,
audit) on the operational Postgres (Lakebase) in the operational chain (`ops_0004`; this replaces the spec's first
wording "same revision chain, revision 0036", see ADR-047), chosen in the profile (`access.store: platform | ops`);
`org_resource` and `resource_share` stay in the platform store; analytical data stays in Unity Catalog; a data move for
existing workspaces (`lighthouse access store move`); portability map 1.45.0. **Tests:** the whole access contract on
Postgres (platform and operational store), the move keeps every row, the seed pack follows. **Done when:** PF9 shows the
access part of a request in milliseconds.

### PF9: the *before* report on the client's workspace

**Builds:** nothing in code. A hand-over zip with PF10 and PF11; with the Lead's OK, on the client's workspace: restart the app, run the
harness for the first call, then warm with one and five users, with Copilot or by hand; bring back the report as a screenshot of page 1
and the text of the rest. The baseline goes into `docs/metrics.md`, without anything that names the client. Each flow that misses PD-4 and is
not covered by part B gets a board row (the first call of 7.59 s among them). The administrator's query history is no longer
needed: the harness has the calls. The first measurements (2026-12-23) already decided PF8 (PD-5).

**Tests:** every flow is in the report and it passes PD-14.

**Done when:** the baseline of every flow is recorded and its main cause is named, or *not clear* with what is missing.

## KPIs (added by the items)

| Name | Definition | Unit | Collection point | Target | Item |
|---|---|---|---|---|---|
| Statements per request | SQL statements one request runs, by route template | count, p50/p95 | PF0 `request_timing` | idle job poll ≤ 2 | PF0, PF1 |
| Route latency | Server time per route template, warm | ms, p50/p95 | PF0 `request_timing`, `perf_probe.py` | core routes p95 ≤ 1 s | PF0, PF9 |
| Idle API calls | API calls from one idle visible tab outside Evaluations, per 5 minutes | count | browser / access log | 0 | PF2 |
| Feature-cache hit rate | Hits divided by reads of the feature cache, and evictions by reason | % | PF0 counters | rising after PF3; no `session_touch` evictions | PF3 |
| Home shell time | From authenticated navigation to the Home shell usable, warm | s | `perf_probe.py` / browser trace | ≤ 2 s | PF4, PF9 |
| Initial JavaScript | Compressed bytes of the first load | KB | build output, CI budget | half of 2026-12-20 | PF6 |
| Effective conversation store | Store the app runs with, and fallbacks | label, count | health, Doctor | Lakebase, no fallback | PF7 |

---

# Part B: measured on the client's workspace, and every listing page read from Postgres

**Status:** planned 2026-12-25 (product owner: the Lead). Part A made the pages faster; on the client's workspace they are better
and still slow. Part B measures where the time goes there, and takes the listing pages off MLflow and the SQL warehouse. Shared
numbers claimed here: **ADR-063**, ops revisions **ops_0005** (PF12), **ops_0006** (PF14), **ops_0007** (PF16), **ops_0008**
(PF17), coupling map **1.46.0** (PF12), **1.47.0** (PF14), **1.48.0** (PF16), **1.49.0** (PF17). No platform revision.

## What release v11 showed

- Medians of five calls one after the other, v10 → v11: prompt list 0.84 → 0.65 s, scorers 1.55 → 0.98 s, golden datasets
  1.37 → 0.92 s. The first prompt list call after the deploy took **7.59 s**; its cause is not known.
- The upgrade kept the old app settings, so jobs ran in memory until the operational store was switched on by hand (X-142).
- Nothing can be exported from that environment. Evidence comes back as a screenshot or an e-mailed text, so a tool has to write
  a report that a person can send as it is (PF11).

## What each listing page calls today

Read in the code on 2026-12-25; not measured.

| Page | Outside calls |
|---|---|
| Prompt Registry, Playground choices | MLflow: the list of names, then at least two calls per prompt (its versions, its aliases), more where the search leaves a version incomplete. Kept 5 minutes in the process, so slow again after a restart. Per owner one read of the person (`prompt_routes.py` `_creators`) |
| Review & publish, Home | The same prompt reads, and one warehouse query per prompt with a version waiting (`PromptService.review_queue`) |
| Agents | One MLflow call per agent for its published version, not cached (`agents_view` with `champion`) |
| Use cases | The prompt list, the MLflow experiments (one search), and warehouse queries for datasets, latest runs and use cases |
| Golden Datasets, Scorers, Create prompt | All of `use_cases()`, so the whole prompt list too, then their own warehouse queries; Golden Datasets lists its datasets twice |
| Configurations (options) | Versions per prompt, and versions and organization per dataset |
| Evaluations, Models, Agent Marketplace | No call per row; the time is warehouse queries |
| People, Organizations | One page per query (PF5); on Postgres with PF8 |
| Traces | One MLflow search; stays live, because traces hold prompt and answer text |

## Decisions of part B

| # | Decision | Why |
|---|---|---|
| PD-8 | **A listing page reads Postgres only** (ADR-063): no MLflow and no warehouse call, and a fixed number of queries however many rows there are. Filters, organization and sharing apply in the query, before paging. Opening one thing is one API call that brings the whole object. Exceptions, named in the test: Traces, usage and cost pages, the Models page (PD-12). | Calls per row are what makes a page slow with little data, and the cache hides it only until the next restart. |
| PD-9 | **MLflow stays the source of truth for prompts and experiments.** Our tables are an index for drawing pages. Agents, evaluation, approval, publishing and retiring read MLflow and fail closed, as today. | A page may be a few minutes old; a decision may not. |
| PD-10 | **No prompt text in the index.** The text comes live from MLflow when a prompt is opened. | One source, and no sensitive text copied. |
| PD-11 | **A change made in Nebula shows at once; a change made directly in MLflow within about 5 minutes,** with *Refresh* on the page and the time of the last check. | MLflow does not tell us about changes. |
| PD-12 | **What is already our own table moves; it is not copied.** Usage, cost and call logs stay on the warehouse, and so do `model_catalog`, `model_alias` and `model_price`, which the cost views join. | Two copies can differ. The cost views run where the call logs are. |
| PD-13 | **A move is a copy, a comparison row by row, then a setting per group of tables.** The copy refuses to run for a group that is already switched. Switching back loses what was written since, and the command says so. | Review of PF8 (#281): a second copy could give back access that was removed, and equal counts hid missing rows. |
| PD-14 | **The harness reads; it changes nothing but the timing switch,** and starts no model call unless asked. Its report holds no person, address, host, cookie, ID, SQL or prompt text. | It runs on a client's workspace and its report leaves it. |

**Assumed, confirmed by the merge of this plan:** the permission `doctor.run` for the timing routes; one setting with the
switched groups (PF14); a daily one-way reporting copy of evaluation results to the warehouse (PF16).

## Work items of part B

| # | What | Owner | Size | After |
|---|---|---|---|---|
| PF10 | The server says where a request's time went, step by step | TL | M | – |
| PF11 | Performance harness: one command, one report | DevOps | M | PF10 |
| PF9 | The *before* report on the client's workspace | Lead | S | PF11 |
| X-142 | An upgrade and the Doctor say when jobs are only in memory | DevOps | S | – |
| PF12 | Index of prompts and experiments in Postgres | TL | L | PF8 |
| PF14 | Ownership, sharing and use cases move to Postgres | TL | M | PF8, PF12 |
| PF13 | Prompt pages read the index | SDE3 | M | PF12, PF14 |
| PF16 | Datasets, scorers, configurations and evaluation results move to Postgres | TL | L | PF14 |
| PF17 | Agents and the model register move to Postgres | TL | M | PF14 |
| PF15 | Use case pages load only what they show | SDE3 | M | PF13, PF16 |
| PF18 | The *after* report on the client's workspace | Lead | S | PF9, PF15, PF17 |

X-141 (a person's name survives sign-in) comes from the same visit; it is in `docs/spec-sign-in.md`.

**Files:** PF12 and PF14 are one after the other because both add to the operational chain and its settings. PF13 and PF16 can run
side by side: PF13 works in `prompt_service.py` and the prompt, review and agent routes, PF16 in `queries.py` and the dataset, scorer
and evaluation services. PF15 comes last because it changes `use_case_service.py`, which both use.

**Rollout and way back:** every part is off until its setting or its first full check says otherwise, so a release can be deployed
before anything is switched. After the *before* report the Lead may change the order of PF16 and PF17.

### PF10: where a request's time went

**Builds:** `Server-Timing` also carries what PF0's log line already has (`connect`, `mlflow`, `lakebase`, `gateway`, each with its
number of calls), the time left over (`app`: total minus the outside calls, overlapping calls counted once) and the request's trace
ID. **Step by step**, only while switched on: per request the spans that `telemetry.span` already makes, in order, with kind, name
(operation and table, never SQL text), start and duration. Kept in memory, the newest 200 requests with at most 300 steps each, and
the number left out is said. Routes, all with `doctor.run`: `GET /api/platform/timing` (on or off, until when, when the app started,
the requests kept), `GET /api/platform/timing/{trace_id}`, `POST /api/platform/timing` (minutes, 1 to 60, default 15) and
`DELETE /api/platform/timing`. It switches itself off. Calls made in threads of a request belong to it. Several app processes:
the answer names its process, so the harness can say when steps are missing.

**Tests:** a request with a known set of calls gives those steps in order; parallel calls do not make `app` negative; off costs no
memory and keeps nothing; it ends by itself (a clock given to the service, no waiting); no SQL text, address, person or prompt in any
answer; the limits; a person without `doctor.run` is refused.

**Done when:** on the local stack the prompt list shows its MLflow calls one by one, and the steps and `app` add up to the total.

### PF11: performance harness

**Builds:** `scripts/perf_report.py <app-address> --cookie-file <file> --out <folder>`, built on `perf_probe.py` (its cookie rules
stay: sent only to the named app, never printed).

- **Flows** in one file, each the calls a page makes, in the groups the page makes them in: first open, Home, Prompt Registry, open a
  prompt, Scorers, Golden Datasets, Evaluations, Review, People, Models, Agents, Use cases. Recorded from the browser on the local
  stack; a test fails when a route no longer exists.
- **Runs:** the first call, then `--runs` warm ones (default 10), then five users at once. The report says how long the app had
  been running, so a first call is only called cold when it was. For a cold run the person restarts the app first.
- **Report**, written by the harness as `report.md`, `report.html` (one file, nothing loaded from outside) and `numbers.json`.
  **Page 1 fits one screenshot at 1440 × 900:** version, slowest flows, target of PD-4 met or not, main cause of each. Then per
  flow a timeline by kind of call, calls repeated within a request, calls that grow with the number of rows, the slowest steps.
- **Each finding has a verdict from fixed rules:** *fix in code* (the same or a similar call repeated, or most time in `app`),
  *move the data* (a warehouse or MLflow call on a list), *platform limit* (one simple call or a connection that is slow by itself)
  or *not clear*. The rule and its numbers stand next to the verdict.
- `--compare <numbers.json>` shows before and after. `--with-model-call` adds one chat turn; off by default.
- **Before writing** the report is checked for what PD-14 forbids; a finding stops it.
- Client kit: a skill `measure-performance` in `handover/copilot/.github/skills/` that tells Copilot how to get the cookie file, run
  the harness, check that no flow is missing and explain the report from its numbers only; the runbook's *Measure the app*.

**Tests:** against a fake app with known times: each verdict, a missing header, a failed call shown as failed and not as fast, a
redirect to a sign-in page; a planted address, host and ID stop the report; only GET requests besides the timing switch, which is
switched off again after an error; kit and hand-over scan pass.

**Done when:** on the local stack one command gives a report whose first page fits one screenshot and names the calls per prompt as
the cause of a slow prompt list.

### X-142: jobs only in memory are said

**Builds:** an upgrade step in `docs/deployment-runbook.md`, notebook 00 and the Copilot guide: compare the deployed app's settings with
the release's and add the new ones, with `LIGHTHOUSE_OPS_STORE` as the example; a warning in the Doctor when the profile could use
the operational store and jobs run in memory (what that means: a restart loses them), with the next step; the deep health answer
already names the queue in use. A check of a job that is running while the app restarts.

**Tests:** the Doctor warns with the queue in memory on a Databricks profile and is quiet with PgQueuer and on a local profile without
one; on the local Postgres a worker that dies during a job leaves it to the next worker, or the job ends as failed with a
notice, as its kind says; nothing stays *running* for ever.

**Done when:** an upgrade that keeps old settings shows the warning on the Doctor page.

### PF12: index of prompts and experiments

**Status (2026-12-26, #285): built locally** (ADR-063; `prompt_index/` with the shared row functions, `PostgresPromptIndex`, `PromptIndexer`, `changes.changing`; ops revision `ops_0005`; schedule and job `prompts.index_check`; `platform/ops_sql.py`). Tested on local Postgres and the test session's MLflow. **Not built:** reading only the prompts MLflow reports as changed (the local server reports no last-updated time and Unity Catalog's behaviour is unknown, so every due prompt is read); no page reads the index yet (PF13). Not run on a workspace.

**Builds:** ADR-063 (PD-8 to PD-13). Ops revision **ops_0005** in `lighthouse_ops`, coupling map 1.46.0:

- `prompt_index`: name (key), short name, tags, created by, number of versions, latest and published version, updated, retired, when read.
- `prompt_version_index`: name and version (key), status, aliases, tags, change note, author, review, retired, variables, is chat, created.
- `experiment_index`: experiment ID (key), name, tags, updated, when read.
- `index_state`: per kind the last complete check, its result and error type; per prompt a mark *read again* with its time.

`PromptIndex` (a port with a Postgres implementation and one that does nothing) and `PromptIndexer`, which reads MLflow through
`MLflowPromptRegistry` and derives the same rows as `PromptService._versions`, from one shared function.

- **Writes:** every place that changes a prompt in MLflow goes through one helper: set the mark, write to MLflow, read that prompt
  again, clear the mark. Today that is `prompt_registry.py`, `approval.py`, `prompt_service.py`, `experiment_assets.py` and
  `seed_pack.py`; a test fails on a new caller outside the helper. When the index cannot be written the change itself still
  succeeds and the check repairs it.
- **Two readers at once:** a row is replaced only by one read later; a mark is cleared only by a read that started after it.
- **Check:** a schedule `prompts.index_check` every 5 minutes, and a job when a list is opened and the last check is older (an embedded
  worker sleeps with the app). It reads the names, then the versions, a few at a time, oldest first, with a limit per round; with
  many prompts a full check takes several rounds and the page says how old it is. Where MLflow tells when a prompt changed, only
  those are read.
- **A prompt leaves the index only after a complete listing without an error.** `PromptService.prompt_names` hides a failed listing;
  the check must not use it as it is, or a short MLflow failure would empty the page.
- **Before the first complete check, and without an operational store,** pages read MLflow as today.

**Tests:** on local Postgres and local MLflow: every kind of write shows at once; MLflow down during a check changes nothing; a failure
between the write and the reading leaves the mark, and the check repairs it; two changes at once end with the newer; a prompt
deleted in MLflow leaves after a complete check only; index and direct reading give the same rows for the seed pack; no prompt text
in any column; upgrade and downgrade.

**Done when:** after `setup_local.py` the index equals MLflow, and a prompt changed in the MLflow UI is right after the next check.

### PF13: prompt pages read the index

**Builds:** Prompt Registry, Review & publish, Home's prompt cards, Playground choices, Agents (published version) and the options of
Configurations read the index. `GET /api/prompts` takes `limit`, `offset`, search and the page's filters; the organization, shares and
roles are part of the query (PF14 has them in the same database). Owner names in one query. The Review page's latest run per
waiting version in one query, wherever the evaluation results are. A prompt marked *read again* is read live. Opening or editing a prompt: one API call
with everything the page shows, the text live from MLflow; when MLflow does not answer, the page shows what the index has and says
that the text is missing. The time of the last check and *Refresh* (`POST /api/prompts/refresh`, for people who may see prompts, at
most once a minute). `tests/test_listing_calls.py`: calls every list route with 3 and with 30 rows and fails when the number of
queries differs or MLflow or the warehouse is called; routes that wait for PF15 to PF17 stand in a list there with the item's name.

**Tests:** the same rows and buttons as before for an owner, a person it is shared with, an org admin, another organization and a
superadmin; paging after filters; nothing of another organization in the total; approval and publishing still read MLflow (index
deliberately wrong: the decision is right); `npm run a11y`.

**Done when:** the Prompt Registry makes no MLflow call with 10 and with 500 prompts, also right after a restart, and the local p95 is in the
description.

### PF14: ownership, sharing and use cases move

**Builds:** ops revision **ops_0006**, coupling map 1.47.0: `org_resource`, `resource_share` and `use_case` in `lighthouse_ops`, with their history.
The parts every move uses:

- the setting `records.ops_groups` (`LIGHTHOUSE_RECORDS_OPS`, comma list; default none) with the groups `ownership` (this item),
  `evaluations` (PF16) and `agents` (PF17), checked at start: a group needs the operational store and, for the later ones,
  `ownership`; app, jobs and worker get the same value from the bundle;
- `lighthouse records move --group <name> [--dry-run]` as in PD-13: the app is stopped, rows are compared by content, any
  difference is listed and ends with an error;
- one place that says in which store a table is, used by `PlatformQueries`, the writers and the query cache;
- the seed pack and `setup_local.py` follow the setting; connections for reads are in autocommit (one round trip per read).

**Tests:** the store contracts on both places; a move with a missing, a changed and an extra row; a second move after the switch is
refused; two people taking the same new name at once; sharing and organization tests unchanged with the group switched; the
bundle passes the setting to app, jobs and worker.

**Done when:** with the group switched on the local stack, a prompt is created, shared, opened by the other person and withdrawn, and the
warehouse tables are not read for it.

### PF16: datasets, scorers, configurations and evaluation results move

**Builds:** ops revision **ops_0007**, coupling map 1.48.0; group `evaluations`: `scorer`, `scorer_version`, `eval_config`,
`eval_dataset_change`, `eval_dataset_snapshot`, `eval_run`, `eval_case_result`, `release_decision`, `prompt_release`, with indexes for
the lists. **First step, written into this section:** every reader outside the app (notebooks, the observability dashboard,
`v_eval_trend`, jobs on Databricks, which need the operational store's grant). They keep working from a **reporting copy**: a
daily job adds new evaluation runs, results and decisions to the warehouse tables, one way only, and nothing in the app reads it.
Datasets kept as Unity Catalog evaluation datasets keep their records there; the list reads our own change log and no longer
the catalog's table list, and a dataset without a change log is shown after *Adopt* only.

**Tests:** the store contracts on both places; an evaluation job on local Postgres writes to the new place and shows in the list; the
reporting copy run twice adds nothing; a job without the grant fails with a notice, never half written; the dashboard queries on
the copy.

**Done when:** Evaluations, Scorers and Configurations open without a warehouse call, and an evaluation started from the app and one from the CLI
both show.

### PF17: agents and the model register move

**Builds:** ops revision **ops_0008**, coupling map 1.49.0; group `agents`: `agent`, `agent_version`, `agent_tool`, the gateway tables and
the model register with its decisions, assessments and upgrades. `model_catalog`, `model_alias` and `model_price` stay (PD-12); the
Models page shows them from what the app already holds in memory, and the item checks how that is read after a restart.
`kong_usage.py` joins `agent` to the call log: it reads the agents first and passes them in. Marketplace and Models pages are
paged in the database.

**Tests:** the store contracts on both places; usage per agent is the same before and after; register history and the council's decisions
are complete after the move; a model change shows at once.

**Done when:** Agents, Agent Marketplace and Models open without a warehouse call on a warm app.

### PF15: use case pages load only what they show

**Builds:** `use_cases()` is split: the evaluation specs (files, read once per process), and one query each for datasets, latest runs and
prompts, asked for only by the page that shows them. Use cases, Golden Datasets, Scorers and Create prompt stop calling
the whole list; Golden Datasets reads its list once; Configurations' options read all versions in one query. All paged in the
database with search and filters. The experiments come from the index.

**Tests:** `test_listing_calls.py` without a waiting route; the same rows as before for each page and role; a source that cannot be read
leaves the others on the page with its notice.

**Done when:** every list route passes the listing test, and each list meets PD-4 locally with 10 and with 500 rows, also right after a
restart.

### PF18: the *after* report

**Builds:** nothing in code. A hand-over zip with PF15 and PF17; on the client's workspace, with the client's administrator: apply the
migrations, move and switch the groups, run the harness with `--compare` and the numbers of PF9; the results in `docs/metrics.md`.

**Tests:** the report is complete and passes PD-14; the same flows and number of runs as before.

**Done when:** before and after stand next to each other against PD-4, and every flow that still misses it has a board row or a reason.

## KPIs of part B

| Name | Definition | Unit | Collection point | Target | Item |
|---|---|---|---|---|---|
| Outside calls per list | MLflow and warehouse calls one opening of a listing page makes | count | `test_listing_calls.py`, harness | 0 | PF13, PF15 |
| First list after a restart | Server time of the first prompt list after the app started | s | harness | ≤ 2 | PF9, PF18 |
| Index age | Time since the last complete check | min | `index_state` | ≤ 5 with up to 100 prompts | PF12 |
| Index differences | Prompts whose row differed from MLflow at a check without a mark | count | log line of the check | only changes made in MLflow | PF12 |

## Left out of part B

Drawing time in the browser; a full-text search in prompt texts; moving the call logs; Amazon RDS (a change of connection, ADR-047).
