# Work board

Who has what. Rules: `docs/ledger/README.md` and `docs/rules/team-workflow.md`. One table; `pr-ready` reads it.
Statuses: `open`, `claimed`, `in review #<pr>`, `done #<pr>`, `blocked: <reason>`, `dropped: <reason>`.
*Priority* (set by the Lead): `P0` now, `P1` next, `P2` later, `–` for closed rows; work goes P0 first.
*Area* (last column, Q12): the module(s) a row touches, `core`, `api`, `worker`, `web`, `docs` (comma list; `–` on dropped rows).
The board keeps the active rows and the ten newest closed ones; older closed rows are in `archive/`
(`python3 scripts/ledger.py archive`, `python3 scripts/ledger.py find <item>`). Phase 2-3 items of
`docs/spec-workspace-v2.md` (B4-B9, B7a, D1, E1) were dropped with S1, S2, B1, B2, B10 on 2026-12-20 (X-60).

**Next free:** ADR-050, revision 0037, ops revision ops_0003, coupling map 1.31.0 (claim them in the item's *Notes*).

| Item | What | Owner | Status | Branch | Updated | Notes | Priority | Area |
|---|---|---|---|---|---|---|---|---|
| S1 | Spike: App → ngrok → local Kong | TL | dropped: superseded by ADR-027 (app without Kong) and the AI gateway plan (AG0) | – | 2026-12-20 | Needs the Lead's OK to use the workspace | – | – |
| S2 | Spike: MLflow on Databricks without UC | SDE3 | dropped: superseded by ADR-027 (app without Kong) and the AI gateway plan (AG0) | – | 2026-12-20 | Needs the Lead's OK to use the workspace | – | – |
| S3 | Send the three access requests; record answers | Lead | dropped: folded into A15 (the client's prerequisites; notebook 00 step 0b lists every request) | – | 2026-12-20 | Sheet in the Lead's Downloads | – | – |
| B1 | Kong on every profile; `system.ai` as Kong upstreams | TL | dropped: superseded by ADR-027 (app without Kong) and the AI gateway plan (AG0) | – | 2026-12-20 | After S1; C1 waits for it | – | – |
| B2 | `scripts/tunnel.py` (ngrok) | TL | dropped: superseded by ADR-027 (app without Kong) and the AI gateway plan (AG0) | – | 2026-12-20 | After S1 | – | – |
| B10 | Access check for the three requests | SDE3 | dropped: superseded by ADR-027 (app without Kong) and the AI gateway plan (AG0) | – | 2026-12-20 | After C1 | – | – |
| X-1 | Workflow, use cases and visuals, local data | Lead | dropped: umbrella item, delivered as X-4 to X-49 | – | 2026-12-20 | Local only; Databricks on hold | – | – |
| X-17 | One formatting pull request (`ruff format`, Prettier) and its CI check | TL | done #176 | `feat/x-17-formatting` | 2026-12-21 | Reformats about 220 Python files: agree a moment when nobody has open work; leave applied Alembic revisions out | P0 | core, web |
| X-56 | Superadmin may do everything (ADR-045): `["*"]` + `access.override` past separation of duties, sharing and suspension; manages people everywhere; gives themselves org roles and drops them again | Lead | done #158 | `feat/x56-superadmin-all` | 2026-12-19 | ADR-045; no revision | – | api |
| X-57 | Hand-over zip v7 (UM3 bulk onboarding, X-56 superadmin may do everything) for the client's Databricks workspace | Lead | done #159 | `feat/x57-handover-v7` | 2026-12-19 | Hand-over; no revision | – | docs |
| X-58 | People: hide the edit, suspend and reactivate icons on superadmin rows for org admins (UM2 follow-up; the API already refuses them, the screen should not offer them) | SDE3 | done #172 | `feat/x-58-hide-superadmin-actions` | 2026-12-21 | UI plus one People row field (`managed_by_superadmins`); no revision; follow-up of #153 | P0 | web, api, core |
| X-59 | Hand-over zip v8 (UM4 move a person, superadmins only) for the client's Databricks workspace | Lead | done #162 | `feat/x59-handover-v8` | 2026-12-20 | Hand-over; no revision | – | docs |
| X-60 | Ledger audit and split: statuses brought up to date (done, superseded, stale), then `docs/ledger/` (board, state, roadmap, one file per Progress log entry, archive); checks, skills and rules follow | Lead | done #164 | `feat/x60-ledger-split` | 2026-12-20 | No revision; `pr-ready` reads the new board path | – | docs |
| X-61 | Priority column on the Work board (P0, P1, P2): `scripts/ledger.py status` sorts by it, `/next-item` proposes the highest ready priority first | Lead | done #166 | `feat/x61-board-priority` | 2026-12-20 | no revision | – | docs |
| X-62 | Plan: Nebula on Databricks is slow with little data (`docs/spec-performance.md`, PF0-PF9) from the client workspace performance review | Lead | done #167 | `docs/plan-performance` | 2026-12-20 | Planning only | – | docs |
| PF0 | Measure: per-request timing, SQL count and time, cache hits (`request_timing`, `Server-Timing`); `scripts/perf_probe.py` | TL | done #179 | `feat/pf0-measure` | 2026-12-21 | After X-17; `docs/spec-performance.md` | P0 | api |
| PF1 | One access context per request: session, principal, bindings, organizations read once and reused; unused organization count gone | TL | done #184 | `feat/pf1-access-context` | 2026-12-21 | ADR-046; after PF0; access stays as strict (PD-2) | P0 | api |
| PF2 | Polling under control: no idle or hidden-tab polling, no overlap, backoff and notice, 2-5 s while a job runs | SDE3 | done #182 | `feat/pf2-polling` | 2026-12-21 | After X-17; UI | P0 | web |
| PF3 | Cache invalidated by domain: access and audit writes keep the feature cache; fewer session writes; cache counters | TL | done #185 | `feat/pf3-cache-domains` | 2026-12-21 | After PF0 | P0 | api |
| PF4 | Lighter start: one bootstrap call, model list once, flags before loaders, Home cards deferred, cheap liveness | SDE3 | in review #188 | feat/pf4-lighter-start | 2026-12-22 | After PF2 (same UI files) | P0 | web |
| PF5 | People page: org, actor bindings and admin status once per request; joined active-admin query | SDE3 | open | – | 2026-12-20 | After PF1 | P0 | api |
| PF6 | Smaller first load: lazy pages, compression and cache headers, initial-JavaScript budget in CI | SDE3 | open | – | 2026-12-20 | After PF4 | P0 | web |
| PF7 | Lakebase conversation store: effective store reported, `PGHOST` mapping fixed, survives a restart | Lead | open | – | 2026-12-20 | Coupling map 1.23.0; needs the Lead's OK on Databricks | P0 | core |
| PF8 | Access store on Lakebase (sessions, principals, bindings, audit), only if PF9's interim numbers miss the targets | TL | open | – | 2026-12-20 | ADR-047, revision 0036, coupling map 1.24.0; gated (PD-5) | P0 | core |
| PF9 | Before/after benchmark on the client's workspace (probe, app service principal's query history) | Lead | open | – | 2026-12-20 | After PF0 in a hand-over zip; again after PF1-PF6; decides PF8 | P0 | docs |
| X-63 | Plan: nobody waits: background jobs on PgQueuer, a worker service, three modules (`docs/spec-async-jobs.md`, Q0-Q14) | Lead | done #168 | `docs/plan-async-jobs` | 2026-12-20 | Planning only | – | docs |
| Q0 | Spike: PgQueuer on local Postgres and Lakebase (install, upgrade, LISTEN/NOTIFY, heartbeat, throughput); worker hosting on Databricks | Lead | done #171 | `feat/q0-pgqueuer-spike` | 2026-12-21 | ADR-048; Lakebase only with the Lead's OK | P0 | core |
| Q1 | Operational store: own Alembic chain `alembic_ops` (ops-0001), `job`/`job_event`, PgQueuer schema via `pgq upgrade`, setup and runbook | Lead | done #173 | `feat/q1-operational-store` | 2026-12-21 | Coupling map 1.25.0; ops revision ops_0001; after Q0 | P0 | core |
| Q2 | Core jobs module: kind registry, `JobQueue` port (PgQueuer + in-memory), `JobService`, dedupe, fair-use limits, permissions, notices | Lead | done #175 | `feat/q2-core-jobs-module` | 2026-12-21 | Coupling map 1.27.0; after Q1, Q12 | P0 | core |
| Q3 | Worker service `lighthouse_worker`: entrypoints, access re-check, usage tags, cancel, heartbeat, health and metrics; embedded/service/Databricks modes | Lead | done #177 | `feat/q3-worker-service` | 2026-12-21 | Coupling map 1.26.0; after Q2 | P0 | worker |
| Q3b | Worker on Databricks (follow-up of Q3, review of #177): bundle deployment of the worker, the hosting test on the enterprise workspace (ADR-048's open row), Databricks profiles switched to `ops_store.kind: lakebase`, and whether Lakebase's pooler passes NOTIFY (Q4) | Lead | blocked: needs the Lead's OK for Databricks | – | 2026-12-21 | After Q3 (#177); Databricks only with the Lead's OK | P1 | worker |
| Q4 | Jobs API: list, detail, cancel with impact, live updates by SSE with polling fallback | Lead | done #178 | `feat/q4-jobs-api` | 2026-12-21 | Coupling map 1.28.0; after Q2 | P0 | api |
| Q5 | Activity in the UI: header tray, Activity page, job detail, finish notices, `useJob`; replaces the evaluation-only provider | Lead | open | – | 2026-12-20 | After Q4, PF2, PF4 | P0 | web |
| Q6 | Evaluations on the queue (replaces `api/jobs.py`), traces as a follow-up job, survive restarts | Lead | open | – | 2026-12-20 | After Q3, Q5 | P0 | api, worker |
| Q7 | Playground runs on the queue; results kept and reopenable | Lead | open | – | 2026-12-20 | After Q3, Q5 | P0 | api, worker, web |
| Q8 | Studio drafting, scorer trial and check, first test on the queue | Lead | open | – | 2026-12-20 | After Q3, Q5 | P0 | api, worker |
| Q9 | Datasets and imports on the queue (upload, preview, golden adopt, people file, seed import) | Lead | open | – | 2026-12-20 | After Q3, Q5 | P0 | api, worker |
| Q10 | Platform operations as jobs and worker schedules (doctor, syncs, release decisions; usage collection and checks off the API threads) | Lead | done #181 | `feat/q10-platform-ops-jobs` | 2026-12-21 | Ops revision ops_0002; coupling map 1.29.0; after Q3; doctor and gateway-check routes as jobs wait for Q5/Q6 | P0 | worker |
| Q11 | Chat turns continue in the worker when the person leaves | Lead | open | – | 2026-12-20 | After Q3, Q5 | P0 | worker, api |
| Q12 | Module boundaries in CI (import contracts), OpenAPI-typed web client, per-module CLAUDE.md/AGENTS.md/Copilot instructions, *Area* on the board | Lead | done #174 | `feat/q12-module-boundaries` | 2026-12-21 | ADR-049; after Q0 | P0 | core, api, web, docs |
| Q13 | Physical layout `packages/core`, `services/api`, `services/worker`, `services/web`; split playbook rehearsed | Lead | open | – | 2026-12-20 | Freeze window like X-17; after Q6-Q11 and the PF items | P0 | core, api, worker, web |
| Q14 | Acceptance: nothing blocks, restart and worker-kill survival, 1 vs 3 workers, numbers in `docs/metrics.md` | Lead | open | – | 2026-12-20 | After Q6-Q11 | P0 | docs |
| X-64 | Note everywhere: Postgres is the relational database (pgvector, PgQueuer); Lakebase in the POC phase, Amazon RDS for PostgreSQL from the dev environment | Lead | done #169 | `docs/postgres-rdbms` | 2026-12-20 | Docs only | – | docs |
| X-65 | Update the architecture (AWS + Databricks + Kong) with this week's changes: Postgres with pgvector and PgQueuer, worker service, three modules, performance plan | Lead | done #170 | `docs/x-65-architecture-update` | 2026-12-21 | Monday 2026-12-21; `docs/architecture/` | P0 | docs |
| AC12 | Test the complete access-control package once as a Databricks App, then stop everything | Lead | open | – | 2026-12-20 | After AC1-AC11; Lead's OK; AC1-AC11 are local only | P0 | api |
| US12 | Next phase: Python scorers written by the studio from the user's description, approved, run only in evaluation jobs | TL | open | – | 2026-12-20 | Starts once every P0 and P1 item of the team is done | P2 | core |
| AG1 | Six questions for the client's Kong team (licence, version, Redis, Admin API, logs, other tools) | Lead | open | – | 2026-12-20 | AG5 waits for the answers | P1 | docs |
| AG5 | Budgets counted by Kong, using the stop of AG7 | Lead | open | – | 2026-12-20 | Revision 0031; after AG1, AG7, B3; needs the AI Gateway Enterprise licence | P1 | core |
| AG6 | Later: automated prompt delivery to agents, with the client's team | SDE3 | open | – | 2026-12-20 | With the client's team | P1 | docs |
