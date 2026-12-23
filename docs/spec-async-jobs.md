# Spec: Nobody waits: background jobs on a queue, a worker service, three modules (Q)

**Status:** planned 2026-12-20 (product owner: the Lead), all items **P0, owner Lead**. Items, order and shared
numbers are under *Work items*; rows on the Work board (`docs/ledger/board.md`). Shared numbers claimed here:
**ADR-048** (queue, operational store, worker), **ADR-049** (three modules and the split path), coupling map
**1.25.0** (Q1) and **1.26.0** (Q3), operational revision chain **ops-0001** (Q1).

**Database (decided 2026-12-20):** Postgres is the platform's relational database, with **pgvector** (embeddings, semantic cache) and **PgQueuer** (background jobs). In the POC phase it runs on **Databricks Lakebase**; once the dev environment is ready it runs on **Amazon RDS for PostgreSQL**, as the target architecture (AWS + Databricks + Kong) says. Locally: `local-postgres`.

## Goal

Whatever a person starts in Nebula that can take more than a moment (a Playground run, an evaluation, a studio
draft, a scorer trial, an import, a sync) **runs in the background**. The page answers at once ("Running: you can
keep working"), the person goes elsewhere, and later finds the result in one place (*Activity*) or where they started
it, with a notice when it finishes. Work survives an app restart and is done by a **worker service** that scales on
its own (more worker processes, its own compute), using **PgQueuer** on Postgres.

The platform becomes three modules in this repository, each deployable on its own: **API service**, **worker
service**, **web (UI) service**, plus the **core** library they share. Later each can move to its own repository
without losing the rules and context that Claude Code and GitHub Copilot work from.

## Today (2026-12-20, `dev`)

| What runs long | How it runs now | Lost on restart |
|---|---|---|
| Evaluations (`POST /api/evals/jobs`, configuration runs) | `api/jobs.py`: one in-memory queue, one at a time, a child process per run | yes (the MLflow run stays) |
| Playground run (`POST /api/playground/run`) | inside the request: the browser waits | the answer |
| Studio drafting (`.../studio/records`, `.../studio/scorers`), scorer trial and check, first test of a use case | inside the request | the draft |
| Dataset upload and preview, golden adopt, people file import, seed import | inside the request | partly |
| Doctor run, gateway check and sync, models sync, agent key and stop/resume sync | inside the request | – |
| Release decision recording, evaluation traces | a daemon thread per request (`api/registry.py`, `api/evaluations.py`) | yes |
| Usage collection, gateway check loop, usage flush, configuration refresh | daemon threads in every API process | – (but each API process runs its own) |
| Agent chat (`POST /api/chat`) | inside the request (streamed) | the turn in progress |

PgQueuer (checked 2026-12-20: 2.3.1, MIT, Python ≥ 3.11, PostgreSQL ≥ 14): entrypoints with a global
`concurrency_limit`, `priority`, `execute_after`, retries (`RetryRequested`, `DatabaseRetryEntrypointExecutor`),
cron schedules (`@pgq.schedule`), cancellation (`mark_job_as_cancelled`, `ctx.cancellation` in the handler; best
effort), heartbeat recovery of jobs whose worker died (`heartbeat_timeout`; the handler runs again, so handlers must
be idempotent), `FOR UPDATE SKIP LOCKED` across any number of workers, LISTEN/NOTIFY with polling as the fallback
(corrected by Q0: 2.3.1 has no `--listener-mode` switch; a worker always LISTENs and also polls every
`dequeue_timeout`, so without NOTIFY a job waits up to that interval), configurable table prefix and schema, `pgq
upgrade` (diffs and converges its own schema), Prometheus metrics, an in-memory driver for tests. Verified by Q0:
`enqueue(..., dedupe_key=...)` is native (a second enqueue raises `DuplicateJobError`, or returns `None` with
`on_conflict="skip"`). It holds only while the job is queued or picked (a partial unique index); QD-4's own index on
`job` also covers finished jobs, so Q2 keeps ours and may pass the key to PgQueuer as well.

## Decisions

| # | Decision | Why |
|---|---|---|
| QD-1 | **Every action that can exceed about one second is a job.** The route checks permission and input, writes the job and returns `202` with the job ID within one second; the work runs in the worker. Quick reads and quick writes stay synchronous. Agent chat stays streamed, but a turn continues in the worker when the person leaves (Q11). | The person is never blocked (the goal). |
| QD-2 | **An operational store on Postgres** holds the queue (PgQueuer tables, prefix `lh_`) and our `job` and `job_event` tables in one database: local `local-postgres`, Databricks **Lakebase** (POC phase), Amazon RDS for PostgreSQL (from the dev environment). It has its **own Alembic chain** (`platform/alembic_ops`, revisions `ops-0001`...) because it is Postgres-only; the platform chain stays one chain (ADR-048 amends the "one revision chain" rule for this store only). PgQueuer's own schema is applied by `pgq upgrade` from our migration step, never by hand. | Enqueue and the job row in one transaction; job status reads in milliseconds, not warehouse round trips; PF8 can later put the access store here too. |
| QD-3 | **Our tables are the product view; PgQueuer is the engine.** `job` (kind, payload version, org, principal, resource, status `queued/running/succeeded/failed/cancelled`, progress and message, attempts, error notice code, result reference or small result, timestamps, cancel requested) and `job_event` (progress lines, no prompt text). The UI and API read only these; PgQueuer stays behind a **`JobQueue` port** (portability map), with an in-memory adapter for tests. | ADR-021: no data feature built on one tool's internals; swap the engine without touching the UI. |
| QD-4 | **Handlers are idempotent and declare their policy** in one registry: payload model (versioned), concurrency limit, retries, timeout, whether they can be cancelled, result kind, a dedupe key (our own unique index: the same request twice returns the first job). | Heartbeat recovery re-runs a handler; double clicks must not double work. |
| QD-5 | **Access is checked twice.** At enqueue (the route's permission) and again in the worker before the work starts, as the person who asked (suspended, role removed, organization changed → the job fails with a catalogued notice). Exception: a kind that only completes an act already written and checked (an approval's evidence, `release.record`) sets `recheck=False` and runs as the system, so the record is never lost (Q10 review, 2026-12-21). A kind whose result says more than its status (the doctor's findings) names a `result_permission`: others who see the job see that it ran and how it ended, not its result. Jobs carry `org_id` and `principal_id`; a person sees their own jobs, roles with `job.view.all` their organization's; another organization's job is not found. Model calls in a job carry the usual usage tags through `tracked_run` with the job's person and organization. | ADR-028, ADR-013/015 stay true off the request path. |
| QD-6 | **Fair use.** At most N running jobs per person and M per organization per kind (settings); the rest wait in order, and the UI says how many are ahead. Global limits per kind are PgQueuer `concurrency_limit`s. | One person's batch must not starve everyone. |
| QD-7 | **Live updates without polling storms.** `/api/jobs/stream` (Server-Sent Events) fed by LISTEN/NOTIFY on the operational store; if that is unavailable (pooler, platform), completion-based polling of `/api/jobs` with backoff (PF2's rules). | Builds on PF2; cheap on Postgres. |
| QD-8 | **Where the worker runs** is a profile setting: `embedded` (inside the API process: single-app installs such as the client's today keep working), `service` locally (its own process / compose service), Databricks (a second app or a continuous job, chosen by the Q0 spike), AWS (its own ECS/EKS service, scaled on queue depth from the metrics). Same code in every mode. | Scales separately where the platform allows; never breaks a one-app setup. |
| QD-9 | **No Postgres, no queue, no failure.** Where the operational store is missing (capability check), the platform reports it `SKIPPED` and runs jobs in-process as today (embedded, in-memory), saying so on the Doctor page. | The Free-Edition rule: skip with a reason, never fail. |
| QD-10 | **Three modules now, three repositories later.** One repository with `packages/core` (`lighthouse_core`: domain, ports, adapters), `services/api` (FastAPI), `services/worker` (PgQueuer worker), `services/web` (React UI). Boundaries enforced in CI before anything moves: the web talks to the API only over HTTP (types generated from the OpenAPI schema), API and worker meet only through `lighthouse_core.jobs` contracts, the worker never imports the API. At the split, `core` is published as a versioned package from the API repository and the worker depends on it. | Split by moving folders, not by untangling code. |
| QD-11 | **Context travels with each module.** Every module folder has its own `CLAUDE.md` (Claude Code reads the nearest one), `AGENTS.md` (Copilot coding agent) and a path-scoped `.github/instructions/<module>.instructions.md` (`applyTo` the module's paths); the shared rules live in `docs/rules/` and are referenced, not copied. At the split each repository takes its module files, a copy of `docs/rules/`, the skills, and its own ledger (the board rows of its module, tagged by *Area*). | Claude Code and Copilot keep working the same way after the split. |

## Work items

All **P0, owner Lead**. Sizes: S ≤ 1 day, M 2-3 days, L about a week. The order respects the PF plan: Q5 builds on
PF2/PF4; Q13 (the physical move) waits until the PF and other Q items are merged, like X-17.

| Item | What | Size | After |
|---|---|---|---|
| Q0 | Spike: PgQueuer on local Postgres and on Lakebase; worker hosting on Databricks | S | – |
| Q1 | Operational store: `alembic_ops`, `job`/`job_event`, PgQueuer schema via `pgq upgrade`, setup and runbook | M | Q0 |
| Q2 | Core jobs module: registry, `JobQueue` port, `JobService`, permissions, notices | M | Q1, Q12 |
| Q3 | Worker service: `lighthouse_worker`, modes `embedded`/`service`/Databricks, health and metrics | M | Q2 |
| Q4 | Jobs API and live updates: list, detail, cancel with impact, SSE stream with polling fallback | M | Q2 |
| Q5 | Activity in the UI: header tray, Activity page, job detail, notices, `useJob` pattern | M | Q4, PF2, PF4 |
| Q6 | Evaluations on the queue (replaces `api/jobs.py`), traces as a follow-up job | M | Q3, Q5 |
| Q7 | Playground runs on the queue, results kept and reopenable | M | Q3, Q5 |
| Q8 | Studio drafting, scorer trial and check, first test on the queue | M | Q3, Q5 |
| Q9 | Datasets and imports on the queue (upload, preview, golden adopt, people file, seed import) | M | Q3, Q5 |
| Q10 | Platform operations as jobs and schedules (doctor, gateway and model syncs, release decision recording; usage collection and checks as worker schedules, no daemon threads in the API) | M | Q3 |
| Q11 | Chat turns continue in the worker when the person leaves | M | Q3, Q5 |
| Q12 | Module boundaries in CI, OpenAPI-typed web client, per-module context files, *Area* on the board | M | Q0 |
| Q13 | Physical layout: `packages/core`, `services/api`, `services/worker`, `services/web`; the split playbook | L | Q6-Q11, PF items merged |
| Q14 | Acceptance: nothing blocks, restart survival, worker scaling, before/after numbers | S | Q6-Q11 |

### Q0: spike

**Status (2026-12-21, #171): done.** Measured locally and on Lakebase (Free Edition, with the Lead's OK); answers in
ADR-048. Free Edition refused a second app, so the worker's hosting on enterprise Databricks moves to Q3.

**Answers, written into ADR-048:** PgQueuer 2.3.x installs and upgrades in schema `lighthouse_ops` with prefix
`lh_` on local Postgres and on Lakebase (`pgq upgrade --plan` then `pgq upgrade`); LISTEN/NOTIFY works on Lakebase
or polling is needed (a short `dequeue_timeout`); enqueue-to-start latency and throughput
for 1 and 3 workers; whether a picked job of a killed worker is re-run (heartbeat); how the worker runs on Databricks
(a second app with no UI, or a continuous job on its own cluster) and what Free Edition allows; the Lakebase
connection (OAuth token refresh) from a long-running worker. Nothing on the shared workspace without the Lead's OK
(the Lead owns the item). **Done when:** ADR-048 records each answer with the measurement.

### Q1: operational store

**Status (2026-12-21, #173): built.** Tested on local Postgres (upgrade, downgrade, upgrade again; `pgq upgrade` twice;
the job rules in the database); not yet run on Lakebase. The revision ID is `ops_0001`: Alembic reads `ops-0001` as a
relative step. The Databricks profiles keep `ops_store.kind: none` (SKIPPED) until Q3 wires the worker.

**Builds:** `platform/alembic_ops` (own chain, Postgres only, `ops_0001`): schema `lighthouse_ops`, tables `job`,
`job_event`, unique dedupe index; the step that runs `pgq upgrade` for PgQueuer's tables (prefix `lh_`) after our
revisions; profile `ops_store` (URL or Lakebase resource; none → QD-9); `setup_local.py` creates and migrates it and
checks it; notebook 00 step 1, notebook 02 and `docs/deployment-runbook.md` (*Apply pending migrations*);
`platform/access_check.py` line for the Lakebase database; `JobQueue` port and the operational store in
`docs/portability.md` (1.25.0). **Tests:** upgrade and downgrade of the ops chain on local Postgres; the PgQueuer
upgrade is idempotent; the capability check reports `SKIPPED` without a store.

### Q2: core jobs module

**Status (2026-12-21, #175): built.** `lighthouse_poc/jobs/` (import contract `api-and-worker-only-through-jobs`):
`JobKind` registry, `JobQueue` port (PgQueuer's synchronous enqueue on our transaction's connection; in-memory),
job store (Postgres, in-memory), `JobService`, `AuthorizerJobAccess`; profile section `jobs` (fair use); permissions
`job.view` (everyone; own jobs), `job.view.all` (org admin, auditor), `job.cancel` (org admin; `:own` for developer and
reviewer); notices `job_not_found`, `job_limit_reached`, `job_not_cancellable`, `job_payload_invalid`,
`job_access_changed`, `job_failed`, `job_cancelled`. Settled while building:
- **Dedupe:** keys are per organization; a queued, running or succeeded job answers the same request again, a failed
  or cancelled one gives its key up (asking again starts a new job). A kind with `dedupe_while_open` (Q6: evaluations,
  their traces, the gateway check) gives its key up when it succeeds too.
- **Fair use:** the running limits are applied by `admission()` when the worker picks a job (Q3); at enqueue only the
  waiting limit per person refuses.
- **Cancelling:** a queued job is cancelled in our row and the worker drops its queue entry when it picks it (Q3).
  Stopping a running job in the engine comes with the worker.
- **Status changes** apply only from the statuses they are allowed from (`progress` and `succeed` from running,
  `fail` and `cancel` from queued or running); a late call leaves a finished job as it is.
- No kind is registered yet: Q6-Q11 register theirs, so nothing in the app changes with Q2.

**Builds:** `lighthouse_poc/jobs/` (later `lighthouse_core.jobs`): `JobKind` registry (QD-4), `JobQueue` port with
the PgQueuer adapter and an in-memory adapter, `JobService` (enqueue in one transaction with the `job` row, dedupe,
fair-use limits QD-6, status, scoped list with server paging, cancel), permissions `job.view`, `job.view.all`,
`job.cancel` in `config/access/roles.yaml`, notices in `api/errors.py` (`job_access_changed`, `job_limit_reached`,
`job_failed`, `job_cancelled`), KPIs. **Tests:** enqueue is atomic; dedupe returns the first job; limits; another
organization's job is not found; a suspended person's queued job fails with its notice.

### Q3: worker service

**Status (2026-12-21, #177): built locally; the Databricks parts wait for the Lead's OK.** `src/lighthouse_worker`
(import contract `worker-never-imports-api`, module files `AGENTS.md`/`CLAUDE.md`/`worker.instructions.md`):
- **Runner:** `JobRunner` takes each job from either engine. Finished jobs are skipped. Access is checked again as the
  person who asked. `JobService.claim` checks fair use and starts the job in one step, under a lock per kind and
  organization (an advisory lock on Postgres), so two workers cannot both pass a limit. The handler then runs with
  progress, a cooperative cancel check and the organization's usage scope. Retries follow the kind; a failure gets a
  notice code, never the exception's text.
- **Engines:** PgQueuer, with one entrypoint per kind and a reconnect with a fresh credential, or the in-memory queue
  (QD-9).
- **Modes:** `python -m lighthouse_worker` runs the service with `/health` and `/metrics`. `main.build_embedded` runs
  the embedded mode, which stops polling after `worker.idle_stop` and wakes on the next enqueue. `pgq run
  lighthouse_worker.main:factory` runs it under PgQueuer's own runner.
- **Profile:** section `worker`. Handlers get a `JobContext` from `lighthouse_poc.jobs`.

Settled while building:
- **Usage tags:** the worker sets the job's organization and person as the usage scope (`org_scope`). Each handler
  keeps the `tracked_run` of its entry point, which the existing code already has. The worker cannot name an activity
  for every kind.
- **Cancelling a running job:** the handler sees the cancel at its next safe point (`ctx.raise_if_cancelled`), from our
  row's `cancel_requested`, checked every `worker.cancel_check`. This works with any engine. A thread cannot be
  stopped from outside.
- **Locally:** the worker runs as a host process (`python -m lighthouse_worker --profile local-postgres`), like the
  app, not as a compose service; `setup_local.py` reports it.
- **After the review of #177:**
  - A job never stays `running` because of the runner. A wrong return type fails it. A store error after the claim
    fails it, or retries the entry when the store cannot be reached.
  - Over `timeout_seconds`, the handler is asked to stop and the job fails with `job_timed_out`. It is never retried,
    so no second attempt runs beside a thread that is still stopping.
  - A job whose worker is lost after it has used its tries and one restart fails with `job_interrupted` and is not run
    again.
  - Async handlers report with `await ctx.aprogress(...)`.
  - `worker.idle_stop` is 0 or at least 60 s, and the in-memory engine counts waiting retries as busy.
  - `/health` and `/metrics` listen on `worker.health_host`, `127.0.0.1` by default.
  - A queued-jobs gauge to scale on: `lighthouse_worker_jobs_queued` (Q14).

Still open:
- **Wiring the API to the embedded worker:** this comes with Q6, the first job kind; until then no kind exists.
- **Databricks:** follow-up item Q3b, below.

### Q3b: worker on Databricks

**Status (2026-12-23, #183): done.** The hosting test (`scripts/worker_hosting_test.py`) ran the worker's self-test as a serverless job beside Lakebase on a Free Edition workspace (the Lead's, with the Lead's OK): 65 of 65 jobs, 10.2 jobs/s, NOTIFY delivered, wake-up p50 235 ms / p95 257 ms (from a laptop: 0.2 jobs/s). The client's enterprise workspace runs the same script with the next hand-over zip (PF9). Earlier status: built and measured on Lakebase from a laptop.
- **Profiles:** `databricks` and `databricks-serving` take the job store from the deploy (`LIGHTHOUSE_OPS_STORE`,
  `none` when unset) and `worker.mode: embedded` (`LIGHTHOUSE_WORKER_MODE`). The environment chooses it:
  `lakebase.ops_store: lakebase` puts the job queue on the environment's Lakebase project, whose **direct** host the
  app finds from the project and branch (as the conversation store since PF7); `none` (the default) keeps jobs in the
  app's memory. Never empty (X-70).
- **Connections:** the ops store refuses a `-pooler` host (measured: PgQueuer's listener check fails there, NOTIFY does
  not pass) and reuses the Lakebase credential for 40 min, asking again after a refused connection.
- **Grants:** `lighthouse platform ops grant --principal <id>`, run by the schema's owner after `ops upgrade`, gives the
  app's service principal (and a job's identity) use of the schema and its tables, also those a later revision adds.
- **Hosting:** the worker runs embedded in the app (Free Edition: one app; an always-on worker would keep Lakebase's
  compute running). For an enterprise workspace, the optional continuous serverless job `resources/optional/worker.yml`
  runs `scripts/worker.py run` (the worker in its own thread: the serverless runner already has an event loop).
- **Self-test:** `python -m lighthouse_worker.probe` (or `scripts/worker.py probe`) enqueues no-op system jobs and
  reports wake-up and throughput from the job rows.
- **Measured (ADR-048):** the store migrated (42 s from the laptop) and granted on Lakebase. Our worker on the direct
  host ran every job; jobs cut off when Free Edition disabled the endpoint under the connected worker ran again. From
  the laptop it is bound by 8 short connections a job at 270 ms.
- **Still open:** the probe as a serverless job beside Lakebase; Databricks refused new runs that day (daily compute
  allowance). It is to be run on the client's enterprise workspace with `scripts/worker_hosting_test.py` (one-time job,
  masked report to paste back; `docs/deployment-runbook.md`). A connection pool for the job store follows only if
  the in-region numbers miss their target.

**Builds:** `lighthouse_worker` (entry `pgq run lighthouse_worker.main:factory` and `python -m lighthouse_worker`):
entrypoints from the registry with their limits and retry executors; per job: permission re-check (QD-5),
`tracked_run` usage tags, structured logs (job ID, kind, org, durations; never payload text), progress events,
cancellation scope; heartbeat and graceful shutdown settings; `/health` and Prometheus `/metrics`; modes of QD-8
(`embedded` inside the API with the same code); local compose service `worker` and `setup_local.py` readiness;
Databricks deployment in the bundle, after a hosting test on the enterprise workspace (second app without a UI or a
continuous job; ADR-048's open row); the worker on Lakebase uses the direct host and reconnects with a fresh credential; the Databricks profiles switch to `ops_store.kind: lakebase` with the
Lakebase connection for runs outside the app (`LIGHTHOUSE_OPS_PGHOST`, `..._PGUSER`; notebooks 00 and 02 and the
runbook's upgrade step use them, Q1 review); **idle stop for the embedded mode**
(ADR-048): the run loop ends after a quiet period with no job and restarts on the next enqueue, which the API makes itself, so
Lakebase can scale to zero on Free Edition; scaling notes for AWS (scale on backlog). **Tests:** a handler runs
from enqueue to `succeeded`; a raised error becomes `failed` with its notice; a killed worker's job is re-run once and
stays correct (idempotent); cancel stops a cancellable handler; two workers never run the same job; an embedded worker
stops polling after its idle period and wakes on the next enqueue.

### Q4: jobs API and live updates

**Builds:** `GET /api/jobs` (mine, or the organization's with `job.view.all`; filters kind, status; server paging),
`GET /api/jobs/{id}` (status, progress, events, result link or small result, notice), `POST /api/jobs/{id}/cancel`
and `GET /api/jobs/{id}/impact` (ConfirmDialog rule), `GET /api/jobs/stream` (SSE per person, LISTEN/NOTIFY, polling
fallback QD-7). All in `ROUTES`, `API_PREFIXES`, `FEATURE_OF`. **Tests:** scoping and 404 across organizations; the
stream delivers a status change within a second locally; the fallback works with NOTIFY off.

**Status (2026-12-21, #178): built.** Routes in `api/job_routes.py` (declared in `ROUTES` with `job.view`; `JobService`
checks `job.view.all` and `job.cancel` per job, so a route never decides access); feature `activity` (`/api/jobs`) in
`API_PREFIXES` and `config/features.yaml` (`FEATURE_OF` gets `activity` with the Activity page in Q5: there is no page
yet). Cancel impact is `JobService.cancel_impact`, which runs the checks of `cancel`. Live updates
(`jobs/feed.py`): a change in the same process wakes streams at once; a change elsewhere arrives through
`pg_notify('<schema>_jobs', job_id)`, sent by the store with every job event; otherwise streams poll (2 s, backing off
to 15 s). A stream ends itself before 5 minutes (270 s) and the browser reopens it; since X-110 an idle stream waits for a notification, which the listener proves by sending one itself, and access is looked up before a job is sent and every 60 s. Tested locally, including NOTIFY from a second
service on local Postgres (< 1 s); not yet on Lakebase, whose pooler may drop NOTIFY (polling covers it).

### Q5: Activity in the UI

**Status (2026-12-22, #190): built locally.** `components/Activity.tsx` (`ActivityProvider`, `ActivityTray`, `ActivityPage`, the job page, `useJob`, `RunningInBackground`), `lib/activity.ts` and `lib/jobFeed.ts` (the stream with PF2's polling as the fallback; unit tested), `GET /api/jobs/summary` for the score cards, job labels and a job's catalogued notice; evaluations are shown and announced from the same provider until Q6. The Doctor run is a `platform.doctor` job (`202`) the page follows with `useJob`; the gateway check and the models sync move with Q6. Not run on Databricks.

**Builds:** a header tray (running count, the last finished jobs, *Open Activity*); the *Activity* page (score cards
first: running, waiting, finished today, failed; paginated list with *Actions*: open, cancel); a job detail page
(progress, events, result, `ErrorNotice` on failure); a toast and an `announce` when a job finishes, with a link to the
result; one `useJob` hook and a *Running in the background* banner that every feature uses after it starts a job;
replaces the evaluation-only `JobsProvider` (keeps PF2's polling rules as the fallback). Brand, a11y, demo scripts.
**Tests:** UI tests for the tray, the page, the hook; `npm run a11y` on Activity.

### Q6-Q11: features on the queue

Each moves its long actions to job kinds (QD-1), returns `202` with the job ID, and shows the result where it was
started and in *Activity*:
- **Q6 Evaluations:** `api/jobs.py` goes; evaluation and configuration runs become kind `eval.run` (child process
  kept for isolation, cancel kills it; concurrency per QD-6); trace recording becomes a follow-up job. Runs survive a
  restart of the API.
  **Status (2026-12-22, #192): built locally.** `eval_jobs.py` (core): `eval.run` (the CLI in a child process in the
  worker; its stages and case count as progress, never text; cancel and the timeout stop the child; a BLOCKED verdict
  succeeds as a job, no verdict fails with the catalogued `eval_no_verdict`; one running per person, two per
  organization, two at once in all) and `eval.traces` (started by `eval.run` as the same person, or by the results page
  for older runs: the run's traces kept as its result, read only through the prompt's scope, cleared after 30 days by
  the worker's `jobs.clear_results` schedule; decided with the Lead, ADR-050). `POST /api/evals/jobs` and configuration runs
  answer `202`; the old list, detail and cancel routes went (Activity's `/api/jobs`). The registry's "an evaluation is
  queued or running" check reads open `eval.run` jobs (resource `<prompt>@<version>`, ops revision `ops_0003`). The
  UI follows evaluations through the Activity provider (`evalView`); the results page asks for traces again only while
  their job loads them. The gateway check's *Check now* is a `platform.gateway_check` job too. Not run on Databricks.
  After the first review: lists and the live feed show a traces job's counts only (`JobKind.result_view`); only a
  complete load is kept 30 days (partial or empty: ten minutes), a failed one shows its notice with *Load again*; a
  review decision loads the traces again; the evaluation's dedupe key is per person (`dedupe_per_person`); the
  in-memory engine keeps `concurrency_limit`; the child is stopped on every way out of its job, handed on when the
  worker stops (`WorkerStopping`) and ends by itself when its worker is killed; a kind unknown to the API shows no
  result. After the follow-up review: *Load again* is a POST (`/traces/reload`, CSRF), the first-open GET
  load is recorded in ADR-050, and a review decision's reload passes the run's case count.
- **Q7 Playground:** kind `playground.run`; results stored with the person's access (retention 30 days, not in
  observability tables), listed in the Playground's history and reopenable.
  **Status (2026-12-22, #195): built.** `lighthouse_poc/playground_jobs.py`: the API prepares a run at once (model
  offered, prompt seen and resolved, variables filled: a wrong request is still refused with `400`), the job makes the
  model calls; `POST /api/playground` and `/api/playground/run` answer `202`. Every request is a new run (no dedupe),
  never retried (a retry pays twice); one model's failure is that model's answer. Many at once: each job tags its calls
  with a usage tracker kept to its own thread (`tracked_run(..., per_thread=True)`, `usage.activate`), so runs need no
  lock and never take each other's attribution; chat turns keep the process-wide tracker and the lock until Q11.
  Limits are configuration: `worker.max_concurrent` per worker, more workers to scale out, `jobs.kinds.playground.run`
  per person and per organization (defaults 3 and 50 in the kind); an in-app page for superadmins is its own item.
  `GET /api/playground/history` lists the person's own runs (no text: `summary_view`); `/history/{id}` reopens one with
  the answers, only for the person who ran it (anyone else: 404, also with `job.view.all`); a prompt run's hard gates
  are applied when it is opened (the gates in force then). The Playground follows the job (*Running in the
  background*), shows the answer when it ends and lists *History* (paged, *Open*); a finish notice opens the run.
- **Q8 Studio and scorers:** studio record and scorer drafting, scorer trial, scorer version check, the first test of
  a new use case.
  **Status (2026-12-22, #198): built.** `lighthouse_poc/studio_jobs.py`, four kinds: `studio.scorer_draft` and
  `studio.records_draft` (permission `studio.use`), `scorer.trial` and `scorer.check` (`eval.run`), all on the use
  case (`resource_type` `usecase`). The routes check the request at once (use case and access; studio prompt published
  and its agent not stopped; the sample free of identifiers; the scorer file valid; a check only of a draft version)
  and answer `202`; the job does the model and judge calls, with its own per-thread usage tracker (Q7), so drafts no
  longer take the process-wide lock. The resolved studio prompt travels in the payload, so the worker needs no
  registry. Never retried; a check of one version clicked twice returns the open job (per person). Cancel: a draft
  looks for it before each model call (its repairs) and once more after the last, so a cancelled draft keeps nothing;
  a call already sent is waited for. Results kept 7 days,
  read in full only by the person who asked (`GET .../studio/jobs/{id}`, `.../scorers/jobs/{id}`; anyone else and
  another use case: 404); job lists and the feed show counts only (`counts_view`). The screens wait for the job and
  show *Running in the background* while it runs; the drafts are not reopened from Activity (the screen that asked
  shows them; Activity shows how the job ended). **The first test of a new use case** (step 5 of *Create use case*)
  runs evaluation configurations, which are `eval.run` jobs since Q6: nothing more to move.
- **Q9 Datasets and imports:** large uploads and previews, golden adopt, people files above a size threshold, seed
  import (CLI keeps a synchronous flag).
  **Status (Q9, built):** above `jobs.inline` (200 records or rows, 256 KB; profile) an upload check
  (`dataset.preview`), a new dataset or added records (`dataset.create`, `dataset.add`) and an applied people file
  (`people.import`) answer `202`; smaller ones answer at once as before, and a people-file check never becomes a job.
  Adopting a golden set is always a `golden.adopt` job. Jobs run only where the worker reaches the platform tables;
  on a profile without them everything stays inline. The API checks the use case, dataset, name and who may manage
  people at once; the worker writes through the same dataset store (`build_dataset_store`, now in core) and access
  admin. Writes are never retried; the same upload clicked twice returns the open job (per person). Results: a
  check's reviewed records 1 day for the person who asked, written summaries 30 days; lists show counts. A people
  import keeps counts; its rows go to the access audit under the job's ID and are read back by the importing admin
  only (`GET /api/access/orgs/{org}/people/import/{job}`; ADR-052). `GET /api/datasets/jobs/{id}` reads the
  person's own dataset jobs and drops the app's cached dataset reads when one wrote. `lighthouse platform seed
  import --background` queues `seed.import` (refused with `ops_store: none`); the default stays in place.
- **Q10 Platform operations:** doctor run, gateway check and sync, models sync, agent key and stop/resume sync,
  release-decision recording; usage collection, gateway checks and usage flush become worker schedules
  (`@pgq.schedule`), so no API process runs daemon threads.
- **Q11 Chat:** a turn is a job; the page streams it while open; if the person leaves, the turn finishes and the
  conversation shows it when they return.
  **Status (Q11, built):** every turn is a `chat.turn` job (ADR-053). `POST /api/chat` stores the question, queues
  the turn and streams its events (a new `turn` event names the job) from the conversation store, where the worker
  writes them (`chat_turn`, `chat_turn_event`). Reopening a conversation shows a reply still running
  (`GET /api/sessions/{id}` → `turn`) and follows it (`GET /api/sessions/{id}/turns/{turn}`, the person's own only).
  Stop cancels the job (`POST /api/jobs/{id}/cancel`): no answer saved, the turn ends `stopped`. Turns use the
  per-thread usage tracker, so they run side by side; the process-wide lock now guards only settings and the
  warm-up. Errors in the worker reach the page as their catalogued notice. A separate worker service takes turns
  only with the conversation store in Postgres or Lakebase; with SQLite the app's own kind `chat.turn.local.p<id>`
  keeps turns in the process that holds the file, and turns it left end at its next start. Replies raise no finish
  notice (the conversation shows them). Not shown yet: a stopped reply's "Stopped" note after the conversation is
  reopened (the question stays, without an answer).

**Tests for each:** the route answers within one second with a job ID; the result matches what the synchronous path
produced before (same scoring, same records); access and usage tags unchanged; the demo scripts follow.

**Status Q10 (2026-12-21, #181): built in part, locally.** Worker schedules (`jobs/schedules.py`,
`lighthouse_worker/scheduler.py`, ops revision `ops_0002` `schedule_run`) run the gateway check and the Kong usage
collection instead of the API's daemon threads; the embedded worker runs them while it is awake. Job kinds
`platform.doctor`, `platform.gateway_check` (results only for their permission) and `release.record`: an approval
enqueues its evidence, recorded as the system with retries, and recorded in the app when it cannot be queued (QD-5).
**Moves later, on these items:**
- **Q5/Q6:** the doctor route (`POST /api/platform/doctor/run`; done in Q5, #190), a gateway-check route (done in Q6, #192) and the models sync (CLI only, no route: nothing to move) answer `202`
  with a job ID once the Activity UI and the `useJob` pattern can follow a job; the doctor and gateway-check kinds are
  ready, the models sync gets its kind then. Each new route goes into `api/permissions.py` `ROUTES` with the
  one-second test.
- **Q11:** the usage flush after a chat turn (`BackgroundRecorder`, a short thread per turn in `api/services.py`, not a
  loop) moves with the chat turn into the worker.
- Agent keys and stop/resume stay synchronous (QD-1, decided 2026-12-21; `platform/ops_jobs.py`).

Not run on Databricks.

### Q12: module boundaries and context

**Status (2026-12-21, #174): built** (ADR-049). The contract that applies today is *core never imports the API*;
the worker and jobs contracts arrive with their packages (Q2, Q3), and a test fails if a package appears without its
contract. Responses are untyped in the schema (no `response_model`), so the generated types cover paths and request
bodies; the worker's context files come with Q3.

**Builds:** import contracts in CI (`import-linter`): web ↔ API only over HTTP; API and worker only through
`jobs` contracts; worker never imports `api`; core imports neither. The OpenAPI schema exported in CI and TypeScript
types generated from it (the web fails to build on a changed contract). Per-module context files (QD-11):
`CLAUDE.md`, `AGENTS.md`, `.github/instructions/<module>.instructions.md`; shared rules moved from `CLAUDE.md` to
`docs/rules/` and referenced; the Copilot kit and `kit_sync_check.py` follow. An *Area* column on the board (`api`,
`worker`, `web`, `core`, `docs`), read by `scripts/ledger.py`. **Tests:** the contracts fail on a forbidden import;
the type check fails on a contract change; `test_agent_kits.py` covers the new context files.

### Q13: physical layout and the split playbook

**Builds:** in one freeze window (like X-17, nobody with open work): `packages/core`, `services/api`,
`services/worker`, `services/web`, each with its own `pyproject.toml` or `package.json`, Dockerfile or app spec,
tests and context files; root tooling, CI, bundle, `scripts/build_handover.py` (`SHIP`) and the Copilot kit follow.
`docs/split-playbook.md`: how to split into three repositories with history (`git filter-repo` per path), publish
`lighthouse-core` from the API repository, give each repository its rules, skills, kit and ledger, and keep the API
contract versioned. **Done when:** every service builds, tests and runs from its folder, and the playbook was
rehearsed on a throwaway clone.

### Q14: acceptance

**Measures:** every action returns within one second (no request over 1 s outside reads of large pages); a person
starts a Playground run, an evaluation and a studio draft, opens other pages, and finds all three finished in
*Activity* with a notice each; an API restart and a worker kill lose no job; one worker vs three on 50 queued jobs
(throughput and fairness); numbers in `docs/metrics.md`.

**Status (Q14, measured locally):** `scripts/jobs_acceptance.py` starts real worker processes on the Postgres queue
and runs four scenarios with *worker checks* (`platform.probe`, a wait of known length, `doctor.run`): one worker vs
three, fairness between two people, a killed worker and an API restart. A browser run as a developer covers the
person's view. Every number is in `docs/metrics.md` (*Acceptance of the background jobs*); all targets are met
locally. The run found one fault, fixed here: a worker that stopped (a deploy, a restart)
raised a cancel into PgQueuer for the jobs it handed on, and PgQueuer deletes such an entry, so the job stayed
running for good (all 20 lost in the first restart run). Now the job goes back to queued without counting the stop as
an attempt (`JobService.hand_back`), PgQueuer keeps the entry (a retry), and a stopping worker starts nothing new.
The worker's `/metrics` gained the gauge to scale on, `lighthouse_worker_jobs_queued` by kind. Not run on the
client's workspace: PF9 runs the same script there.
After the review: the script works in an operational schema of its own per run (created, migrated, dropped) and its
workers run no schedules (`worker.schedules: false`), so it is safe beside a shared queue; a job whose person asked
to cancel it ends `cancelled` when its worker stops instead of being handed on; the gauge reads 0 for every kind with
nothing waiting and is counted on a thread of its own.

## KPIs (added by the items)

| Name | Definition | Unit | Collection point | Target | Item |
|---|---|---|---|---|---|
| Blocking requests | Requests that keep the browser waiting over 1 s, outside large page reads | count per day | PF0 `request_timing` | 0 | Q6-Q11, Q14 |
| Queue wait | From enqueue to start, by kind | s, p50/p95 | `job` timestamps | p95 under 5 s with free workers | Q2, Q3 |
| Job duration | From start to end, by kind and outcome | s, p50/p95 | `job` | reported per kind | Q3 |
| Jobs lost | Jobs without an end state after an API restart or a worker kill | count | `job` | 0 | Q3, Q14 |
| Worker throughput | Jobs finished per minute per worker count | jobs/min | metrics | rises with workers | Q3, Q14 |
| Notice delay | From job end to the person's notice | s | Activity stream | under 2 s | Q4, Q5 |
