"""Seed pack export/import and the access check (ADR-024), offline: fake MLflow, fake SQL, fake SDK."""

import logging
import re
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from lighthouse_poc.exceptions import ConfigurationError
from lighthouse_poc.platform.access_check import MISSING, OK, UNKNOWN, AccessChecker, render
from lighthouse_poc.platform.naming import PlatformNames
from lighthouse_poc.platform.seed_pack import SEED_USER, Placeholders, SeedExporter, SeedImporter, SeedPack, leaks

LOG = logging.getLogger("test")
SRC = PlatformNames("workspace", "dev_jane_")
RUN = "a" * 32
AT = datetime(2026, 11, 29, 10, 0, tzinfo=timezone.utc)


class FakeMlflow:
    def __init__(self, prompts=None, datasets=None, runs=None):
        self.prompts = prompts or {}  # full name -> [version dicts]
        self.datasets = datasets or {}  # full name -> records
        self.runs = runs or {}  # run id -> run dict
        self.aliases, self.created_runs, self.counter = {}, [], {}

    def prompt_names(self, catalog, schema):
        return sorted(n for n in self.prompts if n.startswith(f"{catalog}.{schema}."))

    def prompt_versions(self, name):
        return [dict(v) for v in self.prompts.get(name, [])]

    def register_prompt(self, name, version):
        versions = self.prompts.setdefault(name, [])
        self.counter[name] = self.counter.get(name, 0) + 1  # numbers are never reused
        number = str(self.counter[name])
        versions.append({**version, "version": number, "aliases": []})
        return number

    def delete_prompt_version(self, name, version):
        self.prompts[name] = [v for v in self.prompts[name] if v["version"] != version]

    def set_alias(self, name, alias, version):
        self.aliases[(name, alias)] = version

    def get_run(self, run_id):
        return self.runs.get(run_id)

    def find_imported_run(self, experiment_id, source_run_id):
        return next((new for src, new in self.created_runs if src == source_run_id), None)

    def create_run(self, experiment_id, run):
        new = f"{len(self.created_runs) + 1:032x}"
        self.created_runs.append((run["run_id"], new))
        return new

    def dataset_records(self, name):
        return self.datasets.get(name)

    def create_dataset(self, name, experiment_id, records):
        self.datasets[name] = records

    def experiment_id(self, name):
        return "777"


def _source_rows():
    ds = "workspace.dev_jane_lighthouse.claim_intake_triage_demo"
    return {
        "eval_run": [
            {
                "run_id": RUN,
                "experiment_id": "123",
                "prompt_name": "workspace.dev_jane_lighthouse.claim_intake_triage",
                "prompt_version": "2",
                "dataset_name": ds,
                "verdict": "READY",
                "started_at": AT,
            }
        ],
        "eval_case_result": [{"run_id": RUN, "case_id": "CSET-1", "criterion": "gate", "passed": True, "score": 1.0}],
        "release_decision": [
            {
                "decision_id": "d1",
                "use_case_id": "uc",
                "decision": "approved",
                "prompt_name": "workspace.dev_jane_lighthouse.claim_intake_triage",
                "prompt_version": "2",
                "eval_run_id": RUN,
                "reviewer": "jane.doe@corp.example",
                "decided_at": AT,
            }
        ],
        "app_config": [
            {
                "app_name": "lighthouse-demo-dev",
                "config_key": "default_model",
                "config_value": "small",
                "updated_by": "jane.doe@corp.example",
                "updated_at": AT,
            }
        ],
        "eval_dataset_change": [
            {
                "change_id": "c1",
                "dataset_name": ds,
                "dataset_version": 1,
                "delta_version": 4,
                "change_note": "Created",
                "changed_by": "jane.doe@corp.example",
                "changed_at": AT,
            }
        ],
        "eval_dataset_snapshot": [
            {"dataset_name": ds, "dataset_version": 1, "record_key": "CSET-1", "inputs_json": "{}", "captured_at": AT}
        ],
        "use_case": [],
        "model_invocation": [{"event_id": "e1", "event_time": AT, "event_date": AT.date(), "status": "ok"}],
    }


def _query_for(rows):
    def query(sql):
        match = re.search(r"FROM (\S+)", sql)
        table = match.group(1).rsplit(".", 1)[-1] if match else ""
        if "information_schema" in sql:
            return [{"table_name": "claim_intake_triage_demo"}]
        if table not in rows:
            raise RuntimeError("no such table")
        return rows[table]

    return query


