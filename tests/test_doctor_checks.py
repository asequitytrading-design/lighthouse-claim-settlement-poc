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
        return [
            AccessResult("identity", A_OK, "signed in as name@…"),
            AccessResult("catalog", A_MISSING, "x not visible", "GRANT USE CATALOG ON CATALOG x"),
        ]


def _runner(tmp_path, probe=None, workspace=None, access=None):
    path = workspace or write_workspace(tmp_path)
    empty = tmp_path / "repo"
    empty.mkdir(exist_ok=True)
    return DoctorRunner(
        lambda: load_workspace_config(path), probe or FakeWorkspaceProbe(), access, CodeScanner(empty), LOGGER
    )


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
    runner = DoctorRunner(
        lambda: load_workspace_config(tmp_path / "absent.yaml"),
        FakeWorkspaceProbe(),
        FakeAccess(),
        CodeScanner(tmp_path),
        LOGGER,
    )
    result = runner.run()
    items = _by_item(result)
    (config_finding,) = items["workspace config"]
    assert config_finding.status == MISSING and config_finding.file == "config/workspace.yaml"
    assert "catalog" in items and items["identity"][0].status == OK  # the access half still ran
    assert result.user == "name@corp.com"


def test_probe_exception_becomes_unknown_not_crash(tmp_path):
    probe = FakeWorkspaceProbe(errors={"app_exists": RuntimeError("boom")})
    items = _by_item(_runner(tmp_path, probe).run())
    assert items["databricks app"][0].status == UNKNOWN
    assert "RuntimeError" in items["databricks app"][0].found_in_workspace
    assert items["workspace host"][0].status == OK  # other checks unaffected


def test_denied_probe_is_missing_with_an_ask(tmp_path):
    probe = FakeWorkspaceProbe(errors={"lakebase_projects": ProbeError("denied", "lakebase projects")})
    (finding,) = _by_item(_runner(tmp_path, probe).run())["lakebase project"]
    assert finding.status == MISSING and finding.ask


def test_placeholder_value_is_a_difference_even_when_unreachable(tmp_path):
    shipped = load_workspace_config()
    probe = FakeWorkspaceProbe(
        reachable=False,
        errors={
            n: RuntimeError("down")
            for n in (
                "app_exists",
                "lakebase_projects",
                "experiment_exists",
                "folder_exists",
                "secret_present",
                "gateway_routes",
            )
        },
    )
    runner = DoctorRunner(lambda: shipped, probe, None, CodeScanner(tmp_path), LOGGER)
    items = _by_item(runner.run())
    for item in ("workspace host", "databricks app", "lakebase project", "mlflow experiment"):
        assert items[item][0].status == MISSING, item
    assert items["gateway base URL"][0].status == OK and "not used" in items["gateway base URL"][0].found_in_workspace
    assert all(f.status == MISSING for f in items["model route"])
    assert items["model route"][0].file == "config/workspace.yaml" and items["model route"][0].line


def test_secret_key_missing_reported_without_value(tmp_path):
    probe = FakeWorkspaceProbe(secrets={"my-scope": ["another-key"]})
    (finding,) = _by_item(_runner(tmp_path, probe).run())["secret"]
    assert finding.status == MISSING and "my-key" in finding.found_in_workspace
    assert "another-key" not in finding.found_in_workspace  # other key names are not echoed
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


# ---------------------------------------------------------------- steps (used cell by cell in notebook 07)
from lighthouse_poc.platform.doctor.checks import default_checks  # noqa: E402


class SubsetAccess(FakeAccess):
    def __init__(self):
        self.asked = []

    def run_only(self, *names):
        self.asked.append(names)
        return [AccessResult(name, A_OK, "ok") for name in names]


def test_steps_give_the_same_findings_as_run(tmp_path):
    runner = _runner(tmp_path, access=FakeAccess())
    whole = runner.run()
    config, findings = runner.load_config()
    found = {}
    for check in runner.checks:
        findings += runner.run_check(check, config, found)
    access_findings, user = runner.run_access()
    findings += access_findings + runner.scan_code()
    assert sorted((f.item, f.status) for f in findings) == sorted((f.item, f.status) for f in whole.findings)
    assert found == whole.found and user == whole.user == "name@corp.com"


def test_run_access_with_names_asks_only_for_those(tmp_path):
    access = SubsetAccess()
    findings, _ = _runner(tmp_path, access=access).run_access("identity", "catalog")
    assert access.asked == [("identity", "catalog")] and [f.item for f in findings] == ["identity", "catalog"]


def test_run_check_turns_a_broken_check_into_a_finding(tmp_path):
    runner = _runner(tmp_path, FakeWorkspaceProbe(errors={"app_exists": RuntimeError("boom")}))
    config, _ = runner.load_config()
    app = next(c for c in default_checks() if c.item == "databricks app")
    (finding,) = runner.run_check(app, config, {})
    assert finding.status == UNKNOWN and "RuntimeError" in finding.found_in_workspace


def test_load_config_reports_a_missing_file_as_one_finding(tmp_path):
    runner = DoctorRunner(
        lambda: load_workspace_config(tmp_path / "absent.yaml"),
        FakeWorkspaceProbe(),
        None,
        CodeScanner(tmp_path),
        LOGGER,
    )
    config, findings = runner.load_config()
    assert config is None and [f.item for f in findings] == ["workspace config"] and findings[0].status == MISSING


# ---------------------------------------------------------------- no gateway: serving endpoints (ADR-027)
def _serving_workspace(tmp_path, routes=("databricks-gpt-oss-20b",)):
    path = write_workspace(tmp_path)
    text = path.read_text(encoding="utf-8")
    import re

    text = re.sub(r"secrets:\s*\n\s+scope: .*\n\s+key: .*\n", "secrets: {scope: not-used, key: not-used}\n", text)
    text = re.sub(r"gateway:\s*\n\s+base_url: .*\n", "gateway: {base_url: not-used}\n", text)
    text = re.sub(r"model_routes:\s*\n(\s+.*\n)+?(?=\S)", "model_routes: {small: %s}\n" % routes[0], text)
    path.write_text(text, encoding="utf-8")
    return path


def test_no_gateway_checks_model_routes_against_serving_endpoints(tmp_path):
    path = _serving_workspace(tmp_path)
    result = _runner(tmp_path, FakeWorkspaceProbe(endpoints=("databricks-gpt-oss-20b",)), path).run()
    items = _by_item(result)
    assert items["gateway base URL"][0].status == OK and "not used" in items["gateway base URL"][0].found_in_workspace
    assert items["secret"][0].status == OK and "not used" in items["secret"][0].found_in_workspace
    assert [f.status for f in items["model route"]] == [OK]


def test_no_gateway_missing_serving_endpoint_is_missing_with_an_ask(tmp_path):
    path = _serving_workspace(tmp_path)
    result = _runner(tmp_path, FakeWorkspaceProbe(endpoints=("other-endpoint",)), path).run()
    (route,) = _by_item(result)["model route"]
    assert route.status == MISSING and route.value_in_file == "databricks-gpt-oss-20b" and "Serving" in route.ask
    assert "other-endpoint" in route.replace_with  # the endpoints that do exist


def test_no_gateway_unlistable_serving_endpoints_are_unknown_not_a_crash(tmp_path):
    path = _serving_workspace(tmp_path)
    probe = FakeWorkspaceProbe(errors={"serving_endpoints": ProbeError("denied", "serving endpoints")})
    result = _runner(tmp_path, probe, path).run()
    (row,) = _by_item(result)["serving endpoints"]
    assert row.status == UNKNOWN and "denied" in row.found_in_workspace
