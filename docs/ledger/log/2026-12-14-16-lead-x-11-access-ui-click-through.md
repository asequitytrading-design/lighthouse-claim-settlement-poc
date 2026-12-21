# 2026-12-14 (Lead: X-11 access UI click-through)

- Clicked through the signed-in pages in headless Chrome (enforce, local Postgres) as developer, org
  admin and superadmin: buttons and pages match the role table. Fixed what it found (X-11): data was
  requested before sign-in (401s), a superadmin's Home showed "Your role does not allow this"
  (published-prompt list now needs `registry.view`), Playground and *Test in Playground* hidden
  without `playground.run`. After the fix: no failed requests or console errors.
