"""Doctor code scan: workspace-specific literals outside config/workspace.yaml."""

from pathlib import Path

from lighthouse_poc.config import PROJECT_ROOT
from lighthouse_poc.platform.doctor.code_scan import CodeScanner
from lighthouse_poc.platform.doctor.findings import MISSING, UNKNOWN


def _tree(tmp_path: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return tmp_path


def test_flags_databricks_host_literal(tmp_path):
    root = _tree(tmp_path, {"src/a.py": 'X = 1\nHOST = "https://adb-123.4.azuredatabricks.net"\n'})
    (finding,) = CodeScanner(root).scan()
    assert (finding.file, finding.line, finding.status) == ("src/a.py", 2, MISSING)
    assert finding.value_in_file == "https://adb-123.4.azuredatabricks.net"
    assert "config/workspace.yaml" in finding.replace_with and "host" in finding.replace_with


def test_flags_cloud_databricks_host(tmp_path):
    root = _tree(tmp_path, {"config/p.yaml": "url: https://dbc-abc.cloud.databricks.com/x\n"})
    assert [f.status for f in CodeScanner(root).scan()] == [MISSING]


def test_flags_email_and_space_id(tmp_path):
    root = _tree(tmp_path, {"scripts/s.py": 'OWNER = "jane.doe@corp.com"\nspace_id = "01ef9a8b7c6d5e4f"\n'})
    findings = CodeScanner(root).scan()
    assert sorted(f.item for f in findings) == ["e-mail address", "workspace or space ID"]
    assert all(f.status == MISSING for f in findings)


def test_reserved_example_addresses_are_not_flagged(tmp_path):
    root = _tree(tmp_path, {"src/a.py": 'A = "user@example.com"\nB = "x@example.org"\nC = "y@client.example"\n'})
    assert CodeScanner(root).scan() == []


def test_system_ai_name_is_advisory_not_blocking(tmp_path):
    root = _tree(tmp_path, {"config/m.yaml": "model_service: system.ai.gpt-oss-20b\n"})
    (finding,) = CodeScanner(root).scan()
    assert finding.status == UNKNOWN and finding.value_in_file == "system.ai.gpt-oss-20b"
    assert "model_routes" in finding.replace_with


def test_catalog_default_is_advisory(tmp_path):
    root = _tree(tmp_path, {"config/p.yaml": "catalog: ${LIGHTHOUSE_CATALOG:-workspace}\n"})
    (finding,) = CodeScanner(root).scan()
    assert finding.status == UNKNOWN and finding.item == "catalog name"


def test_excluded_dirs_and_workspace_yaml_not_scanned(tmp_path):
    bad = 'H = "https://adb-1.2.azuredatabricks.net"\n'
    root = _tree(
        tmp_path,
        {
            "docs/a.py": bad,
            "tests/a.py": bad,
            "seed/a.py": bad,
            "config/workspace.yaml": bad,
            "src/lighthouse_poc/platform/alembic/versions/0001.py": bad,
            "other/a.py": bad,
        },
    )
    assert CodeScanner(root).scan() == []


def test_allowlist_suppresses_hit(tmp_path):
    root = _tree(tmp_path, {"src/a.py": 'OWNER = "jane.doe@corp.com"\n', "src/b.py": 'OWNER = "jane.doe@corp.com"\n'})
    allow = tmp_path / "allow.yaml"
    allow.write_text("allow:\n  - path: src/a.py\n    kinds: [email]\n    reason: test fixture\n", encoding="utf-8")
    assert [f.file for f in CodeScanner(root, allowlist=allow).scan()] == ["src/b.py"]


def test_repo_has_no_blocking_hits():
    """C1's 'done when': no host, workspace/space ID or e-mail address outside config/workspace.yaml."""
    findings = CodeScanner(PROJECT_ROOT, allowlist=PROJECT_ROOT / "config" / "doctor_allowlist.yaml").scan()
    blocking = [f"{f.file}:{f.line} {f.value_in_file}" for f in findings if f.status == MISSING]
    assert blocking == []


def test_catalog_type_hint_in_python_is_not_flagged(tmp_path):
    root = _tree(tmp_path, {"src/a.py": "def f(catalog: str, other: int):\n    return catalog\n"})
    assert CodeScanner(root).scan() == []


def test_advisory_rules_skip_comment_lines(tmp_path):
    root = _tree(tmp_path, {"config/m.yaml": "# catalog: the models, e.g. system.ai.gpt-oss-20b\nkey: value\n"})
    assert CodeScanner(root).scan() == []


def test_comments_are_still_scanned_for_blocking_values(tmp_path):
    root = _tree(tmp_path, {"config/m.yaml": "# owner: jane.doe@corp.com\n"})
    assert [f.status for f in CodeScanner(root).scan()] == [MISSING]


def test_advisory_findings_carry_no_administrator_request(tmp_path):
    root = _tree(
        tmp_path, {"config/m.yaml": "model_service: system.ai.gpt-oss-20b\ncatalog: ${LIGHTHOUSE_CATALOG:-workspace}\n"}
    )
    findings = CodeScanner(root).scan()
    assert findings and all(f.ask == "" for f in findings)
    assert all("advisory" in f.found_in_workspace for f in findings)
