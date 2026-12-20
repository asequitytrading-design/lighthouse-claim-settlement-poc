# 2026-11-27 (attribution everywhere, notebook 05)

- ADR-015: usage tracker in every gateway client (profile defaults, run, case), judges tagged via
  scorer headers, app calls recorded per run (`tracked_run` in `try_case`, `run_eval`,
  `scripts/evaluate.py`, notebook 01). Revision 0004: `gateway_usage` copy + views on it,
  `model_invocation.activity`; dashboard Activity filter; hourly job
  `lighthouse-platform-usage-sync` (paused in dev mode); CLI `lighthouse platform usage sync`.
- Storage/latency analysis (system.query.history): slow queries were planning on
  `system.ai_gateway.usage` (~2 s each), not missing partitions; views now 4-5× faster.
- Live: `lighthouse try` (claims-small, CSET-STD-001) and `lighthouse eval --limit 2`
  (claims-medium + claims-judge, run `f46ac8081b1e43c494154f94187dc428`, READY) recorded 4 app
  events with activity/run/case/prompt version.
- Notebook `05_prompt_experiments_guide.py` (team guide: registry → draft → try → register
  (optional) → eval vs baseline → MLflow → promote dry run → tracked usage).
