"""Q9: datasets and imports on the queue (docs/spec-async-jobs.md). Above ``jobs.inline`` an upload, a preview or a
people file becomes a job; below it the request answers as before. No record text or e-mail in job lists, and a
people import keeps only counts with the job (ADR-052). Test people use made-up names at example domains."""

from __future__ import annotations

import dataclasses
import json
import threading

import pytest
from job_harness import Worker, dataset_worker

from lighthouse_poc import dataset_jobs
from lighthouse_poc.config import JobsConfig, load_profile
from tests.test_access_enforcement import Person, _app

AP = "/api/access/orgs/agenticplatform/people"
HEAD = "email,display_name,roles\r\n"


@pytest.fixture
def small_line(monkeypatch):
    """The worker reaches the platform tables here, and two records or rows are the most answered inline."""
    monkeypatch.setattr(dataset_jobs, "reaches_platform", lambda profile: True)

    def build(services):
        jobs = dataclasses.replace(services.profile.jobs, inline_records=2)
        services.profile = dataclasses.replace(services.profile, jobs=jobs)
        return services

    return build


def _people_file(count: int) -> bytes:
    rows = "".join(f"person{i}@example.com,Person {i},viewer\r\n" for i in range(count))
    return (HEAD + rows + "bad,Bad Mail,viewer\r\n").encode()


def _upload(person, data, check=False):
    return person.client.post(
        f"{AP}/import{'?check=1' if check else ''}",
        files={"file": ("people.csv", data, "text/csv")},
        headers={"x-lighthouse-csrf": person.client.cookies.get("lh_csrf")},
    )


# ------------------------------------------------------------------ the line
def test_the_inline_line_is_read_from_the_profile():
    assert JobsConfig().inline(200, 256 * 1024) and not JobsConfig().inline(201) and not JobsConfig().inline(1, 300_000)
    profile = load_profile("local", env={})
    assert profile.jobs.inline_records == 200 and profile.jobs.inline_bytes == 256 * 1024


def test_without_platform_tables_everything_stays_inline():
    assert not dataset_jobs.reaches_platform(load_profile("local", env={}))


# ------------------------------------------------------------------ people files
def test_a_large_people_file_is_a_job_that_keeps_counts_and_audits_each_row(small_line):
    app, runtime, _ = _app()
    services = small_line(app.state.services)
    admin = Person(app, "ap-admin")
    with dataset_worker(services, runtime) as worker:
        started = _upload(admin, _people_file(3))
        assert started.status_code == 202, started.text
        job_id = started.json()["job_id"]
        worker.wait(job_id)
    stored = services.job_service.store
    with stored.transaction() as tx:
        result = tx.get(job_id).result
    assert result == {"summary": {"rows": 4, "add": 3, "update": 0, "unchanged": 0, "faults": 1}}
    assert "@" not in json.dumps(admin.get("/api/jobs").json())  # lists and the job keep no e-mail
    events = runtime.store.audit_of_request(job_id, "person.import.row")
    assert len(events) == 4 and not any("@" in json.dumps(e, default=str) for e in events)
    read = admin.get(f"{AP}/import/{job_id}").json()
    assert read["status"] == "succeeded" and [r["applied"] for r in read["rows"]] == [
        "added",
        "added",
        "added",
        "not added",
    ]
    assert read["rows"][0]["email"] == "person0@example.com" and "person2@example.com" in read["csv"]
    assert read["rows"][3]["email"] == "" and read["rows"][3]["fault"]  # a refused row: its reason, no address
    assert {"person0@example.com", "person2@example.com"} <= {
        p.email for p, _ in runtime.store.people("agenticplatform", 100, 0, None, None)[0]
    }


def test_another_person_cannot_read_the_import(small_line):
    app, runtime, _ = _app()
    services = small_line(app.state.services)
    with dataset_worker(services, runtime) as worker:
        job_id = _upload(Person(app, "ap-admin"), _people_file(3)).json()["job_id"]
        worker.wait(job_id)
    other = Person(app, "platform-admin")
    assert other.get(f"{AP}/import/{job_id}").status_code == 404
    assert Person(app, "ap-admin").get(f"/api/access/orgs/group-benefits/people/import/{job_id}").status_code == 404


def test_a_small_file_and_a_preview_stay_inline(small_line):
    app, _, _ = _app()
    small_line(app.state.services)
    admin = Person(app, "ap-admin")
    assert _upload(admin, _people_file(1)).status_code == 200
    assert _upload(admin, _people_file(5), check=True).status_code == 200  # a check writes nothing: never a job


def test_a_person_who_may_not_manage_people_starts_no_job(small_line):
    app, _, _ = _app()
    small_line(app.state.services)
    assert _upload(Person(app, "ap-viewer"), _people_file(3)).status_code in (403, 404)
    assert Person(app, "ap-admin").get("/api/jobs").json()["total"] == 0


# ------------------------------------------------------------------ dataset uploads
class Datasets:
    """A dataset store that records what it was asked to write."""

    def __init__(self):
        self.saved: list[tuple] = []

    def full_name(self, use_case, suffix):
        return f"{use_case}_{suffix}"

    def golden_name(self, use_case):
        return f"{use_case}_golden"

    def golden_status(self, use_case):
        return {"adopted": False}

    def exists(self, name, use_case):
        return any(s[1] == use_case and f"{s[1]}_{s[2]}" == name for s in self.saved)

    def create(self, use_case, suffix, records, variables, user=None, note=None):
        self.saved.append(("create", use_case, suffix, len(records)))
        return {"name": f"{use_case}_{suffix}", "version": 1, "records": len(records), "use_case": use_case}


