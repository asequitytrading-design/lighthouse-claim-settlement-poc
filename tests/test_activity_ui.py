"""Q5: Activity in the UI. The behaviour (the job book, finish notices, the live feed with PF2's polling fallback) is
tested with Node's test runner in `apps/lighthouse_demo/web/src/lib/activity.test.ts` (`npm test`); these checks keep
the components on those parts and on the project's rules (one poller per list, cancel asks first, the page behind its
feature and permission)."""

from __future__ import annotations

import re
from pathlib import Path

from lighthouse_poc.api.permissions import ROUTES
from lighthouse_poc.features import API_PREFIXES

SRC = Path(__file__).resolve().parents[1] / "apps" / "lighthouse_demo" / "web" / "src"


def _src(path: str) -> str:
    """The source with whitespace removed, so the formatter's line breaks do not matter."""
    return re.sub(r"\s+", "", (SRC / path).read_text(encoding="utf-8"))


def test_the_activity_page_has_its_feature_and_permission_and_every_route_it_reads_is_declared():
    sidebar = _src("components/Sidebar.tsx")
    assert 'activity:"activity"' in sidebar and 'activity:"job.view"' in sidebar
    assert API_PREFIXES["activity"] == ("/api/jobs",)
    for path in (
        "/api/jobs",
        "/api/jobs/summary",
        "/api/jobs/stream",
        "/api/jobs/{job_id}",
        "/api/jobs/{job_id}/impact",
    ):
        assert ("GET", path) in ROUTES, path
    assert ("POST", "/api/jobs/{job_id}/cancel") in ROUTES


def test_cancelling_a_job_asks_first_with_the_servers_impact():
    activity = _src("components/Activity.tsx")
    calls = [m.start() for m in re.finditer(r"jobsApi\.cancel\(", activity)]
    assert calls, "the Activity page cancels jobs"
    for start in calls:
        before = activity[:start]
        assert before.rfind("onConfirm={") > before.rfind("<ConfirmDialog") > -1, "cancel only inside a ConfirmDialog"
    assert activity.count("check={()=>jobsApi.cancelImpact(") == activity.count("<ConfirmDialog")


def test_the_evaluation_list_is_read_by_one_provider_only():
    """Q5 replaces the evaluation-only provider's polling: `ActivityProvider` reads `/api/evals/jobs` (PF2's rules) and
    `JobsProvider` takes the list from it, so the list is never asked for twice."""
    assert "api.evalJobs()" in _src("components/Activity.tsx")
    eval_jobs = _src("components/EvalJobs.tsx")
    assert "api.evalJobs()" not in eval_jobs and "useActivity()" in eval_jobs
    assert "jobsPollDelay" not in eval_jobs


def test_the_doctor_page_follows_its_run_as_a_job():
    doctor = _src("components/DoctorPage.tsx")
    assert "useJob(jobId)" in doctor and "<RunningInBackground" in doctor and "started(r)" in doctor


def test_the_header_carries_the_tray_and_only_the_provider_opens_the_live_stream():
    app = _src("App.tsx")
    assert "<ActivityTray" in app and "<ActivityProvider" in app
    offenders = [
        str(p.relative_to(SRC))
        for p in SRC.rglob("*.ts*")
        if "generated" not in p.parts and "EventSource(" in p.read_text(encoding="utf-8")
    ]
    assert offenders == ["components/Activity.tsx"], offenders
