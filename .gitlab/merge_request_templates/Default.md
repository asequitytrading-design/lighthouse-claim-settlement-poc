<!-- Easiest: /next-item, /build-item, /ready-for-review (.claude/skills/README.md). One planned item per merge request. Title: `<item>: <what changed>`. Target: `dev` (only `dev` goes to `main`). Open as a draft at your first push. Keep "How it was tested" at the top: a long description is cut short in the pipeline. -->

**Item:** <!-- e.g. C1; or X-<n> --> · **Owner:** <!-- Lead / TL / SDE3 / DevOpsTL / DevOps / FSDTL / FSD -->

## How it was tested
<!-- Paste the summary that `python3 scripts/check_before_pr.py` prints (all ✅) before you mark this ready for review.
     Say what was not tested, e.g. "local stack only, not run on Databricks". -->

## What changed

## Checklist
- [ ] Work board row (`docs/ledger/board.md`): `in review !<this MR>` while open, `done !<this MR>` before merge; shared numbers (ADR, revision) in Notes
- [ ] `python3 scripts/check_before_pr.py` passes on this branch and its summary is above
- [ ] KPIs in `docs/metrics.md`; demo scripts if UI wording or flow changed; ADR if a major decision
- [ ] Spec status marker updated
- [ ] No secrets, client data, people's names, workspace hosts or IDs
- [ ] No Databricks deploy, migration or start without the Lead's OK
- [ ] Approved by a teammate with `/review-pr` before asking the Lead to merge
