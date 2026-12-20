# 2026-12-14 (AC planned: access control, Lead)

- Brainstorm with the Lead: one enterprise per deployment with many organizations (business units);
  row-level `org_id` isolation; superadmins manage but never approve; org admins and reviewers approve
  within their org, never their own work; default org **AgenticPlatform** holds everything existing;
  dev login + Keycloak to prove OIDC locally. Target: AWS + Databricks + Kong (app on ECS/EKS,
  Aurora for platform data, Databricks as the engine). Build and test locally only; one Databricks
  App test of the complete package at the end (AC12). ER on both architecture pages updated. Spec `docs/spec-access-control.md`; items AC0-AC12 on
  the board (owners proposed: Lead AC1/AC6/AC7/AC11, SDE3 AC2/AC5/AC8, TL AC3/AC4/AC9/AC10);
  ADR-027, revision 0010 and coupling map 1.5.0/1.6.0 claimed. R4 superseded.
