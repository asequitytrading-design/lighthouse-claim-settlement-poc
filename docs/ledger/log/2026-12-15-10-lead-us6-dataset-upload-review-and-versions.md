# 2026-12-15 (Lead: US6 dataset upload, review and versions)

- Upload a CSV or JSONL sample, say what each column is, pick the records, save v1; later changes are new
  versions. Local profiles now keep datasets in our own tables (`platform.dataset_store: platform`), so a use
  case made in the app can be evaluated locally. No migration.
- Two people changing one version: the second is refused and asked to reload.
- Use cases with datasets stay in their organization.
- Checked on the local stack in the browser: use case, scorer, CSV upload, v1, v2, compare, a configuration run
  (3 cases, `claims-small` through Kong); golden set adopted and used by `lighthouse eval`. Not run on Databricks.
- Follow-up to plan: *Create prompt* for use cases made in the app.
