# 2026-12-01 (Workspace v2 plan; `dev` branch and branch rules)

- Compared the mock's navigation (Workspace / Build / Operate) with the app; decisions per page in
  the spec (Track A).
- Planned the Unity Catalog removal around Kong and Lakebase (Track B), the setup doctor (Track C)
  and the admin-access register (Track D); 22 work items in 4 phases with role owners and sizes.
- Created `dev` from `main`, made it the default branch, added rulesets and the source-branch check
  (`.github/workflows/branch-policy.yml`); CI tests also run on pushes to `dev`.
