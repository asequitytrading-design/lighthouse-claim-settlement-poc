# 2026-12-14 (Lead: AC5 enforcement)

- AC5 built locally: a permission on every route (`api/permissions.py`, coverage test both ways), the
  route guard (resource org and owner from `org_resource`), per-org lists and org assignment of new
  prompts and datasets (`api/org_scope.py`), the principal as recorded user. Tested: cross-org
  isolation, own vs any edits, superadmin and reviewer limits, audit never blocks, Postgres store.
  Left for later items: usage/dashboard org predicates (AC9), conversations (AC10), SoD on authors
  (AC8); local default stays `audit` until AC6 adds the sign-in UI.
