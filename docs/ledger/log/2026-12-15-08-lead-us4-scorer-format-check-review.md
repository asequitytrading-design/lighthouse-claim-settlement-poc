# 2026-12-15 (Lead: US4 scorer format, check, review)

- Scorer format v1 with examples in the file; built-in gates in code; a scorer is approved only after it got
  its own examples right. Scorers tab on each use case; *Create use case* makes one with its experiment.
- Revision 0014 (check result and note); US5 takes 0015. New permissions `scorer.create`,
  `scorer.version.approve`, `scorer.version.reject`.
- A use case that has scorers cannot be moved to another organization.
- Checked on the local stack: one use case and one judge from creation to approval in Chrome, the judge on
  `claims-judge` through Kong, its MLflow copy without the gateway key. Not run on Databricks.
- Evaluations do not use custom scorers before US5.
