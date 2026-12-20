# 2026-12-14 (Lead: X-14 admin menu and panel clean-up)

- *Admin* is one entry in the panel footer that opens an overlay menu (closes on a choice, a click
  outside or Escape; also in the collapsed rail). It is shown only to people holding an admin
  permission: Access & roles for `org.member.manage`, `org.settings.manage` or `access.audit.view` (org
  admins, auditors, superadmins), Organizations for `org.manage`/`org.create` (superadmins). The same
  rules apply when a page is opened by URL (`permits()` in `Sidebar.tsx`; falls back to Home). Doctor
  and Environments are no longer listed (`/#doctor`, `/#environments` still open them); Developer guide
  moved to Operate below Observability. Tested: `npm run build`, browser check for six personas
  (developer, reviewer, viewer: no Admin; auditor and org admin: Access & roles; platform admin: both),
  no console errors. Not tested: Databricks (AC12).
