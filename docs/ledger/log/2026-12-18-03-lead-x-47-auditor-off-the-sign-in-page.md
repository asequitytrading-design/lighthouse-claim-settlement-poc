# 2026-12-18 (Lead: X-47 auditor off the sign-in page)

- The local sign-in page no longer lists *Compliance Auditor* (Lead's request for the demo): `hidden: true` on the persona in `config/access/dev_personas.yaml`. The role and its group mapping stay; tests and scripts still sign in with the key `auditor`. To offer it again, remove `hidden: true`.
- **After pulling:** restart the app. No revision.
