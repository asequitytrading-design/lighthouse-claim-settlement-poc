# 2026-12-15 (Lead: X-3 linters)

- CI check `test` now also runs `ruff check .`, ESLint and the UI build, so it blocks a merge. After a pull:
  `python -m pip install -e '.[dev,platform,app]'` and `npm ci` in `apps/lighthouse_demo/web`.
- Found and fixed: `api/identity.py` could not be read by Python 3.10 and 3.11, which the project supports.
- Rules catch mistakes, not layout. React's 40 dependency warnings are shown but do not fail. Formatting is now X-17.
