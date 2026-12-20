# 2026-12-15 (Lead: US3 scorer files and versions)

- `ScorerStore` port (coupling map 1.10.0): local folder, S3, Unity Catalog volume, chosen in the profile.
  Files are written once, outside git and the package; tables `scorer` and `scorer_version` (revision
  0013) hold the key, SHA-256, author and status.
- Local folder and local Postgres tested for real; S3 and the volume with fakes only. Databricks profiles
  start at `scorer_store: none` until US10.
- Groundwork only: nothing in the app uses it before US4 (format, review, Scorers tab).
