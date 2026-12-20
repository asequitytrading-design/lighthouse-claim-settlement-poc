# 2026-12-15 (Lead: X-19 client zip)

- The client zip builds again: five made-up examples in the access page and tests now use `example.com`. The scan rules
  did not change.
- A test runs the scan on the repository, so CI refuses a new example the zip would refuse. Use `example.com`.
- The zip now ships `app.yaml` (placeholders only): the Databricks Apps **Deploy** button reads it. The tests pass inside
  the zip; three checks that read repository-only files are skipped there.
- No client release was made. The next one still needs a current seed pack (`platform seed export`).
