# 2026-12-15 (Lead: US7 studio agent core)

- The studio drafts a rubric criterion or an LLM judge from the developer's words, checks it, repairs it at most
  twice, or says why it cannot. It saves nothing. API only; the page is US9.
- New: prompt `studio_scorer_draft`, its evaluation spec and 12 golden requests, permission `studio.use`
  (developers, org admins), usage activity `studio`.
- After a pull, `python3 scripts/setup_local.py` registers the prompt. It must be evaluated and approved by a person
  before the studio drafts.
- Local result with `claims-medium` and the local judge: 12 requests, gates 100 %, combined 94.4 %, READY FOR HUMAN REVIEW.
  Saved and checked one draft live. Not run on Databricks.
