# 2026-12-18 (Lead: X-46 icon actions and confirmations)

- Edit, share, clone, retire, archive, delete, remove and revoke are icon buttons everywhere (`IconButton`), named on hover, on focus and for screen readers. The words stay inside dialogs.
- Every retire, archive, delete, remove and revoke asks first (`ConfirmDialog`) and shows what stands in the way and what else changes (`GET .../impact`, `impact.py`). Before, revoking a role, removing a group mapping, suspending an organization, deleting a conversation and ending a share happened at the first click.
- A prompt scorer version that a saved configuration uses is no longer retired; before, the configuration silently stopped working.
- **New pages follow the same rule**: CLAUDE.md, `docs/brand-guidelines.md` and `tests/test_brand_rules.py`, which fails otherwise.
- **After pulling:** `python3 scripts/setup_local.py` (UI build), then restart the app. No revision.
