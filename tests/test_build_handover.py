"""Client hand-over zip rules (scripts/build_handover.py): allow-list, exclusions, rewrites and the scan."""

import importlib.util
import io
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("build_handover", ROOT / "scripts" / "build_handover.py")
handover = importlib.util.module_from_spec(spec)
spec.loader.exec_module(handover)


@pytest.mark.parametrize(
    "path",
    [
        "src/lighthouse_poc/config.py",
        "notebooks/00_workspace_setup.py",
        "databricks.yml",
        "app.yaml",
        "seed/demo/manifest.json",
        "docs/deployment-runbook.md",
        "scripts/lighthouse.py",
        "apps/lighthouse_demo/serve.py",
        "apps/lighthouse_demo/web/public/icon.svg",
        "src/lighthouse_poc/AGENTS.md",
        "src/lighthouse_poc/api/AGENTS.md",  # Q12
        "apps/lighthouse_demo/web/AGENTS.md",
        "apps/lighthouse_demo/web/openapi.json",
        "apps/lighthouse_demo/web/src/generated/openapi.ts",
        "scripts/export_openapi.py",
    ],
)
def test_client_files_are_shipped(path):
    assert handover.shipped(path)


@pytest.mark.parametrize(
    "path",
    [
        "CLAUDE.md",
        "CLAUDE_HANDOFF.md",
        "CLAUDE.local.md",
        ".claude/settings.json",
        "docs/ledger.md",
        "docs/ledger/board.md",
        "docs/ledger/log/2026-12-20-01-lead-x-60.md",
        "scripts/ledger.py",
        "tests/test_ledger_tool.py",
        ".github/copilot-instructions.md",
        "scripts/spike_pgqueuer.py",
        "tests/test_spike_pgqueuer.py",
        "docs/spec-workspace-v2.md",
        "docs/demo-script.md",
        "docs/architecture/lighthouse-architecture-aws-databricks-kong.html",
        "docs/architecture/lighthouse-architecture-databricks-kong.html",
        "docs/decisions.md",
        "README.md",
        "app/demo.html",
        "docker-compose.yml",
        "kong/kong.yaml",
        ".env.example",
        "LICENSE",
        ".github/workflows/ci.yml",
        "apps/lighthouse_demo/fallback/0-start.png",
        "apps/lighthouse_demo/run_local.sh",
        "scripts/demo_env.py",
        "tests/test_demo_env_warmup.py",
        "scripts/seed_ui_demo.py",
        "scripts/build_handover.py",
        "tests/test_build_handover.py",
        "notes.txt",
        "scripts/setup_local.py",
        "docker/demo-pg/01-lighthouse-database.sql",
        "tests/test_setup_local.py",
        "scripts/kit_sync_check.py",
        "scripts/gitlab_pr_ready.py",
        "tests/test_agent_kits.py",
        ".claude/skills/review-pr/SKILL.md",
        "handover/copilot/AGENTS.md",
        ".github/workflows/pr-ready.yml",
        "tests/screenshot.png",
        "src/shot.jpg",
        "notebooks/recording.mov",
        "src/lighthouse_poc/CLAUDE.md",
        "src/lighthouse_poc/api/CLAUDE.md",  # Q12
        "apps/lighthouse_demo/web/CLAUDE.md",
        "docs/rules/engineering.md",
        "docs/rules/team-workflow.md",
        ".github/instructions/core.instructions.md",
    ],
)
def test_internal_files_and_screenshots_are_left_out(path):
    assert not handover.shipped(path)


def test_local_setup_hint_is_dropped_from_shipped_code():
    text = "run lighthouse --profile <profile> platform db upgrade (locally: python3 scripts/setup_local.py)"
    assert handover.rewrite(text) == "run lighthouse --profile <profile> platform db upgrade"


def test_references_to_unshipped_docs_are_rewritten():
    text = (
        "See [the portability map](docs/portability.md) and `docs/decisions.md`; rules in CLAUDE.md. "
        "Set up with docs/deployment-runbook.md. Clone https://github.com/acct/lighthouse-claim-settlement-poc.git. "
        "Plan: (spec-workspace-v2 A5). Prompt file:/var/folders/1k/abc123/T/draft.txt. "
        "Open the app once, or run `python scripts/demo_env.py up` locally."
    )
    out = handover.rewrite(text)
    assert "the portability map" in out and "docs/portability.md" not in out and "docs/decisions.md" not in out
    assert "CLAUDE" not in out and "docs/deployment-runbook.md" in out and "<repository URL>" in out
    assert out.endswith("Open the app once.")
    assert "spec-workspace" not in out and "(internal plan A5)" in out and "file:<temp>/draft.txt" in out


def _zip(files: dict) -> zipfile.ZipFile:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(f"{handover.NAME}/{name}", data)
    return zipfile.ZipFile(io.BytesIO(buf.getvalue()))


def test_scan_finds_internal_material():
    found = handover.scan(
        _zip(
            {
                "src/a.py": "# path /Users/dev/projects/x and C:\\Users\\dev\\x",
                "src/b.py": "# see docs/ledger.md, Work board, owner SDE3",
                "docs/demo-script.md": "demo",
                "src/c.png": b"\x89PNG\0",
                "src/d.py": "name = 'Someone'",
            }
        ),
        deny=["someone"],
    )
    joined = "\n".join(found)
    assert "src/a.py: developer machine path" in joined
    assert "src/b.py: internal planning reference" in joined
    assert "docs/demo-script.md: not on the client allow-list" in joined
    assert "src/c.png: image or video" in joined
    assert "src/d.py: denied term" in joined


def test_scan_accepts_a_clean_zip():
    assert (
        handover.scan(
            _zip(
                {
                    "src/a.py": "root = '/Workspace/Users/{me}/project'; exp = '/Users/a/new'",
                    "RELEASE_NOTES.md": "notes",
                    "docs/deployment-runbook.md": "steps",
                }
            ),
            deny=["someone"],
        )
        == []
    )


def test_the_repository_passes_the_scan_today():
    """A made-up e-mail address or path in a shipped file is found in the pull request that adds it, not when a
    client zip is built. Use an example.com address. Terms given with --deny are checked only at the build."""
    import subprocess

    listed = subprocess.run(
        ["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.splitlines()
    files = {
        f: handover.cleaned(f, (ROOT / f).read_bytes()) for f in listed if handover.shipped(f) and (ROOT / f).is_file()
    }
    assert len(files) > 200
    assert handover.scan(_zip(files), []) == []


def test_the_model_register_is_never_seeded_or_shipped():
    """MG-D1: an environment's real list of allowed models never goes into the repository, the seed pack or the zip."""
    from lighthouse_poc.platform.seed_pack import CORE_TABLES, USAGE_TABLES

    seeded = {t.name for t in (*CORE_TABLES, *USAGE_TABLES)}
    assert not seeded & {
        "model_register",
        "model_decision",
        "model_notice",
        "model_assessment",
        "model_assessment_result",
        "model_upgrade",
        "model_upgrade_item",
    }
    manifest = (ROOT / "seed" / "demo" / "manifest.json").read_text(encoding="utf-8")
    assert "model_register" not in manifest and "model_decision" not in manifest
    assert not [
        f for f in (ROOT / "seed" / "demo").iterdir() if "model_register" in f.name or "model_decision" in f.name
    ]
