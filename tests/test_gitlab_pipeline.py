"""GL4: the GitLab pipeline runs the same checks as GitHub, and `pr-ready` reads GitLab's values."""

import importlib.util
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(not (ROOT / ".gitlab-ci.yml").exists(), reason="not part of the client hand-over")

SUMMARY = "Checked with `python3 scripts/check_before_pr.py`\n- ✅ ruff\n- Not run: Databricks"


def _script():
    spec = importlib.util.spec_from_file_location("gitlab_pr_ready", ROOT / "scripts" / "gitlab_pr_ready.py")
    module = importlib.util.module_from_spec(spec)
    path = list(sys.path)
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path[:] = path
    return module


def _problems(title="GL9: a change", body=SUMMARY, status="done !7", labels=""):
    script = _script()
    env = script.values(
        {
            "CI_MERGE_REQUEST_TITLE": title,
            "CI_MERGE_REQUEST_DESCRIPTION": body,
            "CI_MERGE_REQUEST_IID": "7",
            "CI_MERGE_REQUEST_LABELS": labels,
        },
        ["docs/x.md"],
    )
    return script.pr_ready_check.problems(
        env["PR_TITLE"],
        env["PR_BODY"],
        int(env["PR_NUMBER"]),
        env["PR_DRAFT"] == "true",
        script.json.loads(env["PR_LABELS"]),
        f"| GL9 | what | Lead | {status} |",
        ["docs/x.md"],
        mark=env["PR_NUMBER_MARK"],
    )


def test_a_ready_merge_request_passes():
    assert _problems() == []


def _run(monkeypatch, tmp_path, title="GL9: a change", body=SUMMARY):
    """The job as GitLab runs it, with a board on which GL9 is done."""
    script = _script()
    (tmp_path / "docs" / "ledger").mkdir(parents=True)
    (tmp_path / "docs" / "ledger" / "board.md").write_text("| GL9 | what | Lead | done !7 |\n", encoding="utf-8")
    env = {
        "CI_MERGE_REQUEST_TITLE": title,
        "CI_MERGE_REQUEST_DESCRIPTION": body,
        "CI_MERGE_REQUEST_IID": "7",
        "CI_MERGE_REQUEST_DIFF_BASE_SHA": "base",
    }
    monkeypatch.setattr(script.os, "environ", env)
    monkeypatch.setattr(script.pr_ready_check, "ROOT", tmp_path)
    monkeypatch.setattr(script, "changed_files", lambda base: ["docs/x.md"])
    return script.main()


def test_the_job_is_green_for_a_ready_merge_request(monkeypatch, tmp_path):
    assert _run(monkeypatch, tmp_path) == 0


@pytest.mark.parametrize("title", ["Draft: GL9: a change", "[Draft] GL9: a change", "(draft) GL9: a change"])
def test_the_job_is_red_for_a_draft(monkeypatch, tmp_path, capsys, title):
    # marking it ready starts no pipeline, so a draft's green one would let it merge unchecked
    assert _run(monkeypatch, tmp_path, title=title) == 1
    assert "mark it ready, then run the pipeline again" in capsys.readouterr().out


def test_the_row_names_the_merge_request_not_a_github_number():
    assert "done !7" in _problems(status="done #7")[0]


@pytest.mark.parametrize(
    "body",
    [
        "Checked with `python3 scripts/check_before_pr.py`\n- ru",
        # the red line is what was cut off: two green lines are not the whole summary
        "Checked with `python3 scripts/check_before_pr.py`\n- ✅ Branch\n- ✅ ruff\n",
    ],
)
def test_a_summary_without_its_end_is_refused(monkeypatch, tmp_path, capsys, body):
    assert _run(monkeypatch, tmp_path, body=body) == 1
    assert "no 'Not run:' line" in capsys.readouterr().out


def test_labels_are_a_comma_list():
    assert _problems(status="open", labels="no-kit-change, typo") == []


def test_the_pipeline_keeps_up_with_github():
    pipeline = yaml.safe_load((ROOT / ".gitlab-ci.yml").read_text())
    github = yaml.safe_load((ROOT / ".github" / "workflows" / "databricks-bundle.yml").read_text())["jobs"]
    python = pipeline["python"]
    assert python["services"][0]["name"] == github["python"]["services"]["postgres"]["image"]
    assert "@postgres:5432/" in python["variables"]["LIGHTHOUSE_TEST_PG_URL"]
    ui = "\n".join(pipeline["ui"]["script"])
    for step in ("npm ci", "npm run lint", "npm run format:check", "npm test", "npm run build", "src/generated"):
        assert step in ui
    # a job without rules is left out of merge request pipelines
    jobs = [k for k in ("python", "ui", "pr-ready", "main-from-dev")]
    assert all("rules" in pipeline[j] or "rules" in pipeline[pipeline[j]["extends"]] for j in jobs)
    assert "deploy" not in pipeline
    # every job ends by itself: the runner is shared, and the project's own limit is an hour
    named = {name: job for name, job in pipeline.items() if not name.startswith(".") and "script" in job}
    assert set(named) == set(jobs)
    assert {name: job.get("timeout") for name, job in named.items()} == {
        "python": "30 minutes",
        "ui": "15 minutes",
        "pr-ready": "5 minutes",
        "main-from-dev": "5 minutes",
    }
    # GL-D11: the tests run on the runner for dev into main, never for a merge request into dev
    into = [rule["if"] for rule in pipeline[".code"]["rules"] if "merge_request_event" in rule["if"]]
    assert len(into) == 1 and 'TARGET_BRANCH_NAME == "main"' in into[0]
    # one heavy job of a kind at a time: the runner cannot hold two
    assert pipeline["python"]["resource_group"] == "python" and pipeline["ui"]["resource_group"] == "ui"
