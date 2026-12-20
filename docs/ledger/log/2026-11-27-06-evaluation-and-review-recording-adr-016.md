# 2026-11-27 (evaluation and review recording, ADR-016)

- `experiment_assets.py` (capability-checked) + `platform/eval_records.py` + `PlatformWriter`:
  eval links the prompt version to run and traces, upserts the UC eval dataset
  `<catalog>.<prompt schema>.claim_settlement_review_golden`, registers the 3 judges
  (`databricks:/databricks-gpt-oss-120b`), creates a Review App session (`--review-session`),
  writes `eval_run` + `eval_case_result`; promote logs a HUMAN `lighthouse_release_review`
  assessment and a `release_decision` row.
- Free Edition, live 2026-11-27: all five work. Databricks quirks handled: dataset search
  rejects `filter_string`, dataset tags not supported, search results must be re-fetched by name
  to update; judge registration needs `databricks:/` models; labeling sessions need a schema.
- Notebook 05 live: v4 registered, run `dfaf84fb...` BLOCKED (hard gate pass 0.83), 67 UC rows,
  review session created; promote dry run refused (correct). Real promote left to the user.
