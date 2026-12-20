# 2026-12-14 (Lead: AC9 org attribution)

- AC9 built locally: `lh_org` tag on every call (default AgenticPlatform), the active org and principal of
  a signed-in request on its calls, `model_invocation` / `gateway_usage` org columns written, Kong
  `X-Lighthouse-Org` header, per-org usage, dashboard and chargeback queries (no new revision: the org
  predicate reads the 0010 columns). Coupling map 1.9.0. Tested offline and on local Postgres. Not
  tested: Unity Gateway tag sync on a workspace (AC12). UI org filter in AC6.
