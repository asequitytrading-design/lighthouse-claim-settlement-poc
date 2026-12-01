<!-- One planned item per pull request. Title: `<item>: <what changed>`. Base: `dev` (only `dev` goes to `main`). Open as a draft at your first push. -->

**Item:** <!-- e.g. C1, from docs/spec-workspace-v2.md; or X-<n> --> · **Owner:** <!-- Lead / TL / SDE3 -->

## What changed

## How it was tested
<!-- Say what was not tested, e.g. "local stack only, not run on Databricks". -->

## Checklist
- [ ] Work board row (`docs/ledger.md`): `in review #<this PR>` while open, `done #<this PR>` before merge; shared numbers (ADR, revision) in Notes
- [ ] `pytest` passes; `tests/test_postgres_platform.py` if platform SQL changed; `npm run build` if UI changed
- [ ] KPIs in `docs/metrics.md`; demo scripts if UI wording or flow changed; ADR if a major decision
- [ ] Spec status marker updated
- [ ] No secrets, client data, people's names, workspace hosts or IDs
- [ ] No Databricks deploy, migration or start without the Lead's OK
