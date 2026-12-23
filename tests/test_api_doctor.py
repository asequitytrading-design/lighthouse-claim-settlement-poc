"""Doctor page API: POST starts a run as a background job (Q5: ``202`` with the job), GET the newest result (offline;
fake workspace). The worker is run here in-process, as the embedded worker runs it in the app."""

import asyncio
import json
import logging
from types import SimpleNamespace


from fakes_doctor import FakeWorkspaceProbe, write_workspace
from fastapi.testclient import TestClient

from lighthouse_poc.api.app import create_app
from lighthouse_poc.api.services import AppServices
from lighthouse_poc.api.settings import AppSettings
from lighthouse_poc.config import WorkerConfig, load_profile
from lighthouse_poc.jobs import REGISTRY, Requester
from lighthouse_poc.platform.doctor import wiring
from lighthouse_poc.exceptions import ConfigurationError
from lighthouse_poc.platform.access_check import MISSING as A_MISSING, OK as A_OK, AccessResult
from lighthouse_poc.platform.doctor.code_scan import CodeScanner
from lighthouse_poc.platform.doctor.runner import DoctorRunner
from lighthouse_poc.platform.workspace_config import load_workspace_config
from lighthouse_poc.sessions.store import SqliteSessionStore
from lighthouse_worker.engines import MemoryEngine
from lighthouse_worker.metrics import WorkerMetrics
from lighthouse_worker.runner import JobRunner

LOG = logging.getLogger("test")
EVERYONE = Requester(None, None)  # access control is off in these tests: every job is seen
ENV = {
    "DATABRICKS_HOST": "https://h",
    "UNITY_GATEWAY_SMALL_MODEL": "system.ai.s",
    "UNITY_GATEWAY_MEDIUM_MODEL": "system.ai.m",
    "UNITY_GATEWAY_JUDGE_MODEL": "system.ai.j",
    "LIGHTHOUSE_RECORD_USAGE": "false",
}


class _Access:
    user = "name@corp.com"

    def run(self):
        return [
            AccessResult("identity", A_OK, "signed in as name@…"),
            AccessResult(
                "catalog", A_MISSING, "x: missing CREATE_SCHEMA", "GRANT CREATE SCHEMA ON CATALOG x TO `name@corp.com`"
            ),
        ]


class Doctor:
    """The app with its doctor: ``run()`` POSTs, lets the worker finish the job and returns what the page then reads."""

    def __init__(self, client: TestClient, services: AppServices):
        self.client, self.services = client, services

    def get(self):
        return self.client.get("/api/platform/doctor")

    def start(self):
        return self.client.post("/api/platform/doctor/run")

    def drain(self) -> None:
        jobs = self.services.job_service
        metrics = WorkerMetrics()
        runner = JobRunner(
            jobs, REGISTRY, logger=LOG, metrics=metrics, profile=self.services.profile, cancel_check=0.05
        )
        engine = MemoryEngine(
            jobs.queue, runner, WorkerConfig(dequeue_timeout=0.05, heartbeat_timeout=1, idle_stop=0), metrics, LOG
        )

        async def go():
            stop = asyncio.Event()
            task = asyncio.create_task(engine.run(stop))
            for _ in range(200):  # until every job has ended
                if not any(j.status.open for j in jobs.list(EVERYONE).items):
                    break
                await asyncio.sleep(0.02)
            stop.set()
            await task

        asyncio.run(go())

    def run(self) -> dict:
        started = self.start()
        if started.status_code != 202:
            return started.json()
        self.drain()
        return self.get().json()


def _client(tmp_path, monkeypatch, profile="databricks", factory="runner", probe=None) -> Doctor:
    workspace = write_workspace(tmp_path)
    (tmp_path / "repo").mkdir(exist_ok=True)

    def runner():
        return DoctorRunner(
            lambda: load_workspace_config(workspace),
            probe or FakeWorkspaceProbe(),
            _Access(),
            CodeScanner(tmp_path / "repo"),
            LOG,
        )

    build = runner if factory == "runner" else factory
    monkeypatch.setattr(wiring, "build_doctor_runner", lambda profile, logger: build())
    services = AppServices(
        load_profile(profile, env=ENV),
        AppSettings(session_store="sqlite", sqlite_path=":memory:"),
        SqliteSessionStore(":memory:"),
        LOG,
        copilot_factory=lambda: SimpleNamespace(),
        registry_service=SimpleNamespace(list_prompts=lambda: []),
    )
    return Doctor(TestClient(create_app(services)), services)


def test_state_before_any_run(tmp_path, monkeypatch):
    assert _client(tmp_path, monkeypatch).get().json() == {"available": True, "ran": False}


