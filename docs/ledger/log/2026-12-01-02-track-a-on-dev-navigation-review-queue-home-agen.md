# 2026-12-01 (Track A on `dev`: navigation, review queue, Home, Agents/Models/Gateway, Traces)

- A1 grouped left panel (#18; A2 included), A3 Review & publish queue (#19, `GET /api/review/queue`),
  A4 Home as landing page (#20), A5 read-only Agents, Models, AI Gateway (#21, config only, no
  outside calls), A6 Observability → Traces (latest 100 MLflow traces, summaries only).
- All tested on the local stack only (profile `local-postgres`, app on port 8788); no Databricks call.
- Found on the local stack: the copilot's live default model `claims-alt-qwen-next` has no local route
  (Agents page warns; KPI "Unrouted defaults"); no local prompt is published (Home shows 0).
- An old app instance from 2026-11-30 still runs on port 8787 with the `databricks` profile; the user
  may stop it (`kill 89382`).
