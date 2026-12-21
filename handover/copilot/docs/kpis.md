# KPIs

Each feature or fix adds or updates its KPI here.

| KPI | Definition | Unit | Collection point | Target | Owner |
|---|---|---|---|---|---|
| Pull requests ready on first review | Ready pull requests whose description carries the all-✅ `check_before_pr.py` summary and whose first CI `test` run passes | % | pull request description, first `test` run | 100 % | maintainers |
| Must-fix findings found before merge | Must-fix findings raised in a teammate's `review-pr` divided by all must-fix findings (including those found at merge) | % | pull request reviews | ≥ 90 % | maintainers |