def test_a_run_is_a_background_job_the_page_follows(tmp_path, monkeypatch):
    doctor = _client(tmp_path, monkeypatch)
    started = doctor.start()
    assert started.status_code == 202
    body = started.json()
    assert body["job_id"] and body["status"] == "queued" and body["label"] == "Setup check"
    waiting = doctor.get().json()  # before the worker ran: not run yet, but the page sees the job to follow
    assert (
        waiting["ran"] is False and waiting["job"]["job_id"] == body["job_id"] and waiting["job"]["status"] == "queued"
    )
    doctor.drain()
    done = doctor.get().json()
    assert done["ran"] is True and done["job"]["status"] == "succeeded"
    detail = doctor.client.get(f"/api/jobs/{body['job_id']}").json()
    assert detail["label"] == "Setup check" and detail["result"]["ran"] is True


def test_run_returns_counts_groups_asks_and_suggested_values(tmp_path, monkeypatch):
    body = _client(tmp_path, monkeypatch, probe=FakeWorkspaceProbe(secrets={})).run()
    assert body["available"] and body["ran"] and body["ok"] is False
    assert body["runs_as"] == "name@…"
    assert body["counts"]["MISSING"] >= 2 and body["counts"]["OK"] >= 1
    groups = {f["group"] for f in body["findings"]}
    assert {"access", "config"} <= groups
    secret = next(f for f in body["findings"] if f["item"] == "secret")
    assert secret["file"] == "config/workspace.yaml" and secret["line"] and secret["status"] == "MISSING"
    asks = {(a["item"], a["status"]) for a in body["asks"]}
    assert ("catalog", "MISSING") in asks and ("secret", "MISSING") in asks
    assert "host: https://adb-1.azuredatabricks.net" in body["suggested_yaml"]


def test_result_never_contains_a_full_email_address(tmp_path, monkeypatch):
    doctor = _client(tmp_path, monkeypatch)
    body = doctor.run()
    assert "name@corp.com" not in json.dumps(body)
    assert "name@corp.com" not in json.dumps(doctor.client.get("/api/jobs").json())  # nor in the job's result


def test_state_after_a_run_returns_the_same_result(tmp_path, monkeypatch):
    doctor = _client(tmp_path, monkeypatch)
    ran = doctor.run()
    assert doctor.get().json() == ran
    again = doctor.run()  # a second run: the page shows the newest
    assert again["job"]["job_id"] != ran["job"]["job_id"] and again["ran"] is True


def test_clean_workspace_is_ok(tmp_path, monkeypatch):
    # a clean app keeps conversations in Lakebase (PF7: SQLite on a workspace is reported)
    monkeypatch.setenv("LIGHTHOUSE_SESSION_STORE", "lakebase")
    monkeypatch.setenv("LIGHTHOUSE_LAKEBASE_HOST", "lakebase.example.test")
    reached = lambda env: ("databricks_postgres", None)  # no database behind that host
    monkeypatch.setattr("lighthouse_poc.sessions.lakebase_probe.diagnose", reached)
    workspace = write_workspace(tmp_path)
    (tmp_path / "repo").mkdir(exist_ok=True)

    class Clean:
        user = "name@corp.com"

        def run(self):
            return [AccessResult("identity", A_OK, "signed in")]

    clean = lambda: DoctorRunner(
        lambda: load_workspace_config(workspace), FakeWorkspaceProbe(), Clean(), CodeScanner(tmp_path / "repo"), LOG
    )
    body = _client(tmp_path, monkeypatch, factory=clean).run()
    assert body["ok"] is True and body["counts"]["MISSING"] == 0 and body["asks"] == []


def test_local_profile_is_unavailable_not_an_error_and_starts_no_job(tmp_path, monkeypatch):
    doctor = _client(tmp_path, monkeypatch, profile="local")
    for response in (doctor.get(), doctor.start()):
        assert response.status_code == 200
        body = response.json()
        assert body["available"] is False and "Databricks" in body["reason"]
    assert doctor.client.get("/api/jobs").json()["total"] == 0


def test_runner_that_cannot_be_built_is_unavailable_with_a_reason(tmp_path, monkeypatch):
    def broken():
        raise ConfigurationError("Profile 'x' has no 'platform' section")

    body = _client(tmp_path, monkeypatch, factory=broken).run()
    assert body["available"] is False and "platform" in body["reason"]
    assert body["job"]["status"] == "succeeded"  # the doctor answered with its reason: not a failed job


def test_unexpected_build_failure_gives_a_generic_reason(tmp_path, monkeypatch):
    def broken():
        raise ValueError("cannot configure default credentials: token=abc123")

    body = _client(tmp_path, monkeypatch, factory=broken).run()
    assert body["available"] is False and "abc123" not in json.dumps(body)
