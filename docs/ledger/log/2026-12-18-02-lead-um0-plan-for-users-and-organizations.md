# 2026-12-18 (Lead: UM0 plan for users and organizations)

- Update after the Lead's review: the default superadmin is named in the spec (name only; no e-mail or other personal data); role checkboxes confirmed; **UM4** added: moving a person to another organization, superadmins only (UM-D12).
- Spec `docs/spec-user-org-management.md`: the Lead's requirements, eleven decisions (one home organization per person; people added before first sign-in, linked by a verified e-mail; unique e-mail addresses and organization names; Platform Team locked; who manages whom; suspend, not delete; groups never move people; CSV only into the admin's own organization), the security and accessibility checks, and per item what to build, the tests and *Done when*.
- Board: UM1 (TL), UM2 (SDE3), UM3 (TL, after UM2). Claimed: revision 0034 (UM1), revision 0035 and ADR-044 (UM2).
- The default superadmin's e-mail is set per environment in `LIGHTHOUSE_BOOTSTRAP_SUPERADMINS`, never in git.
