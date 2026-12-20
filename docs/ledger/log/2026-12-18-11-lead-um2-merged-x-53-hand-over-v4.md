# 2026-12-18 (Lead: UM2 merged, X-53 hand-over v4)

- **UM2 merged (#153, SDE3).** Reviewed by the Lead's assistant: one must-fix fixed on the branch before merge (an org admin of Platform Team could suspend, edit or remove a superadmin; now superadmins only, test added). Follow-up for SDE3 (should fix): hide the edit and suspend icons on superadmin rows for org admins. **After pulling:** `python3 scripts/setup_local.py` (revision 0035), restart the app. UM3 (TL) and UM4 (SDE3) can start.
- **X-53:** hand-over zip v4 (UM1, UM2, the Copilot kit) in `handover/releases/`; v3 kept.