def _exporter(**kwargs):
    prompts = {
        "workspace.dev_jane_lighthouse.claim_intake_triage": [
            {"version": "1", "template": "v1 {{x}}", "commit_message": "first", "tags": {}, "aliases": []},
            {
                "version": "2",
                "template": "v2 {{x}}",
                "commit_message": "second",
                "tags": {"lighthouse_approval_run_id": RUN, "lighthouse_approval_reviewer": "jane.doe@corp.example"},
                "aliases": ["champion"],
            },
        ]
    }
    datasets = {
        "workspace.dev_jane_lighthouse.claim_intake_triage_demo": [
            {"inputs": {"x": "a"}, "expectations": {"y": 1}, "tags": {"case_id": "CSET-1"}}
        ]
    }
    runs = {
        RUN: {
            "run_id": RUN,
            "run_name": "eval",
            "status": "FINISHED",
            "params": {"prompt": "prompts:/x/2"},
            "metrics": {"score": 0.9},
            "tags": {"mlflow.runName": "eval"},
            "start_ms": 1,
            "end_ms": 2,
        }
    }
    mlflow = FakeMlflow(prompts, datasets, runs)
    exporter = SeedExporter(
        SRC,
        "dev_jane_lighthouse",
        _query_for(_source_rows()),
        mlflow,
        LOG,
        app_name="lighthouse-demo-dev",
        use_cases=["claim_intake_triage"],
        clock=lambda: AT,
        **kwargs,
    )
    exporter.dialect = type(exporter.dialect)()
    return exporter


def test_placeholders_round_trip_and_hide_people_and_hosts():
    src = Placeholders("workspace", "dev_jane_", "lighthouse-demo-dev")
    text = (
        "workspace.dev_jane_lighthouse.p by jane.doe@corp.example on lighthouse-demo-dev, "
        "schema dev_jane_ai_claims, https://dbc-1234.cloud.databricks.com/ml/x"
    )
    tokens = src.tokenize(text)
    assert leaks(tokens, "dev_jane_") == []
    target = Placeholders("lighthouse_demo", "", "lighthouse-demo-uat").resolve(tokens)
    assert target.startswith("lighthouse_demo.lighthouse.p by lighthouse-seed on lighthouse-demo-uat, schema ai_claims")
    assert leaks("mail jane@corp.example dev_jane_x", "dev_jane_") == [
        "e-mail jane@corp.example",
        "source prefix 'dev_jane_'",
    ]


def test_export_tokenizes_names_keeps_types_and_drops_generated_columns(tmp_path):
    pack, report = _exporter().export(include_usage=True)
    assert report.passed
    text = pack.text()
    assert "dev_jane_" not in text and "corp.example" not in text and "@@CATALOG@@.@@PREFIX@@lighthouse" in text
    assert pack.tables["eval_run"][0]["experiment_id"] == "@@EXPERIMENT@@"
    assert pack.tables["eval_run"][0]["started_at"] == {"$ts": AT.isoformat()}
    assert "event_date" not in pack.tables["model_invocation"][0]
    assert pack.prompts[0]["aliases"] == {"champion": "2"} and len(pack.prompts[0]["versions"]) == 2
    assert (
        pack.datasets[0]["name"] == "claim_intake_triage_demo" and pack.datasets[0]["use_case"] == "claim_intake_triage"
    )
    assert [r["run_id"] for r in pack.runs] == [RUN]
    pack.write(tmp_path / "seed")
    again = SeedPack.read(tmp_path / "seed")
    assert again.tables == pack.tables and again.prompts == pack.prompts and again.manifest["counts"]["prompts"] == 1


def test_export_refuses_workspace_values_it_cannot_hide():
    with pytest.raises(ConfigurationError, match="workspace-specific"):
        _exporter(workspace_values=["small"]).export()  # a value the caller marked as secret


def test_export_without_usage_leaves_usage_tables_out():
    pack, _ = _exporter().export(include_usage=False)
    assert "model_invocation" not in pack.tables and "eval_run" in pack.tables


def test_read_rejects_a_directory_that_is_not_a_pack(tmp_path):
    with pytest.raises(ConfigurationError, match="not a seed pack"):
        SeedPack.read(tmp_path)


class RecordingSql:
    def __init__(self, existing=None):
        self.existing, self.statements = existing or {}, []

    def query(self, sql):
        table = re.search(r"FROM (\S+)", sql).group(1).rsplit(".", 1)[-1]
        return self.existing.get(table, [])

    def execute(self, sql):
        self.statements.append(sql)


