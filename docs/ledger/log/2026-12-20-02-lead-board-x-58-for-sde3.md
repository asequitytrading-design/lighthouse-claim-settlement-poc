# 2026-12-20 (Lead: board, X-58 for SDE3)

- **UM4 merged (#160).** The UM series (UM0-UM4) is done. **After pulling:** `python3 scripts/setup_local.py` (UI build); no migration.
- **Planned X-58 (SDE3):** the UM2 follow-up from the #153 review, until now only in the Progress log. On *People*, an org admin still sees the edit, suspend and reactivate icons on a superadmin's row, although the API refuses those changes (superadmins only). Hide them, or show them disabled with the reason, for anyone without `access.grant.any`; add a UI test.
