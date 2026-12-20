# 2026-12-15 (Lead: US5 evaluation configurations)

- A configuration fixes dataset version, scorers, prompt versions and models; runs use exactly that plus the
  mandatory gates and the safety judge, from the Configurations tab or `lighthouse eval --config`.
- Revision 0015 (`eval_config`; `eval_run.config_id`, `scorers`).
- A run of a configuration is approval evidence only while its scorers are approved and nothing it fixes
  about the rules has changed.
- Fixed: evaluation jobs, run details and traces of another organization could be opened (access enforced).
- Checked on the local stack: 11 cases of `claim_intake_triage` with a custom judge, `claims-small` and
  `claims-judge` through Kong. Not run on Databricks. A use case made in the app needs US6 to have a dataset
  locally.
