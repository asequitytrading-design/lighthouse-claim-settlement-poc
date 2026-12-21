# 2026-12-14 (Lead: AC10 org-scoped agents and conversations)

- AC10 built locally: agents carry their org (list and chat refuse other orgs when enforced),
  conversations carry principal and org in both session stores (old stores migrate in place) and are
  private when enforced, service principals created by org admins and used by the CLI by ID. Tested:
  offline, SQLite and Postgres session stores, platform Postgres. Not tested on Lakebase (AC12).
