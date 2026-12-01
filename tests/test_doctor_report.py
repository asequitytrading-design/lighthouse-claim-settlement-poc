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