def _import(pack, sql=None, mlflow=None, include_usage=False):
    sql, mlflow = sql or RecordingSql(), mlflow or FakeMlflow()
    target = PlatformNames("lighthouse_demo", "")
    importer = SeedImporter(
        target,
        "lighthouse",
        sql.query,
        sql.execute,
        mlflow,
        LOG,
        experiment="/Shared/lighthouse",
        app_name="lighthouse-demo-uat",
    )
    importer.dialect = type(importer.dialect)()
    return importer.run(pack, include_usage=include_usage), sql, mlflow


def test_import_registers_prompts_creates_datasets_and_runs_and_remaps_ids():
    pack, _ = _exporter().export(include_usage=True)
    report, sql, mlflow = _import(pack)
    assert report.passed
    name = "lighthouse_demo.lighthouse.claim_intake_triage"
    assert [v["template"] for v in mlflow.prompts[name]] == ["v1 {{x}}", "v2 {{x}}"]
    assert mlflow.aliases == {(name, "champion"): "2"}
    new_run = mlflow.created_runs[0][1]
    assert mlflow.prompts[name][1]["tags"]["lighthouse_approval_run_id"] == new_run  # tag follows the run
    assert mlflow.prompts[name][1]["tags"]["lighthouse_approval_reviewer"] == SEED_USER
    assert "lighthouse_demo.lighthouse.claim_intake_triage_demo" in mlflow.datasets
    inserts = "\n".join(s for s in sql.statements if s.startswith("INSERT"))
    assert new_run in inserts and RUN not in inserts and "'777'" in inserts  # run and experiment remapped
    assert "lighthouse-demo-uat" in inserts and "lighthouse-seed" in inserts and "dev_jane_" not in inserts
    assert "TIMESTAMP '2026-11-29T10:00:00+00:00'" in inserts
    assert "model_invocation" not in inserts  # usage stays out by default
    assert any(step == "usage history" and status == "SKIP" for step, status, _ in report.rows)
    change = next(s for s in sql.statements if "eval_dataset_change" in s and s.startswith("INSERT"))
    assert change.endswith(", 1, NULL, 'agenticplatform')")  # no source Delta versions; pre-0010 pack
    assert "(change_id, change_note, changed_at, changed_by" in change and change.split("(")[1].rstrip().endswith(
        "delta_version, org_id) VALUES"
    )  # rows without org_id join Platform Team


def test_import_is_idempotent():
    pack, _ = _exporter().export(include_usage=True)
    _, _, mlflow = _import(pack)
    existing = {
        "eval_run": [{"run_id": mlflow.created_runs[0][1]}],
        "eval_case_result": [{"run_id": mlflow.created_runs[0][1], "case_id": "CSET-1", "criterion": "gate"}],
        "release_decision": [{"decision_id": "d1"}],
        "app_config": [{"app_name": "lighthouse-demo-uat", "config_key": "default_model"}],
        "eval_dataset_change": [{"change_id": "c1"}],
        "eval_dataset_snapshot": [
            {
                "dataset_name": "lighthouse_demo.lighthouse.claim_intake_triage_demo",
                "dataset_version": 1,
                "record_key": "CSET-1",
            }
        ],
    }
    report, sql, mlflow = _import(pack, RecordingSql(existing), mlflow)
    assert not [s for s in sql.statements if s.startswith("INSERT")]
    assert len(mlflow.created_runs) == 1 and len(mlflow.prompts["lighthouse_demo.lighthouse.claim_intake_triage"]) == 2
    assert any("exists" in detail for step, _, detail in report.rows if step.startswith("prompt"))


def test_import_with_usage_and_a_failing_table_reports_fail():
    pack, _ = _exporter().export(include_usage=True)

    class Failing(RecordingSql):
        def execute(self, sql):
            if "release_decision" in sql:
                raise RuntimeError("permission denied")
            super().execute(sql)

    report, sql, _ = _import(pack, Failing(), include_usage=True)
    assert not report.passed and any(
        s.startswith("INSERT INTO lighthouse_demo.ai_observability.model_invocation") for s in sql.statements
    )
    assert "event_date" not in next(s for s in sql.statements if "model_invocation" in s)


# ---------------------------------------------------------------- access check
class _Err(Exception):
    pass


class PermissionDenied(Exception):
    pass


class NotFound(Exception):
    pass


