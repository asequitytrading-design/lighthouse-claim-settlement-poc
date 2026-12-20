# 2026-12-16 (Lead: X-25 several prompts in one use case)

- `use_case:` in an evaluation spec: specs with the same value share one use case and one MLflow experiment. The studio's two
  prompts are `use_case_studio`. Fingerprints and approvals are unchanged.
- After the pull run `python3 scripts/setup_local.py`: it applies revision 0018 and syncs the experiments (the newest of the two
  earlier studio experiments is renamed and keeps its runs; the other stays readable).
- Local stack only, not run on Databricks. Open: several prompts in a use case created in the app.
