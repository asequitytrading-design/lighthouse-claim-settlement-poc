# 2026-12-15 (Lead: release `dev` → `main`)

- #62 merged into `main` with a merge commit (`a409b83`), using the admin override (the Lead's explicit OK
  for #62). It brings AC0-AC11 and AC13 (access control), the Agent Registry (revision 0009), X-10-X-14 and
  the workspace-config changes. Before deploying `main` anywhere, apply revisions 0009-0011 to the target
  first. Deploy on push to `main` stays off; nothing was run on Databricks (AC12 still waits for the Lead's OK).
