# Work board

Who has what. Rules: `docs/ledger/README.md` and `docs/rules/team-workflow.md`. One table; `pr-ready` reads it.
Statuses: `open`, `claimed`, `in review #<pr>`, `done #<pr>`, `blocked: <reason>`, `dropped: <reason>`.
*Priority* (set by the Lead): `P0` now, `P1` next, `P2` later, `–` for closed rows; work goes P0 first.
*Area* (last column, Q12): the module(s) a row touches, `core`, `api`, `worker`, `web`, `docs` (comma list; `–` on dropped rows).
The board keeps the active rows and the ten newest closed ones; older closed rows are in `archive/`
(`python3 scripts/ledger.py archive`, `python3 scripts/ledger.py find <item>`). Phase 2-3 items of
`docs/spec-workspace-v2.md` (B4-B9, B7a, D1, E1) were dropped with S1, S2, B1, B2, B10 on 2026-12-20 (X-60).

**Next free:** ADR-054, revision 0038, ops revision ops_0004, coupling map 1.34.0 (claim them in the item's *Notes*).

| Item | What | Owner | Status | Branch | Updated | Notes | Priority | Area |
|---|---|---|---|---|---|---|---|---|
| PF3 | Cache invalidated by domain: access and audit writes keep the feature cache; fewer session writes; cache counters | TL | done #185 | `feat/pf3-cache-domains` | 2026-12-21 | After PF0 | P0 | api |
| PF4 | Lighter start: one bootstrap call, model list once, flags before loaders, Home cards deferred, cheap liveness | SDE3 | done #188 | `feat/pf4-lighter-start` | 2026-12-22 | After PF2 (same UI files) | P0 | web |
| PF5 | People page: org, actor bindings and admin status once per request; joined active-admin query | SDE3 | done #191 | `feat/pf5-people-page` | 2026-12-22 | After PF1 | P0 | api |
| PF6 | Smaller first load: lazy pages, compression and cache headers, initial-JavaScript budget in CI | SDE3 | done #197 | `feat/pf6-smaller-first-load` | 2026-12-22 | After PF4 | P0 | web |
| X-66 | Home asks for the review queue once: Home and the left panel's waiting count share one `/api/review/queue` call per load (PF4 follow-up, #188) | SDE3 | open | – | 2026-12-22 | After PF6 (same UI files); reuse `src/lib/shared.ts`; no revision | P1 | web |
| X-67 | Team rules and skills learn from the Q6 and PF5 reviews: the `dev` ruleset (checks `test` and `pr-ready`, code owner's approval), check summary from the final head, the review-fix loop, already-merged and behind-`dev` checks, a background-jobs checklist, running the change for real before review; Copilot kit in step | Lead | done #194 | `docs/x-67-skills-lessons` | 2026-12-22 | Docs and skills only; ruleset already changed on GitHub (2026-12-22) | P0 | docs |
| X-68 | Job limits set by superadmins in the app: a *Job limits* page (Settings) to change, per job kind, running at once per person and per organization, waiting per person, and a worker's `max_concurrent`; saved in a platform table (audited, no restart; the profile's values stay the defaults), read through the one place jobs read limits (Q7); every kind, not only the Playground | Lead | open | – | 2026-12-22 | After Q7; revision 0037, ADR-051, new permission `jobs.limits.manage` (superadmin); asked by the Lead in Q7 | P0 | core, api, web |
| X-69 | Session end while a page is open: the first refused call (`not_signed_in`) checks `/api/me` and, if the session is gone, opens the sign-in page with "Your sign-in has expired" and a return to the page; signing out in one tab signs out the app's other tabs (bug found by the Lead, enforce mode; audit mode stays open by design) | Lead | done #204 | `fix/x-69-session-end` | 2026-12-22 | UI only; no revision, no ADR | P0 | web |
| PF7 | Lakebase conversation store: effective store reported, `PGHOST` mapping fixed, survives a restart | Lead | open | – | 2026-12-20 | Coupling map 1.23.0; needs the Lead's OK on Databricks | P0 | core |
| PF8 | Access store on Lakebase (sessions, principals, bindings, audit), only if PF9's interim numbers miss the targets | TL | open | – | 2026-12-20 | ADR-047, revision 0036, coupling map 1.24.0; gated (PD-5) | P0 | core |
| PF9 | Before/after benchmark on the client's workspace (probe, app service principal's query history) | Lead | open | – | 2026-12-20 | After PF0 in a hand-over zip; again after PF1-PF6; decides PF8 | P0 | docs |
| Q0 | Spike: PgQueuer on local Postgres and Lakebase (install, upgrade, LISTEN/NOTIFY, heartbeat, throughput); worker hosting on Databricks | Lead | done #171 | `feat/q0-pgqueuer-spike` | 2026-12-21 | ADR-048; Lakebase only with the Lead's OK | P0 | core |
| Q1 | Operational store: own Alembic chain `alembic_ops` (ops-0001), `job`/`job_event`, PgQueuer schema via `pgq upgrade`, setup and runbook | Lead | done #173 | `feat/q1-operational-store` | 2026-12-21 | Coupling map 1.25.0; ops revision ops_0001; after Q0 | P0 | core |
| Q2 | Core jobs module: kind registry, `JobQueue` port (PgQueuer + in-memory), `JobService`, dedupe, fair-use limits, permissions, notices | Lead | done #175 | `feat/q2-core-jobs-module` | 2026-12-21 | Coupling map 1.27.0; after Q1, Q12 | P0 | core |
| Q3 | Worker service `lighthouse_worker`: entrypoints, access re-check, usage tags, cancel, heartbeat, health and metrics; embedded/service/Databricks modes | Lead | done #177 | `feat/q3-worker-service` | 2026-12-21 | Coupling map 1.26.0; after Q2 | P0 | worker |
| Q3b | Worker on Databricks (follow-up of Q3, review of #177): bundle deployment of the worker, the hosting test on the enterprise workspace (ADR-048's open row), Databricks profiles switched to `ops_store.kind: lakebase`, and whether Lakebase's pooler passes NOTIFY (Q4) | Lead | blocked: needs the Lead's OK for Databricks | – | 2026-12-21 | After Q3 (#177); Databricks only with the Lead's OK | P1 | worker |
| Q4 | Jobs API: list, detail, cancel with impact, live updates by SSE with polling fallback | Lead | done #178 | `feat/q4-jobs-api` | 2026-12-21 | Coupling map 1.28.0; after Q2 | P0 | api |
| Q5 | Activity in the UI: header tray, Activity page, job detail, finish notices, `useJob`; replaces the evaluation-only provider | Lead | done #190 | `feat/q5-activity-ui` | 2026-12-22 | After Q4, PF2, PF4 | P0 | web |
| Q6 | Evaluations on the queue (replaces `api/jobs.py`), traces as a follow-up job, survive restarts | Lead | done #192 | `feat/q6-evals-queue` | 2026-12-22 | ADR-050; ops revision ops_0003; coupling map 1.31.0; after Q3, Q5 | P0 | api, worker |
| Q7 | Playground runs on the queue; results kept and reopenable | Lead | done #195 | `feat/q7-playground-queue` | 2026-12-22 | After Q3, Q5 | P0 | api, worker, web |
| Q8 | Studio drafting, scorer trial and check, first test on the queue | Lead | done #198 | `feat/q8-studio-queue` | 2026-12-22 | After Q3, Q5 | P0 | api, worker |
| Q9 | Datasets and imports on the queue (upload, preview, golden adopt, people file, seed import) | Lead | done #199 | `feat/q9-datasets-queue` | 2026-12-22 | After Q3, Q5; ADR-052, coupling map 1.32.0 | P0 | api, worker |
| Q10 | Platform operations as jobs and worker schedules (doctor, syncs, release decisions; usage collection and checks off the API threads) | Lead | done #181 | `feat/q10-platform-ops-jobs` | 2026-12-21 | Ops revision ops_0002; coupling map 1.29.0; after Q3; doctor and gateway-check routes as jobs wait for Q5/Q6 | P0 | worker |
| Q11 | Chat turns continue in the worker when the person leaves | Lead | done #200 | `feat/q11-chat-worker` | 2026-12-22 | After Q3, Q5; ADR-053, coupling map 1.33.0 | P0 | worker, api |
| Q12 | Module boundaries in CI (import contracts), OpenAPI-typed web client, per-module CLAUDE.md/AGENTS.md/Copilot instructions, *Area* on the board | Lead | done #174 | `feat/q12-module-boundaries` | 2026-12-21 | ADR-049; after Q0 | P0 | core, api, web, docs |
| Q13 | Physical layout `packages/core`, `services/api`, `services/worker`, `services/web`; split playbook rehearsed | Lead | open | – | 2026-12-20 | Freeze window like X-17; after Q6-Q11 and the PF items | P0 | core, api, worker, web |
| Q14 | Acceptance: nothing blocks, restart and worker-kill survival, 1 vs 3 workers, numbers in `docs/metrics.md` | Lead | done #201 | `feat/q14-jobs-acceptance` | 2026-12-22 | After Q6-Q11 | P0 | docs |
| X-65 | Update the architecture (AWS + Databricks + Kong) with this week's changes: Postgres with pgvector and PgQueuer, worker service, three modules, performance plan | Lead | done #170 | `docs/x-65-architecture-update` | 2026-12-21 | Monday 2026-12-21; `docs/architecture/` | P0 | docs |
| AC12 | Test the complete access-control package once as a Databricks App, then stop everything | Lead | open | – | 2026-12-20 | After AC1-AC11; Lead's OK; AC1-AC11 are local only | P0 | api |
| US12 | Next phase: Python scorers written by the studio from the user's description, approved, run only in evaluation jobs | TL | open | – | 2026-12-20 | Starts once every P0 and P1 item of the team is done | P2 | core |
| AG1 | Six questions for the client's Kong team (licence, version, Redis, Admin API, logs, other tools) | Lead | blocked: questions sent to the client's Kong team; answers expected first week of January 2027 | – | 2026-12-22 | AG5 waits for the answers | P1 | docs |
| AG5 | Budgets counted by Kong, using the stop of AG7 | Lead | open | – | 2026-12-20 | Revision 0031; after AG1, AG7, B3; needs the AI Gateway Enterprise licence | P1 | core |
| AG6 | Later: automated prompt delivery to agents, with the client's team | SDE3 | open | – | 2026-12-20 | With the client's team | P1 | docs |