def _client(**over):
    priv = lambda *names: SimpleNamespace(
        privilege_assignments=[SimpleNamespace(privileges=[SimpleNamespace(privilege=n) for n in names])]
    )
    status = SimpleNamespace(state="StatementState.SUCCEEDED", error=None)
    client = SimpleNamespace(
        current_user=SimpleNamespace(me=lambda: SimpleNamespace(user_name="dev@client.example")),
        catalogs=SimpleNamespace(get=lambda n: SimpleNamespace(owner="admins")),
        grants=SimpleNamespace(get_effective=lambda t, n, principal=None: priv("USE_CATALOG", "CREATE_SCHEMA")),
        schemas=SimpleNamespace(get=lambda n: (_ for _ in ()).throw(NotFound("schema does not exist"))),
        warehouses=SimpleNamespace(list=lambda: [SimpleNamespace(id="w1", name="Serverless")]),
        statement_execution=SimpleNamespace(execute_statement=lambda *a, **k: SimpleNamespace(status=status)),
        registered_models=SimpleNamespace(get=lambda n: SimpleNamespace()),
        vector_search_endpoints=SimpleNamespace(list_endpoints=lambda: [SimpleNamespace(name="lighthouse-vs")]),
        genie=SimpleNamespace(list_spaces=lambda: []),
        api_client=SimpleNamespace(do=lambda *a, **k: {}),
        apps=SimpleNamespace(list=lambda: []),
        postgres=SimpleNamespace(list_projects=lambda: []),
        experiments=SimpleNamespace(get_by_name=lambda n: SimpleNamespace()),
        workspace=SimpleNamespace(get_status=lambda p: SimpleNamespace()),
    )
    for path, value in over.items():
        api, method = path.split("__")
        setattr(getattr(client, api), method, value)
    return client


def _check(client, **kwargs):
    return AccessChecker(
        client,
        PlatformNames("lighthouse_demo", ""),
        LOG,
        "lighthouse",
        model_services=["system.ai.gpt-oss-120b"],
        experiment="/Shared/lighthouse",
        **kwargs,
    ).run()


def test_access_check_all_clear():
    results = _check(_client())
    by = {r.area: r.status for r in results}
    assert by["catalog"] == OK and by["sql warehouse"] == OK and by["vector search"] == OK
    assert by["lakebase"] == UNKNOWN and by["databricks apps"] == UNKNOWN  # created later by the setup
    lines = []
    assert render(results, lines.append) and "nothing missing" in lines[-1]


def test_access_check_lists_what_to_ask_the_admin():
    def denied(*a, **k):
        raise PermissionDenied("permission denied")

    client = _client(
        grants__get_effective=lambda t, n, principal=None: SimpleNamespace(privilege_assignments=[]),
        apps__list=denied,
        genie__list_spaces=denied,
        registered_models__get=denied,
        statement_execution__execute_statement=lambda *a, **k: SimpleNamespace(
            status=SimpleNamespace(
                state="StatementState.FAILED", error=SimpleNamespace(message="PERMISSION_DENIED: no CAN USE")
            )
        ),
    )
    results = _check(client)
    missing = {r.area: r.ask for r in results if r.status == MISSING}
    assert "GRANT CREATE SCHEMA, USE CATALOG ON CATALOG lighthouse_demo TO `dev@client.example`" == missing["catalog"]
    assert "CAN USE" in missing["sql warehouse"] and "Databricks Apps" in missing["databricks apps"]
    assert "genie" in missing and "model gpt-oss-120b" in missing
    lines = []
    assert not render(results, lines.append)
    assert any("Ask the workspace administrator" in line for line in lines)


def test_access_check_reports_the_daily_limit_as_unknown_not_missing():
    limited = SimpleNamespace(
        status=SimpleNamespace(
            state="StatementState.FAILED", error=SimpleNamespace(message="You have hit your free daily limit")
        )
    )
    results = _check(_client(statement_execution__execute_statement=lambda *a, **k: limited))
    assert next(r for r in results if r.area == "sql warehouse").status == UNKNOWN


def test_access_check_survives_a_broken_check():
    results = _check(_client(vector_search_endpoints__list_endpoints=lambda: (_ for _ in ()).throw(_Err("boom"))))
    assert next(r for r in results if r.area == "vector search").status == MISSING
    results = _check(_client(postgres__list_projects=lambda: (_ for _ in ()).throw(NotFound("not found"))))
    assert next(r for r in results if r.area == "lakebase").status == MISSING


