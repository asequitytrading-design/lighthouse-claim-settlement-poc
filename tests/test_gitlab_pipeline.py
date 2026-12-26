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


@pytest.mark.parametrize("title", ["Draft: GL9: a change", "[Draft] GL9: a change", "(draft) GL9: a change"])
def test_a_draft_is_told_by_its_title(title):
    assert _problems(title=title, body="", status="in review !7") == []


def test_the_row_names_the_merge_request_not_a_github_number():
    assert "done !7" in _problems(status="done #7")[0]


def test_a_description_cut_before_the_summary_ends_is_refused():
    assert _problems(body="Checked with `python3 scripts/check_before_pr.py`\n- ru")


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
    # GL-D11: the tests run on the runner for dev into main, never for a merge request into dev
    into = [rule["if"] for rule in pipeline[".code"]["rules"] if "merge_request_event" in rule["if"]]
    assert len(into) == 1 and 'TARGET_BRANCH_NAME == "main"' in into[0]
    # one heavy job of a kind at a time: the runner cannot hold two
    assert pipeline["python"]["resource_group"] == "python" and pipeline["ui"]["resource_group"] == "ui"
