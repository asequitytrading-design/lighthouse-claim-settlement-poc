# 2026-12-14 (Lead: AC8 separation of duties)

- AC8 built locally: author principal tag on registered versions, SoD check on decision and publish
  (API) and `lighthouse promote` (CLI, `LIGHTHOUSE_USER`), release decision carries org, author and
  reviewer principal IDs. Tested: author refused, another reviewer and an org admin approve, author may
  reject, audit records would-deny, CLI refuses the author, Postgres store. Not covered: versions
  registered before AC8 (no author tag), dataset editors (later item).
