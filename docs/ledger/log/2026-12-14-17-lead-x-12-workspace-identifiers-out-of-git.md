# 2026-12-14 (Lead: X-12 workspace identifiers out of git)

- The catalog, SQL warehouse ID and Lakebase project committed by #38 are placeholders now in
  `config/environments/dev.yaml`, `app.yaml`, `config/workspace.yaml` and notebook 08. Real values live in
  the git-ignored `config/environments/dev.local.yaml` (merged by `scripts/lh_env.py`; start from
  `_local.example.yaml`). `render` fills them in, `clean` puts the placeholders back (a test fails until it
  is run), `deploy` cleans up itself, and `package_release.py` writes the values only into the VM zip
  (plus `dev.local.yaml`). **SDE3:** create `config/environments/dev.local.yaml` before your next render or
  release (values from the Lead, not in git). The old values remain in git history; no history rewrite.