def _records(count):
    return [{"inputs": {"case": f"case {i}"}, "expectations": {"label": "x"}} for i in range(count)]


def test_a_large_upload_is_saved_by_a_job_and_claimed_at_once(small_line):
    app, runtime, _ = _app()
    services = small_line(app.state.services)
    store = Datasets()
    services.catalog._datasets_service = store
    developer = Person(app, "ap-developer")
    body = {"use_case": "intake_triage", "name": "march", "records": _records(3)}
    save, both_posted = store.create, threading.Event()

    def held(*args, **kwargs):  # the save ends only after the second click, however fast the worker is
        both_posted.wait(30)
        return save(*args, **kwargs)

    store.create = held
    with dataset_worker(services, runtime) as worker:
        try:
            started = developer.post("/api/datasets", body)
            assert started.status_code == 202, started.text
            again = developer.post("/api/datasets", body)  # the same upload clicked twice: the same job (QD-4)
            assert again.json()["job_id"] == started.json()["job_id"]
        finally:
            both_posted.set()
        worker.wait(started.json()["job_id"])
    read = developer.get(f"/api/datasets/jobs/{started.json()['job_id']}").json()
    assert read["status"] == "succeeded" and read["result"]["name"] == "intake_triage_march"
    assert store.saved == [("create", "intake_triage", "march", 3)]
    assert runtime.store.resource_org("dataset", "intake_triage_march") is not None
    assert "case 0" not in json.dumps(developer.get("/api/jobs").json())
    assert Person(app, "ap-reviewer").get(f"/api/datasets/jobs/{started.json()['job_id']}").status_code == 404
    taken = developer.post("/api/datasets", body)  # the same name after the job ended: refused at once, no job
    assert taken.status_code == 400 and "already exists" in taken.json()["detail"]


def test_a_small_upload_answers_inline(small_line):
    app, _, _ = _app()
    services = small_line(app.state.services)
    services.catalog._datasets_service = Datasets()
    done = Person(app, "ap-developer").post(
        "/api/datasets", {"use_case": "intake_triage", "name": "few", "records": _records(2)}
    )
    assert done.status_code == 200 and done.json()["name"] == "intake_triage_few"


def test_a_large_preview_is_kept_for_its_person_and_lists_show_counts(small_line):
    app, _, _ = _app()
    services = small_line(app.state.services)
    developer = Person(app, "ap-developer")
    with Worker(services) as worker:
        started = developer.post("/api/datasets/preview", {"use_case": "intake_triage", "records": _records(3)})
        assert started.status_code == 202, started.text
        worker.wait(started.json()["job_id"])
    read = developer.get(f"/api/datasets/jobs/{started.json()['job_id']}").json()
    assert read["status"] == "succeeded" and len(read["result"]["records"]) == 3
    listed = json.dumps(developer.get("/api/jobs").json())
    assert "case 1" not in listed and '"records": 3' in listed


# ------------------------------------------------------------------ seed import from the CLI
class _Args:
    app_name, prompt_schema, experiment, include_usage = "app", None, None, False


def _cli_ctx(kind):
    import io
    from types import SimpleNamespace

    profile = SimpleNamespace(ops_store=SimpleNamespace(kind=kind), jobs=JobsConfig())
    return SimpleNamespace(profile=profile, logger=None, out=io.StringIO())


def test_seed_import_in_the_background_needs_the_operational_store(capsys):
    from pathlib import Path
    from types import SimpleNamespace

    from lighthouse_poc import cli

    names = SimpleNamespace(prefix="dev_")
    assert cli._queue_seed_import(_cli_ctx("none"), _Args(), names, Path("seed/demo")) == 2
    assert "without --background" in capsys.readouterr().err


def test_seed_import_in_the_background_queues_one_job(monkeypatch):
    from pathlib import Path
    from types import SimpleNamespace

    from lighthouse_poc import cli, jobs

    queued = []

    class Service:
        def enqueue(self, requester, kind, payload):
            queued.append((requester, kind, payload))
            return SimpleNamespace(created=True, job=SimpleNamespace(job_id="job-1"))

    monkeypatch.setattr(jobs, "build_job_service", lambda profile, **kw: Service())
    ctx = _cli_ctx("postgres")
    assert cli._queue_seed_import(ctx, _Args(), SimpleNamespace(prefix="dev_"), Path("seed/demo")) == 0
    ((requester, kind, payload),) = queued
    assert kind == dataset_jobs.SEED_IMPORT and payload.directory.endswith("seed/demo")
    assert payload.prompt_schema == "dev_lighthouse" and requester.org_id is None
    assert "job-1" in ctx.out.getvalue()


def test_the_worker_builds_its_access_runtime_without_a_deadlock(monkeypatch):
    """``once_per_profile`` holds one lock: the SQL functions are built before the access runtime, never inside its build."""
    import threading
    from types import SimpleNamespace

    from lighthouse_poc.access import runtime as access_runtime
    from lighthouse_poc.platform import ops_jobs

    monkeypatch.setattr(ops_jobs, "_built", {})
    monkeypatch.setattr(
        dataset_jobs,
        "platform_sql",
        lambda profile, logger: ops_jobs.once_per_profile(profile, "platform_sql", lambda: ("q", "e")),
    )
    built = []
    monkeypatch.setattr(
        access_runtime.AccessRuntime,
        "build",
        classmethod(lambda cls, profile, sql, logger: built.append(sql()) or "runtime"),
    )
    done = []
    worker = threading.Thread(
        target=lambda: done.append(dataset_jobs.access_admin(SimpleNamespace(), None)), daemon=True
    )
    worker.start()
    worker.join(5)
    assert done == ["runtime"] and built == [("q", "e")]
