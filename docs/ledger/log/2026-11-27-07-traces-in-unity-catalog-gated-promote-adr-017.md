# 2026-11-27 (traces in Unity Catalog, gated promote; ADR-017)

- Traces stored in UC tables `workspace.dev_<user>_lighthouse.lh_<experiment>_*` via
  `tracking.activate_experiment` (table-prefix form; schema form disabled on Free Edition).
- New bundle experiment `lighthouse-claim-settlement-poc-uc-dev` (old one is an archive: an
  experiment with traces cannot be linked). Live: drafts and v4 evaluated READY, all recording DONE.
- Notebook 05 step 9: promotes only when registered + READY + no gate failed + score >= 80%;
  running it is the human approval. Not run by Claude.
- Prompts tab on Databricks lists prompts by the selected catalog/schema (filters unsupported).
