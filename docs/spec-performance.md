# Spec: Nebula on Databricks is slow with little data (PF)

**Status:** planned 2026-12-20 (product owner: the Lead), all items P0. Source: a read-only performance review of
the app on the client's Databricks workspace (2026-12-18, release v6), checked against `dev` on 2026-12-20: every
mechanism below is still in the code. Items, owners and order are under *Work items*; their rows are on the Work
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
| PF9 | Before/after benchmark on the client's workspace | Lead | S | PF0 in a hand-over zip; again after PF1-PF6 |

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

### PF9: benchmark on the client's workspace

**Builds:** nothing in code. With the Lead's OK and the client's Databricks administrator: deploy a hand-over zip
with PF0; run `perf_probe.py` on the PD-4 scenarios (existing and new session, platform and organization user, idle
and active evaluation, visible and hidden tab, small and larger People page; one user, then five); collect the app
service principal's query history; record the baseline in `docs/metrics.md`. Repeat after PF1-PF6; the interim
numbers decide PF8 (PD-5). Remove cookies, tokens and identities before sharing anything. **Done when:** before and
after numbers for every scenario are published against PD-4.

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