def test_import_keeps_source_version_numbers_across_deleted_versions():
    pack, _ = _exporter().export()
    pack.prompts[0]["versions"][0]["version"], pack.prompts[0]["versions"][1]["version"] = "3", "4"
    pack.prompts[0]["aliases"] = {"champion": "4"}
    for row in pack.tables["eval_run"] + pack.tables["release_decision"]:
        row["prompt_version"] = "4"
    report, sql, mlflow = _import(pack)
    name = "lighthouse_demo.lighthouse.claim_intake_triage"
    assert [v["version"] for v in mlflow.prompts[name]] == ["3", "4"]  # 1 and 2 were placeholders
    assert mlflow.aliases == {(name, "champion"): "4"}
    assert "'4'" in next(s for s in sql.statements if "eval_run" in s)
    assert any("same numbers, 2 gaps kept" in detail for step, _, detail in report.rows if step.startswith("prompt"))


def test_without_people_replaces_person_fields_at_any_depth():
    from lighthouse_poc.platform.seed_pack import USER, without_people

    pack = {
        "reviewer": "Jane",
        "rationale": "fine",
        "tags": {"lighthouse_approval_reviewer": "Jane", "x": "Jane"},
        "rows": [{"changed_by": "Jane", "updated_by": None}],
    }
    clean = without_people(pack)
    assert clean["reviewer"] == clean["tags"]["lighthouse_approval_reviewer"] == clean["rows"][0]["changed_by"] == USER
    assert clean["rows"][0]["updated_by"] is None and clean["tags"]["x"] == "Jane"  # only person fields


def test_who_retired_or_changed_something_never_reaches_a_pack():
    """ADR-037 / ADR-040: created_by, updated_by and retired_by hold e-mails; a pack and the hand-over zip replace them."""
    from lighthouse_poc.platform.seed_pack import USER, without_people

    row = {
        "model_key": "medium",
        "alias": "large_balanced",
        "created_by": "ada@example.com",
        "updated_by": "ada@example.com",
        "retired_by": "grace@example.com",
        "status": "retired",
    }
    assert without_people(row) == {**row, "created_by": USER, "updated_by": USER, "retired_by": USER}
    assert "example.com" not in str(without_people({"rows": [row]}))


# ----- PF8: with access.store ops, organizations and group mappings are read and written where the people are
ORG_ROW = {
    "org_id": "team-x",
    "slug": "team-x",
    "name": "Team X",
    "status": "active",
    "created_by": "seed",
    "created_at": AT,
}
MAPPING_ROW = {
    "mapping_id": "m1",
    "issuer": "urn:issuer",
    "idp_group": "group-x",
    "org_id": "team-x",
    "role": "developer",
    "created_by": "seed",
    "created_at": AT,
}


def _home(rows=None):
    from lighthouse_poc.platform.dialect import PostgresDialect
    from lighthouse_poc.platform.seed_pack import TableHome

    sql = RecordingSql()
    sql.existing = rows or {}
    return TableHome(sql.query, sql.execute, "lighthouse_ops", PostgresDialect()), sql


def test_export_reads_organizations_and_mappings_from_the_access_store():
    home, sql = _home({"organization": [ORG_ROW], "idp_group_mapping": [MAPPING_ROW]})
    pack, report = _exporter(access_home=home).export(include_usage=False)
    assert report.passed
    assert [r["org_id"] for r in pack.tables["organization"]] == ["team-x"]  # the platform source had none
    assert [r["mapping_id"] for r in pack.tables["idp_group_mapping"]] == ["m1"]


def test_import_writes_organizations_and_mappings_to_the_access_store_only():
    home, access_sql = _home()
    pack, _ = _exporter().export(include_usage=False)
    pack.tables["organization"] = [dict(ORG_ROW, created_at=AT.isoformat())]
    pack.tables["idp_group_mapping"] = [dict(MAPPING_ROW, created_at=AT.isoformat())]
    sql, mlflow = RecordingSql(), FakeMlflow()
    importer = SeedImporter(
        PlatformNames("lighthouse_demo", ""),
        "lighthouse",
        sql.query,
        sql.execute,
        mlflow,
        LOG,
        experiment="/Shared/lighthouse",
        access_home=home,
    )
    importer.dialect = type(importer.dialect)()
    report = importer.run(pack)
    assert report.passed
    in_access = "\n".join(access_sql.statements)
    in_platform = "\n".join(sql.statements)
    assert (
        "INSERT INTO lighthouse_ops.organization" in in_access
        and "INSERT INTO lighthouse_ops.idp_group_mapping" in in_access
    )
    assert ".organization " not in in_platform and "idp_group_mapping" not in in_platform
    assert "INSERT INTO lighthouse_demo" in in_platform  # the other tables still go to the platform store
