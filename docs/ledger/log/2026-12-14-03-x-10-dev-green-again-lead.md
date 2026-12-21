# 2026-12-14 (X-10: `dev` green again, Lead)

- #38 merged with `test` failing (11 tests). Fixed in X-10: `platform/access_check.py` back to its
  `CHECKS`/`run_only` version (notebook 07 runs one check per cell; "the setup never creates a
  catalog" wording), `config/features.yaml` ships every tab on (`docs/feature-flags.md`), `app.yaml`
  regenerated from `config/environments/dev.yaml` (host unset), docker-environment test sets a
  placeholder host. 616 passed, 8 skipped locally.
