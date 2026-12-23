"""PF2: polling in the UI goes through the poller (no bare timers), and its unit tests run in every check.

The behaviour itself (idle, hidden tab, active job, slow response, failures) is tested in
`apps/lighthouse_demo/web/src/lib/poller.test.ts` with Node's test runner (`npm test`).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "apps" / "lighthouse_demo" / "web"
SRC = WEB / "src"


def test_job_polling_has_no_bare_timers() -> None:
    """Since Q6 evaluations are queue jobs: the live feed follows them (lib/jobFeed.ts, PF2's poller as its fallback),
    so neither the evaluation screens nor the Activity provider poll on their own. The run's traces are asked again
    by PF2's rules only while their job loads them."""
    eval_jobs = (SRC / "components" / "EvalJobs.tsx").read_text()
    activity = (SRC / "components" / "Activity.tsx").read_text()
    evals = (SRC / "components" / "Evals.tsx").read_text()
    for text in (eval_jobs, activity, evals):
        assert "setInterval" not in text, "poll with usePolling (src/lib/usePolling.ts), not setInterval"
    assert "usePolling(" not in eval_jobs and "usePolling(" not in activity
    assert evals.count("usePolling(") == 1 and "(loading ? ACTIVE_POLL_MS : null)" in evals  # traces while loading
    assert "jobsPollDelay(" in (SRC / "lib" / "jobFeed.ts").read_text()


def test_no_interval_polling_anywhere_in_the_ui() -> None:
    offenders = [
        str(p.relative_to(WEB))
        for p in SRC.rglob("*.ts*")
        if "generated" not in p.parts and re.search(r"\bsetInterval\(", p.read_text())
    ]
    assert offenders == [], f"use the poller (src/lib/poller.ts) instead of setInterval: {offenders}"


def test_evaluations_page_watches_the_job_list() -> None:
    assert "useWatchJobs();" in (SRC / "components" / "Evals.tsx").read_text()


def test_poller_tests_run_in_every_check() -> None:
    package = json.loads((WEB / "package.json").read_text())
    assert "tsc -p tsconfig.test.json" in package["scripts"]["test"]  # the tests are type-checked too
    assert "--test" in package["scripts"]["test"]
    assert package["engines"]["node"] == ">=22.6"  # --experimental-strip-types
    assert "allowImportingTsExtensions" in (WEB / "tsconfig.test.json").read_text()
    assert (SRC / "lib" / "poller.test.ts").exists()
    assert '"npm", "test"' in (ROOT / "scripts" / "check_before_pr.py").read_text()
    in_repository = (ROOT / "handover" / "copilot").exists()  # the hand-over zip ships the kit's CI as its own
    workflows = (
        (".github/workflows/databricks-bundle.yml", "handover/copilot/.github/workflows/ci.yml")
        if in_repository
        else (".github/workflows/ci.yml",)
    )
    for workflow in workflows:
        assert "npm test" in (ROOT / workflow).read_text(), workflow
