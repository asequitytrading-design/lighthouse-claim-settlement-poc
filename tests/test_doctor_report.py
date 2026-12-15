"""Doctor findings and report (offline, no workspace)."""
from lighthouse_poc.platform.access_check import MISSING, OK, UNKNOWN, AccessResult
from lighthouse_poc.platform.doctor.findings import DoctorFinding


def test_from_access_keeps_status_and_ask():
    finding = DoctorFinding.from_access(
        AccessResult("catalog", MISSING, "catalog x not visible", "GRANT USE CATALOG ON CATALOG x"))
    assert (finding.item, finding.status) == ("catalog", MISSING)
    assert finding.found_in_workspace == "catalog x not visible"
    assert finding.ask == "GRANT USE CATALOG ON CATALOG x"
    assert finding.file == "" and finding.line is None


def test_from_access_keeps_ok_and_unknown():
    assert DoctorFinding.from_access(AccessResult("genie", OK, "spaces can be listed")).status == OK
    assert DoctorFinding.from_access(AccessResult("apps", UNKNOWN, "later", "ask")).status == UNKNOWN


# ---------------------------------------------------------------- report
import yaml                                                                        # noqa: E402

from lighthouse_poc.platform.doctor.report import DoctorReport                    # noqa: E402

FINDINGS = [
    DoctorFinding(item="identity", found_in_workspace="signed in as name@…", status=OK),
    DoctorFinding(item="workspace host", file="config/workspace.yaml", line=8, value_in_file="<workspace-host>",
                  found_in_workspace="https://adb-1.azuredatabricks.net", replace_with="https://adb-1.azuredatabricks.net",
                  status=MISSING, ask="Confirm the workspace URL"),
    DoctorFinding.from_access(AccessResult("catalog", MISSING, "workspace: missing CREATE_SCHEMA",
                                           "GRANT CREATE SCHEMA ON CATALOG workspace TO `name@corp.com`")),
    DoctorFinding(item="vector search", status=UNKNOWN, found_in_workspace="endpoint will be created",
                  ask="If creation fails: grant CAN MANAGE on the endpoint"),
]


def _lines(report):
    lines = []
    ok = report.render(lines.append)
    return ok, "\n".join(lines)


def test_render_table_and_admin_asks():
    ok, text = _lines(DoctorReport(FINDINGS))
    assert ok is False
    assert "workspace host" in text and "config/workspace.yaml:8" in text and "<workspace-host>" in text
    assert "Ask the workspace administrator" in text and "GRANT CREATE SCHEMA" in text
    assert "If creation fails" in text                       # UNKNOWN asks are listed separately


def test_render_is_true_when_nothing_is_missing():
    ok, text = _lines(DoctorReport([FINDINGS[0], FINDINGS[3]]))
    assert ok is True and "nothing missing" in text.lower()


def test_markdown_has_ask_section_and_manual_steps(tmp_path):
    path = DoctorReport(FINDINGS, user_hint="name@corp.com").write_markdown(tmp_path / "doctor-out")
    text = path.read_text(encoding="utf-8")
    assert path.name == "doctor-report.md" and path.parent == tmp_path / "doctor-out"
    assert "## Ask your administrator" in text and "GRANT CREATE SCHEMA" in text
    assert "databricks auth login" in text and "platform doctor" in text      # manual-run steps


def test_report_never_contains_full_email_or_token(tmp_path):
    findings = [*FINDINGS, DoctorFinding(item="gateway", found_in_workspace="token dapi123abc rejected",
                                         status=MISSING, ask="rotate dapi123abc")]
    report = DoctorReport(findings, user_hint="name@corp.com")
    _, terminal = _lines(report)
    markdown = report.write_markdown(tmp_path).read_text(encoding="utf-8")
    for text in (terminal, markdown):
        assert "name@corp.com" not in text and "dapi123abc" not in text
    assert "name@…" in markdown


def test_suggested_yaml_written_only_under_out_dir(tmp_path):
    out = tmp_path / "doctor-out"
    path = DoctorReport(FINDINGS).write_suggested(out, {"host": "https://adb-1.azuredatabricks.net",
                                                        "app_name": "free-app"})
    assert path.parent == out and path.name == "workspace.suggested.yaml"
    assert yaml.safe_load(path.read_text(encoding="utf-8")) == {"host": "https://adb-1.azuredatabricks.net",
                                                                "app_name": "free-app"}
    assert [p.name for p in tmp_path.rglob("*") if p.is_file()] == ["workspace.suggested.yaml"]
