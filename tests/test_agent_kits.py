"""Our team skills (.claude/skills, X-51) and the client's Copilot kit (handover/copilot, X-52) stay in step.

Never shipped: it names our own files. The kit itself is checked here against the hand-over scan, so a kit file
that would fail the client zip fails this test first.
"""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OURS = ROOT / ".claude" / "skills"
KIT = ROOT / "handover" / "copilot"
SKILLS = {"plan-work", "next-item", "build-item", "ready-for-review", "review-pr", "after-merge"}
CLIENT_ONLY = {"databricks-setup"}  # the client deploys on Databricks with Copilot (X-54)


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _front(path: Path) -> str:
    return path.read_text().split("---")[1]


def test_both_kits_have_the_same_skills_with_names_and_descriptions():
    for root, extra in ((OURS, set()), (KIT / ".github" / "skills", CLIENT_ONLY)):
        skills = sorted(root.glob("*/SKILL.md"))
        assert {p.parent.name for p in skills} == SKILLS | extra, root
        for path in skills:
            head = _front(path)
            assert re.search(rf"^name: {path.parent.name}$", head, re.M), path
            assert re.search(r"^description: .{40,}", head, re.M), path


def test_the_checklists_cover_the_same_sections():
    heads = lambda p: [line for line in p.read_text().splitlines() if line.startswith("## ")]
    ours = heads(OURS / "build-item" / "checklist.md")
    kit = heads(KIT / ".github" / "skills" / "build-item" / "checklist.md")
    assert [h.replace("board", "backlog") for h in ours] == kit


def test_the_kit_passes_the_hand_over_scan_and_maps_to_the_zip_root():
    handover = _load("build_handover")
    files = [p for p in KIT.rglob("*") if p.is_file()]
    assert {handover.kit_target(p.relative_to(ROOT).as_posix()) for p in files} >= {
        "AGENTS.md",
        ".github/copilot-instructions.md",
        ".github/workflows/copilot-setup-steps.yml",
        ".github/workflows/pr-ready.yml",
        ".github/workflows/ci.yml",
        "docs/backlog.md",
        ".gitignore",
    }
    for path in files:
        data = handover.cleaned(path.name, path.read_bytes())
        assert data == path.read_bytes(), f"{path}: the zip would rewrite it (a reference to an unshipped document)"
        for pattern, label in handover.SCAN:
            hit = pattern.search(data)
            if hit and label == "e-mail address" and hit.group(1).decode().lower().endswith(handover.EXAMPLE_DOMAINS):
                continue
            assert not hit, f"{path}: {label} {hit.group(0)[:40]!r}"


def test_the_kit_points_to_files_that_ship():
    handover = _load("build_handover")
    text = "\n".join(p.read_text() for p in KIT.rglob("*.md"))
    for ref in set(re.findall(r"`((?:src|tests|scripts|config|apps|notebooks)/[\w./-]+\.(?:py|yaml|tsx|css))`", text)):
        if ref.endswith(".local.yaml"):  # made by the developer, git-ignored
            continue
        assert (ROOT / ref).exists() and handover.shipped(ref), ref


def test_kit_sync_fails_when_our_skills_change_alone():
    sync = _load("kit_sync_check")
    assert "Copilot kit" in sync.problem([".claude/skills/review-pr/SKILL.md"], [])
    assert "Copilot kit" in sync.problem(["CLAUDE.md", "src/a.py"], [])
    assert sync.problem(["CLAUDE.md", "handover/copilot/AGENTS.md"], []) is None
    assert sync.problem(["CLAUDE.md"], ["no-kit-change"]) is None
    assert sync.problem(["src/a.py", "docs/ledger.md"], []) is None


def test_our_ci_runs_the_postgres_platform_tests_and_the_kit_sync():
    bundle = (ROOT / ".github" / "workflows" / "databricks-bundle.yml").read_text()
    assert "LIGHTHOUSE_TEST_PG_URL" in bundle and "services:" in bundle
    # `test` is the required check: it must run, and fail, whenever a job it stands for does not succeed (X-102)
    required = bundle.split("\n  test:\n")[1].split("\n  deploy:\n")[0]
    assert "needs: [python, ui]" in required and "if: always()" in required
    assert '[ "$PYTHON" = success ] && [ "$UI" = success ]' in required
    ready = (ROOT / ".github" / "workflows" / "pr-ready.yml").read_text()
    assert "kit_sync_check.py" in ready and "BOARD_FILE: docs/ledger/board.md" in ready


def test_our_skills_name_no_person():
    for path in OURS.rglob("*.md"):
        assert not re.search(r"[\w.+-]+@[\w-]+\.[a-z]{2,}", path.read_text()), path


MODULES = {"core": "src/lighthouse_poc", "api": "src/lighthouse_poc/api", "web": "apps/lighthouse_demo/web"}


def test_every_module_has_its_context_files():
    """QD-11: AGENTS.md (Copilot, and Claude Code through the module's CLAUDE.md) and a scoped Copilot instructions file,
    the same in our repository and in the client's kit."""
    for module, folder in MODULES.items():
        assert (ROOT / folder / "AGENTS.md").read_text().startswith(f"# Module: {module} ")
        assert (ROOT / folder / "CLAUDE.md").read_text().strip().endswith("@AGENTS.md")
        ours = ROOT / ".github" / "instructions" / f"{module}.instructions.md"
        text = ours.read_text()
        assert re.search(r'^---\napplyTo: "%s/\*\*' % re.escape(folder), text), module
        assert f"`{folder}/AGENTS.md`" in text
        assert (KIT / ".github" / "instructions" / ours.name).read_text() == text  # the kit has the same file


def test_module_files_that_ship_pass_the_hand_over_scan():
    handover = _load("build_handover")
    for folder in MODULES.values():
        path = f"{folder}/AGENTS.md"
        assert handover.shipped(path) and not handover.shipped(f"{folder}/CLAUDE.md")
        data = handover.cleaned(path, (ROOT / path).read_bytes())
        for pattern, label in handover.SCAN:
            assert not pattern.search(data), f"{path}: {label}"


def test_claude_md_imports_the_shared_rules():
    text = (ROOT / "CLAUDE.md").read_text()
    for rules in ("docs/rules/engineering.md", "docs/rules/team-workflow.md"):
        assert f"\n@{rules}\n" in text and (ROOT / rules).exists()


def test_kit_sync_covers_the_shared_rules_and_module_instructions():
    sync = _load("kit_sync_check")
    for changed in (["docs/rules/engineering.md"], [".github/instructions/web.instructions.md"]):
        assert sync.problem(changed, [])
        assert sync.problem(changed + ["handover/copilot/AGENTS.md"], []) is None
