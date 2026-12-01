"""Doctor environment checks and runner (offline, fake probe)."""
import logging

from fakes_doctor import FakeWorkspaceProbe, write_workspace

from lighthouse_poc.platform.access_check import MISSING as A_MISSING, OK as A_OK, AccessResult
from lighthouse_poc.platform.doctor.code_scan import CodeScanner
from lighthouse_poc.platform.doctor.findings import MISSING, OK, UNKNOWN
from lighthouse_poc.platform.doctor.probe import ProbeError
from lighthouse_poc.platform.doctor.runner import DoctorRunner
from lighthouse_poc.platform.workspace_config import load_workspace_config

LOGGER = logging.getLogger("test")


class FakeAccess:
    user = "name@corp.com"

    def run(self):
        return [AccessResult("identity", A_OK, "signed in as name@…"),
                AccessResult("catalog", A_MISSING, "x not visible", "GRANT USE CATALOG ON CATALOG x")]


def _runner(tmp_path, probe=None, workspace=None, access=None):
    path = workspace or write_workspace(tmp_path)
    empty = tmp_path / "repo"
    empty.mkdir(exist_ok=True)
    return DoctorRunner(lambda: load_workspace_config(path), probe or FakeWorkspaceProbe(), access,
                        CodeScanner(empty), LOGGER)


def _by_item(result):
    out = {}
    for f in result.findings:
        out.setdefault(f.item, []).append(f)
    return out


def test_everything_matching_is_ok_and_found_values_are_collected(tmp_path):
    result = _runner(tmp_path).run()
    assert {f.status for f in result.findings} == {OK}
    assert result.found["host"].startswith("https://adb-1")


def test_missing_workspace_file_is_one_finding_and_other_checks_still_run(tmp_path):
    runner = DoctorRunner(lambda: load_workspace_config(tmp_path / "absent.yaml"), FakeWorkspaceProbe(),
                          FakeAccess(), CodeScanner(tmp_path), LOGGER)
    result = runner.run()
    items = _by_item(result)
    (config_finding,) = items["workspace config"]
    assert config_finding.status == MISSING and config_finding.file == "config/workspace.yaml"
    assert "catalog" in items and items["identity"][0].status == OK      # the access half still ran
    assert result.user == "name@corp.com"


def test_probe_exception_becomes_unknown_not_crash(tmp_path):
    probe = FakeWorkspaceProbe(errors={"app_exists": RuntimeError("boom")})
    items = _by_item(_runner(tmp_path, probe).run())
    assert items["databricks app"][0].status == UNKNOWN
    assert "RuntimeError" in items["databricks app"][0].found_in_workspace
    assert items["workspace host"][0].status == OK                       # other checks unaffected


def test_denied_probe_is_missing_with_an_ask(tmp_path):
    probe = FakeWorkspaceProbe(errors={"lakebase_projects": ProbeError("denied", "lakebase projects")})
    (finding,) = _by_item(_runner(tmp_path, probe).run())["lakebase project"]
    assert finding.status == MISSING and finding.ask


def test_placeholder_value_is_a_difference_even_when_unreachable(tmp_path):
    shipped = load_workspace_config()
    probe = FakeWorkspaceProbe(reachable=False, errors={n: RuntimeError("down") for n in
                                                        ("app_exists", "lakebase_projects", "experiment_exists",
                                                         "folder_exists", "secret_present", "gateway_routes")})
    runner = DoctorRunner(lambda: shipped, probe, None, CodeScanner(tmp_path), LOGGER)
    items = _by_item(runner.run())
    for item in ("workspace host", "databricks app", "lakebase project", "mlflow experiment", "gateway base URL"):
        assert items[item][0].status == MISSING, item
    assert all(f.status == MISSING for f in items["model route"])
    assert items["model route"][0].file == "config/workspace.yaml" and items["model route"][0].line


def test_secret_key_missing_reported_without_value(tmp_path):
    probe = FakeWorkspaceProbe(secrets={"my-scope": ["another-key"]})
    (finding,) = _by_item(_runner(tmp_path, probe).run())["secret"]
    assert finding.status == MISSING and "my-key" in finding.found_in_workspace
    assert "another-key" not in finding.found_in_workspace              # other key names are not echoed
    missing_scope = FakeWorkspaceProbe(secrets={})
    (scope_finding,) = _by_item(_runner(tmp_path, missing_scope).run())["secret"]
    assert scope_finding.status == MISSING and "my-scope" in scope_finding.found_in_workspace


def test_gateway_without_route_listing_is_unknown(tmp_path):
    items = _by_item(_runner(tmp_path, FakeWorkspaceProbe(routes=None)).run())
    assert items["gateway base URL"][0].status == OK
    assert [f.status for f in items["model route"]] == [UNKNOWN, UNKNOWN]


def test_unreachable_gateway_is_missing_and_route_missing_is_reported(tmp_path):
    down = _by_item(_runner(tmp_path, FakeWorkspaceProbe(reachable=False)).run())
    assert down["gateway base URL"][0].status == MISSING and down["gateway base URL"][0].ask
    partial = _by_item(_runner(tmp_path, FakeWorkspaceProbe(routes=("route-small",))).run())
    statuses = {f.value_in_file: f.status for f in partial["model route"]}
    assert statuses == {"route-small": OK, "route-medium": MISSING}


def test_host_mismatch_gives_replace_with(tmp_path):
    workspace = write_workspace(tmp_path, host="https://other.cloud.databricks.com")
    (finding,) = _by_item(_runner(tmp_path, workspace=workspace).run())["workspace host"]
    assert finding.status == MISSING and finding.line == 1
    assert finding.value_in_file == "https://other.cloud.databricks.com"
    assert finding.replace_with == "https://adb-1.azuredatabricks.net"


def test_single_lakebase_project_is_suggested_when_the_file_has_a_placeholder(tmp_path):
    workspace = write_workspace(tmp_path, **{"my-project": "<lakebase-project>"})
    result = _runner(tmp_path, FakeWorkspaceProbe(projects=("found-project",)), workspace).run()
    assert result.found["lakebase_project"] == "found-project"
