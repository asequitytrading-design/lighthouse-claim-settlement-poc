# 2026-12-15 (Lead: US8 studio golden-data drafting)

- The studio proposes golden records and edge cases (six scenarios) from a sample or a saved dataset. They come back
  like a reviewed upload; the developer picks and saves them. API only; the page is US9.
- New: prompt `studio_dataset_draft`, its evaluation spec and 12 golden requests. Both studio drafters now limit the
  length of a model answer. ID numbers that start with 000 count as invented in the upload review.
- After a pull, `python3 scripts/setup_local.py` registers the prompt. A person evaluates and approves it before the
  studio drafts records.
- Local result with `claims-medium` and the local judge: 12 requests, gates 100 %, combined 96.7 %, one judge error, READY FOR
  HUMAN REVIEW. Drafted and saved one golden set live. Not run on Databricks.
