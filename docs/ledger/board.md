# Work board

Who has what. Rules: `docs/ledger/README.md` and `docs/rules/team-workflow.md`. One table; `pr-ready` reads it.
Statuses: `open`, `claimed`, `in review #<pr>`, `done #<pr>`, `blocked: <reason>`, `dropped: <reason>`.
*Priority* (set by the Lead): `P0` now, `P1` next, `P2` later, `–` for closed rows; work goes P0 first.
*Area* (last column, Q12): the module(s) a row touches, `core`, `api`, `worker`, `web`, `docs` (comma list; `–` on dropped rows).
The board keeps the active rows and the ten newest closed ones; older closed rows are in `archive/`
(`python3 scripts/ledger.py archive`, `python3 scripts/ledger.py find <item>`). Phase 2-3 items of
`docs/spec-workspace-v2.md` (B4-B9, B7a, D1, E1) were dropped with S1, S2, B1, B2, B10 on 2026-12-20 (X-60).

**Next free:** ADR-054, revision 0038, ops revision ops_0004, coupling map 1.39.0 (claim them in the item's *Notes*).

| Item | What | Owner | Status | Branch | Updated | Notes | Priority | Area |
|---|---|---|---|---|---|---|---|---|
| X-70 | Deploy fixes found on a Databricks deploy: an empty `LIGHTHOUSE_FEATURES` app setting is refused (every deploy with the default features fails), and `handover/` (client zips, Copilot kit) is uploaded with the app's code | Lead | done #209 | `fix/x-70-deploy-settings` | 2026-12-23 | Coupling map 1.36.0. Bug; found validating PF7 on the Lead's workspace; before the client's deploy | P0 | core |
| X-71 | Lakebase access for the app: one command (`lighthouse platform lakebase grant-app`) and a setup step (notebook 00, runbook) that create the app's service principal as a Lakebase role and give it the app's schemas (`lighthouse_app`, `lighthouse_ops`), so the app can keep conversations and jobs there | Lead | done #211 | `fix/x-71-lakebase-app-role` | 2026-12-23 | Coupling map 1.38.0. Bug; found deploying PF7 on the Lead's workspace (the app fell back to SQLite: no role); before the client's deploy | P0 | core |
| X-72 | Client hand-over v9: the Copilot setup guide and skill gain the Lakebase access step (X-71) and the conversation-store check; readable name "Lighthouse POC" (README, package description, zip `lighthouse-poc-v9.zip`, release notes) | Lead | done #212 | `feat/x-72-handover-v9` | 2026-12-23 | The Lead ships v9 to the client today; identifiers keep the old name (bundle, experiment paths, repository) | P0 | core |
| X-73 | Web UI file serving hardened: only the built UI's own files are served; tests for unusual paths | Lead | open | – | 2026-12-23 | Code review 2026-12-23. Security; do first | P0 | api |
| X-74 | Load balancer sign-in (`oidc_header`): a required setting names the trusted load balancer, checked at start and at every sign-in | Lead | open | – | 2026-12-23 | Code review 2026-12-23. Security; before any deploy behind a load balancer; new field in `docs/required-config.md` | P0 | core |
| X-75 | CSRF protection also covers the request that starts a session (proxy sign-in providers) | Lead | open | – | 2026-12-23 | Code review 2026-12-23. Security; before any deploy behind a sign-in proxy | P0 | api |
| X-76 | Recent traces filtered by the active organization, cache included | Lead | open | – | 2026-12-23 | Code review 2026-12-23. Security; rule: lists filter with `scope_of(request)` before paging | P0 | api |
| X-77 | Evaluation check verifies the dataset's use case and organization, as the dataset routes do | Lead | open | – | 2026-12-23 | Code review 2026-12-23. Security; reuse `dataset_of` | P0 | api |
| X-78 | Non-decision guardrail covers negated, adverb and entitlement wording, and judges a disclaimer per clause; tests with those sentences | Lead | open | – | 2026-12-23 | Code review 2026-12-23. Safety rule: the assistant never decides a claim | P0 | core |
| X-79 | A retired prompt version cannot be approved or published again (`publish` and `decide`) | Lead | open | – | 2026-12-23 | Code review 2026-12-23. ADR-037 | P0 | core |
| X-80 | Approval evidence must be complete: refuse a run on part of the golden set, or with required judges missing or failed | Lead | open | – | 2026-12-23 | Code review 2026-12-23. ADR-009; the run records the golden set's full size | P0 | core |
| X-81 | Golden dataset edits never lose records: a failed write leaves the old records in place | Lead | open | – | 2026-12-23 | Code review 2026-12-23. `dataset_service.edit` deletes before it writes | P0 | core |
| X-82 | Chat: after browser Back the next message goes to the conversation on screen; late answers of another one are ignored | Lead | open | – | 2026-12-23 | Code review 2026-12-23. `ChatView.tsx` | P1 | web |
| X-83 | Open chat replies no longer hold API threads: async `follow_turn`, fewer store reads, ends when its job has failed | Lead | open | – | 2026-12-23 | Code review 2026-12-23. `services.py`; measure with 40+ open replies | P1 | api |
| X-84 | Cancel keeps working after a brief database error: the worker's cancel watcher logs it and goes on | Lead | open | – | 2026-12-23 | Code review 2026-12-23. `runner.py` `_watch_cancel` | P1 | worker |
| X-85 | Retired use case check off the event loop and after the access check | Lead | open | – | 2026-12-23 | Code review 2026-12-23. `retired_use_cases_are_read_only` | P1 | api |
| X-86 | People file check and import off the event loop | Lead | open | – | 2026-12-23 | Code review 2026-12-23. `access_people.import_people` | P1 | api |
| X-87 | Running a saved configuration queues all of its evaluations or none | Lead | open | – | 2026-12-23 | Code review 2026-12-23. `configurations.run`; one transaction or a room check first | P1 | api |
| X-88 | Error details mask secrets in JSON and dictionary form too | Lead | open | – | 2026-12-23 | Code review 2026-12-23. `error_details.py`; tests for both forms | P2 | api |
| PF8 | Access store on Lakebase (sessions, principals, bindings, audit), only if PF9's interim numbers miss the targets | TL | open | – | 2026-12-20 | ADR-047, revision 0036, coupling map 1.24.0; gated (PD-5) | P0 | core |
| PF9 | Before/after benchmark on the client's workspace (probe, app service principal's query history) | Lead | open | – | 2026-12-20 | After PF0 in a hand-over zip; again after PF1-PF6; decides PF8 | P0 | docs |
| Q3b | Worker on Databricks (follow-up of Q3, review of #177): bundle deployment of the worker, the hosting test on the enterprise workspace (ADR-048's open row), Databricks profiles switched to `ops_store.kind: lakebase`, and whether Lakebase's pooler passes NOTIFY (Q4) | Lead | done #183 | `feat/q3b-worker-databricks` | 2026-12-23 | After Q3 (#177); Databricks only with the Lead's OK; coupling map 1.37.0; hosting test passed on a Free Edition workspace (2026-12-23) | P1 | worker |
| Q6 | Evaluations on the queue (replaces `api/jobs.py`), traces as a follow-up job, survive restarts | Lead | done #192 | `feat/q6-evals-queue` | 2026-12-22 | ADR-050; ops revision ops_0003; coupling map 1.31.0; after Q3, Q5 | P0 | api, worker |
| Q7 | Playground runs on the queue; results kept and reopenable | Lead | done #195 | `feat/q7-playground-queue` | 2026-12-22 | After Q3, Q5 | P0 | api, worker, web |
| Q8 | Studio drafting, scorer trial and check, first test on the queue | Lead | done #198 | `feat/q8-studio-queue` | 2026-12-22 | After Q3, Q5 | P0 | api, worker |
| Q9 | Datasets and imports on the queue (upload, preview, golden adopt, people file, seed import) | Lead | done #199 | `feat/q9-datasets-queue` | 2026-12-22 | After Q3, Q5; ADR-052, coupling map 1.32.0 | P0 | api, worker |
| Q11 | Chat turns continue in the worker when the person leaves | Lead | done #200 | `feat/q11-chat-worker` | 2026-12-22 | After Q3, Q5; ADR-053, coupling map 1.33.0 | P0 | worker, api |
| Q13 | Physical layout `packages/core`, `services/api`, `services/worker`, `services/web`; split playbook rehearsed | Lead | open | – | 2026-12-20 | Freeze window like X-17; after Q6-Q11 and the PF items | P0 | core, api, worker, web |
| Q14 | Acceptance: nothing blocks, restart and worker-kill survival, 1 vs 3 workers, numbers in `docs/metrics.md` | Lead | done #201 | `feat/q14-jobs-acceptance` | 2026-12-22 | After Q6-Q11 | P0 | docs |
| AC12 | Test the complete access-control package once as a Databricks App, then stop everything | Lead | open | – | 2026-12-20 | After AC1-AC11; Lead's OK; AC1-AC11 are local only | P0 | api |
| US12 | Next phase: Python scorers written by the studio from the user's description, approved, run only in evaluation jobs | TL | open | – | 2026-12-20 | Starts once every P0 and P1 item of the team is done | P2 | core |
| AG1 | Six questions for the client's Kong team (licence, version, Redis, Admin API, logs, other tools) | Lead | blocked: questions sent to the client's Kong team; answers expected first week of January 2027 | – | 2026-12-22 | AG5 waits for the answers | P1 | docs |
| AG5 | Budgets counted by Kong, using the stop of AG7 | Lead | open | – | 2026-12-20 | Revision 0031; after AG1, AG7, B3; needs the AI Gateway Enterprise licence | P1 | core |
| AG6 | Later: automated prompt delivery to agents, with the client's team | SDE3 | open | – | 2026-12-20 | With the client's team | P1 | docs |
