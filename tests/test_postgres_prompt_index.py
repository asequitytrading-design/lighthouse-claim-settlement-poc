"""PF12: the index of prompts, versions and experiments equals MLflow and is right after every change (ADR-063).

Runs against a local Postgres (LIGHTHOUSE_TEST_PG_URL; each test has an operational schema of its own) and the test
session's real MLflow store (SQLite, ``conftest.py``). Each test names its prompts with a prefix of its own and removes
them, so the tests do not see each other's.
"""

import logging
import os
import threading
import uuid
from dataclasses import replace

import mlflow
import pytest

from lighthouse_poc.approval import TAG
from lighthouse_poc.prompt_index import changes
from lighthouse_poc.prompt_index.changes import changing, changing_experiment
from lighthouse_poc.prompt_index.indexer import PromptIndexer
from lighthouse_poc.prompt_index.postgres import PostgresPromptIndex
from lighthouse_poc.prompt_index.rows import prompt_summary
from lighthouse_poc.prompt_registry import MLflowPromptRegistry

URL = os.environ.get("LIGHTHOUSE_TEST_PG_URL")
pytestmark = pytest.mark.skipif(not URL, reason="LIGHTHOUSE_TEST_PG_URL not set (local Postgres only)")
LOG = logging.getLogger("test_postgres_prompt_index")
SECRET = "TEMPLATE-TEXT-THAT-MUST-NEVER-REACH-THE-INDEX"


class Kit:
    def __init__(self, index, indexer, registry, client, prefix, schema, query):
        self.index, self.indexer, self.registry, self.client = index, indexer, registry, client
        self.prefix, self.schema, self.query = prefix, schema, query
        self.created: list[str] = []

    def name(self, tag: str = "p") -> str:
        name = f"{self.prefix}{tag}"
        self.created.append(name)
        return name

    def rows(self, name):
        return [r for r in self.index.prompts() if r["name"] == name]


@pytest.fixture()
def kit():
    from lighthouse_poc.config import OpsStoreConfig, load_profile
    from lighthouse_poc.platform import ops_sql
    from lighthouse_poc.platform.ops_store import OpsMigrator, OpsStore

    schema, prefix = f"t_pi_{uuid.uuid4().hex[:8]}", f"pf12t_{uuid.uuid4().hex[:6]}_"
    config = OpsStoreConfig(kind="postgres", url=URL, schema=schema)
    store = OpsStore(config)
    OpsMigrator(store, LOG).upgrade(queue=False)
    profile = replace(load_profile("local-postgres"), ops_store=config)
    query, execute = ops_sql.ops_sql(profile, LOG, "prompt_index", store)
    index = PostgresPromptIndex(query, execute, schema)
    registry, client = MLflowPromptRegistry(LOG), mlflow.MlflowClient()
    indexer = PromptIndexer(registry, client, index, LOG, prompt_filter=f"name LIKE '{prefix}%'")
    made = Kit(index, indexer, registry, client, prefix, schema, query)
    changes.install(indexer)
    yield made
    changes.install(None)
    for name in made.created:
        try:
            for version in client.search_prompt_versions(name):
                try:
                    client.delete_prompt_version(name, str(version.version))
                except Exception:  # an alias keeps a version: remove the aliases first
                    for alias in list(getattr(version, "aliases", None) or []):
                        client.delete_prompt_alias(name, alias)
                    client.delete_prompt_version(name, str(version.version))
            client.delete_prompt(name)
        except Exception:
            pass
    for e in client.search_experiments(filter_string=f"name LIKE '{prefix}%'"):
        client.delete_experiment(e.experiment_id)
    for engines in ops_sql._engines.pop("prompt_index", (None, None, None))[1:]:
        if engines is not None:
            engines.dispose()
    from sqlalchemy import create_engine, text

    from lighthouse_poc.platform.ops_store import sqlalchemy_url

    engine = create_engine(sqlalchemy_url(URL))
    with engine.begin() as connection:
        connection.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
    engine.dispose()


def test_every_kind_of_change_shows_in_the_index_at_once(kit):
    name = kit.name()
    kit.registry.register(name, f"hello {{{{x}}}} {SECRET}", "first")
    row = kit.rows(name)[0]
    assert (row["versions"], row["latest_version"], row["published_version"]) == (1, "1", None)
    assert kit.index.marks() == {}  # the mark is cleared once the change is read back

    kit.registry.register(name, "hello {{x}} {{y}}", "second", tags={"lighthouse_registered_by": "someone"})
    assert kit.rows(name)[0]["versions"] == 2 and kit.rows(name)[0]["latest_version"] == "2"

    with changing(name):
        kit.client.set_prompt_alias(name, "champion", 2)
    assert kit.rows(name)[0]["published_version"] == "2"
    assert [v["status"] for v in kit.index.prompt_versions(name)] == ["published", "pending review"]

    with changing(name):
        kit.client.set_prompt_version_tag(name, "1", f"{TAG}decision", "approved")
    assert [v["status"] for v in kit.index.prompt_versions(name)] == ["published", "approved"]
    assert kit.rows(name)[0]["approved_versions"] == ["2", "1"]

    kit.registry.set_prompt_tag(name, "team", "claims")
    assert kit.rows(name)[0]["tags"]["team"] == "claims"

    kit.registry.delete_alias(name, "champion")
    assert kit.rows(name)[0]["published_version"] is None and kit.index.prompt_versions(name)[0]["aliases"] == []

    kit.registry.delete_version(name, "2")
    assert kit.rows(name)[0]["versions"] == 1 and [v["version"] for v in kit.index.prompt_versions(name)] == ["1"]

    kit.registry.delete_version(name, "1")
    kit.registry.delete_prompt(name)
    assert kit.rows(name) == [] and kit.index.prompt_versions(name) == [] and kit.index.marks() == {}


def test_a_retired_prompt_shows_as_retired_with_who_and_when(kit):
    from lighthouse_poc.config import load_profile
    from lighthouse_poc.prompt_service import PromptRegistryService

    name = kit.name()
    kit.registry.register(name, "text {{a}}", "only")
    service = PromptRegistryService(load_profile("local"), LOG, registry=kit.registry, client=kit.client)
    service._mark_retired(name, ["1"], "a-person")
    row = kit.rows(name)[0]
    assert row["retired"] is True and row["retired_info"]["by"] == "a-person"


def test_experiments_follow_a_change_made_here_and_leave_only_after_a_complete_listing(kit):
    with changing_experiment():
        experiment_id = kit.client.create_experiment(f"{kit.prefix}exp")
    assert [e["name"] for e in kit.index.experiments() if e["name"].startswith(kit.prefix)] == [f"{kit.prefix}exp"]
    with changing_experiment(experiment_id):
        kit.client.rename_experiment(experiment_id, f"{kit.prefix}renamed")
    assert [e["name"] for e in kit.index.experiments() if e["name"].startswith(kit.prefix)] == [f"{kit.prefix}renamed"]
    kit.client.delete_experiment(experiment_id)  # directly in MLflow: the index keeps it until a complete check
    assert any(e["name"] == f"{kit.prefix}renamed" for e in kit.index.experiments())
    assert kit.indexer.check_experiments().result == "ok"
    assert not any(e["name"] == f"{kit.prefix}renamed" for e in kit.index.experiments())


def test_mlflow_down_during_a_check_changes_nothing_and_says_so(kit):
    name = kit.name()
    kit.registry.register(name, "a {{b}}", "first")
    before = (kit.rows(name), kit.index.prompt_versions(name))

    class Down:
        def search_prompts(self, **kwargs):
            raise ConnectionError("MLflow is down")

        get_prompt = search_prompts

    down = PromptIndexer(kit.registry, Down(), kit.index, LOG)
    report = down.check()
    assert (report.result, report.error_type, report.removed) == ("failed", "ConnectionError", 0)
    assert (kit.rows(name), kit.index.prompt_versions(name)) == before  # nothing was emptied
    state = kit.index.state()["checks"]["prompts"]
    assert state["result"] == "failed" and state["error_type"] == "ConnectionError" and "MLflow" not in str(state)


def test_a_failure_between_the_write_and_the_reading_leaves_the_mark_and_the_check_repairs_it(kit, monkeypatch):
    name = kit.name()
    kit.registry.register(name, "a {{b}}", "first")
    broken = {"on": True}
    real = kit.indexer.snapshot

    def snapshot(prompt):
        if broken["on"]:
            raise TimeoutError("the read failed")
        return real(prompt)

    monkeypatch.setattr(kit.indexer, "snapshot", snapshot)
    kit.registry.register(name, "a {{b}} {{c}}", "second")  # MLflow has v2; the read back fails
    assert (
        kit.index.marks().keys() == {name} and kit.rows(name)[0]["versions"] == 1
    )  # the page is stale, the mark says so
    broken["on"] = False
    report = kit.indexer.check()
    assert report.result in ("ok", "partial") and kit.index.marks() == {}
    assert kit.rows(name)[0]["versions"] == 2


def test_two_changes_at_once_end_with_the_newer_read(kit):
    name = kit.name()
    kit.registry.register(name, "a {{b}}", "first")
    old_reader = kit.index.now()  # a slow reader starts here and has read version 1 only
    old = kit.indexer.snapshot(name)
    kit.registry.register(name, "a {{b}} {{c}}", "second")
    assert kit.rows(name)[0]["versions"] == 2
    kit.index.replace_prompt(old, old_reader)  # it finishes last, but its read started first
    assert kit.rows(name)[0]["versions"] == 2 and [v["version"] for v in kit.index.prompt_versions(name)] == ["2", "1"]


def test_a_mark_is_cleared_only_by_a_read_that_started_after_it(kit):
    name = kit.name()
    kit.registry.register(name, "a {{b}}", "first")
    early = kit.index.now()
    kit.index.mark(name)
    kit.index.clear_mark(name, early)  # a read that began before the mark
    assert name in kit.index.marks()
    kit.index.clear_mark(name, kit.index.now())
    assert kit.index.marks() == {}


def test_a_prompt_deleted_in_mlflow_leaves_only_after_a_complete_listing(kit):
    name, kept = kit.name("a"), kit.name("b")
    kit.registry.register(name, "a {{x}}", "one")
    kit.registry.register(kept, "b {{x}}", "one")
    kit.client.delete_prompt_version(name, "1")  # directly in MLflow, not through Nebula
    kit.client.delete_prompt(name)
    assert kit.rows(name)  # the index does not know yet

    class Half:
        """A listing that stops half way with an error."""

        def search_prompts(self, **kwargs):
            raise TimeoutError("page 2 failed")

    assert PromptIndexer(kit.registry, Half(), kit.index, LOG).check().result == "failed"
    assert kit.rows(name) and kit.rows(kept)  # nothing left the index
    complete = kit.indexer.check()
    assert complete.removed == 1 and kit.rows(name) == [] and kit.rows(kept)


def test_a_check_reads_marked_and_never_read_prompts_first_a_few_per_round_until_it_is_complete(kit):
    names = [kit.name(str(i)) for i in range(5)]
    for n in names:  # made directly in MLflow, not through Nebula: the index has never read them
        mlflow.genai.register_prompt(name=n, template="t {{a}}", commit_message="c")
    small = PromptIndexer(
        kit.registry,
        kit.client,
        kit.index,
        LOG,
        prompt_filter=f"name LIKE '{kit.prefix}%'",
        stale_seconds=3600,
        per_round=2,
    )
    rounds = [small.check() for _ in range(3)]
    assert [(r.result, r.read, r.due) for r in rounds] == [("partial", 2, 3), ("partial", 2, 1), ("ok", 1, 0)]
    assert {r["name"] for r in kit.index.prompts()} >= set(names)
    assert kit.index.state()["checks"]["prompts"]["result"] == "ok"
    assert small.check().read == 0  # complete and fresh: nothing is read again
    kit.index.mark(names[4])
    again = small.check()
    assert again.read == 1 and kit.index.marks() == {}  # a marked prompt is read at once, whatever its age


def test_index_and_direct_reading_give_the_same_rows(kit):
    from lighthouse_poc.config import load_profile
    from lighthouse_poc.prompt_service import PromptRegistryService

    a, b = kit.name("a"), kit.name("b")
    for name in (a, b):
        kit.registry.register(name, f"one {{{{x}}}} {SECRET}", "first", tags={"lighthouse_registered_by": "a-person"})
        kit.registry.register(name, "two {{x}} {{y}}", "second")
    with changing(a):
        kit.client.set_prompt_alias(a, "champion", 1)
        kit.client.set_prompt_version_tag(a, "2", f"{TAG}decision", "rejected")
    service = PromptRegistryService(load_profile("local"), LOG, registry=kit.registry, client=kit.client)
    for name in (a, b):
        direct = service.versions(name)
        indexed = kit.index.prompt_versions(name)
        assert [v["version"] for v in indexed] == [v["version"] for v in direct]
        for d, i in zip(direct, indexed):
            assert (
                i["status"],
                i["aliases"],
                i["variables"],
                i["is_chat"],
                i["change_note"],
                i["review"],
                i["retired"],
            ) == (
                d["status"],
                d["aliases"],
                d["variables"],
                d["is_chat"],
                d["commit_message"],
                d["review"],
                d["retired"],
            )
            assert i["tags"] == d["tags"] and i["created_ms"] == d["created_ms"]
        summary = prompt_summary(name, direct)
        row = kit.rows(name)[0]
        for key in (
            "short_name",
            "versions",
            "latest_version",
            "published_version",
            "approved_versions",
            "pending_versions",
            "retired",
            "retired_info",
            "created_by",
            "updated_ms",
        ):
            assert row[key] == summary[key], key


def test_no_prompt_text_reaches_any_column(kit):
    name = kit.name()
    kit.registry.register(name, f"say {{{{x}}}} {SECRET}", "first")
    kit.registry.register(name, f"again {SECRET}", "second")
    with changing(name):
        kit.client.set_prompt_alias(name, "champion", 1)
    for table in ("prompt_index", "prompt_version_index", "experiment_index", "index_state"):
        dump = " ".join(r["row"] for r in kit.query(f"SELECT row_to_json(t)::text AS row FROM {kit.schema}.{table} t"))
        assert SECRET not in dump, table
    assert kit.index.prompt_versions(name)[1]["variables"] == [
        "x"
    ]  # the names of the variables are there, not the text


def test_a_change_still_succeeds_when_the_index_cannot_be_written(kit, monkeypatch):
    name = kit.name()
    kit.registry.register(name, "a {{b}}", "first")

    def down(*args, **kwargs):
        raise ConnectionError("the operational store is down")

    monkeypatch.setattr(kit.index, "mark", down)
    monkeypatch.setattr(kit.index, "replace_prompt", down)
    kit.registry.register(name, "a {{b}} {{c}}", "second")  # no error, MLflow has it
    assert len(list(kit.client.search_prompt_versions(name))) == 2
    assert kit.rows(name)[0]["versions"] == 1  # the index is behind until the next check


def test_without_an_operational_store_the_helpers_do_nothing_and_pages_read_mlflow():
    from lighthouse_poc.config import load_profile
    from lighthouse_poc.prompt_index.runtime import build_indexer, build_index

    profile = load_profile("local")
    assert (
        profile.ops_store.kind == "none"
        and build_indexer(profile, LOG) is None
        and not build_index(profile, LOG).enabled
    )
    ran = []
    with changing("anything"):
        ran.append(True)
    with changing_experiment():
        ran.append(True)
    assert ran == [True, True]


def test_the_scheduled_check_and_the_job_run_the_same_round_and_report_counts_only(kit, monkeypatch):
    from lighthouse_poc.config import load_profile
    from lighthouse_poc.platform import ops_jobs
    from lighthouse_poc.prompt_index import runtime

    name = kit.name()
    mlflow.genai.register_prompt(name=name, template=f"x {{{{y}}}} {SECRET}", commit_message="made directly in MLflow")
    monkeypatch.setattr(runtime, "build_indexer", lambda profile, logger: kit.indexer)
    profile = load_profile("local-postgres")
    result = ops_jobs.prompt_index_check(profile, LOG)
    assert result["prompts"] == "ok" and result["experiments"] == "ok" and result["prompts_read"] >= 1
    assert kit.rows(name)  # a change made directly in MLflow is in the index after the next check
    assert SECRET not in str(result) and all(not isinstance(v, (dict, list)) for v in result.values())


def test_a_check_counts_prompts_changed_directly_in_mlflow_and_not_those_changed_here_or_marked(kit):
    name = kit.name()
    kit.registry.register(name, "a {{b}}", "first")  # changed here: indexed at once
    every_time = PromptIndexer(
        kit.registry, kit.client, kit.index, LOG, prompt_filter=f"name LIKE '{kit.prefix}%'", stale_seconds=0.0
    )
    assert every_time.check().corrected == 0  # the index already said what MLflow says
    kit.client.set_prompt_alias(name, "champion", 1)  # directly in MLflow, no helper, no mark
    report = every_time.check()
    assert report.corrected == 1 and kit.rows(name)[0]["published_version"] == "1"
    assert every_time.check().corrected == 0  # corrected once
    kit.index.mark(name)  # a change of ours that was not read back: its difference is expected, not drift
    kit.client.set_prompt_tag(name, "k", "v")
    assert every_time.check().corrected == 0 and kit.rows(name)[0]["tags"]["k"] == "v"


def test_a_check_that_could_not_finish_fails_the_job_and_names_only_types(kit, monkeypatch):
    from lighthouse_poc.config import load_profile
    from lighthouse_poc.exceptions import LighthouseError
    from lighthouse_poc.platform import ops_jobs
    from lighthouse_poc.prompt_index import runtime

    class Down:
        def search_prompts(self, **kwargs):
            raise ConnectionError("MLflow is down: secret detail")

        search_experiments = get_prompt = search_prompts

    down = PromptIndexer(kit.registry, Down(), kit.index, LOG)
    monkeypatch.setattr(runtime, "build_indexer", lambda profile, logger: down)
    with pytest.raises(LighthouseError) as raised:  # the job fails in Activity; the schedule records the error's type
        ops_jobs.prompt_index_check(load_profile("local-postgres"), LOG)
    assert "ConnectionError" in str(raised.value) and "secret detail" not in str(raised.value)


# ---------------------------------------------------------------- review fixes of PR #285 (M1-M3, S1)
class Clocked(PostgresPromptIndex):
    """The real index with a clock the test moves: a test never waits for time to pass."""

    def __init__(self, query, execute, schema, start):
        super().__init__(query, execute, schema)
        self.at = start

    def now(self):
        return self.at


def test_m1_more_prompts_than_one_round_reads_still_end_in_a_complete_check(kit):
    from datetime import timedelta

    names = [kit.name(f"{i:03d}") for i in range(100)]
    for n in names:  # directly in MLflow: the index has never read them
        mlflow.genai.register_prompt(name=n, template="t {{a}}", commit_message="c")
    clocked = Clocked(kit.query, kit.index._execute, kit.schema, kit.index.now())
    indexer = PromptIndexer(
        kit.registry, kit.client, clocked, LOG, prompt_filter=f"name LIKE '{kit.prefix}%'", stale_seconds=240.0
    )
    results = []
    for _ in range(3):  # the schedule's rounds, 300 s apart on the test's clock
        results.append(indexer.check())
        clocked.at += timedelta(seconds=300)
    assert [r.result for r in results] == ["partial", "partial", "ok"]
    assert [r.read for r in results] == [40, 40, 20]
    assert len(clocked.prompts()) == 100 and clocked.pass_started() is None
    assert clocked.state()["checks"]["prompts"]["checked_at"] is not None  # the Index age can be met
    # the next pass starts when the last complete check is old enough, and reads everything again over its rounds
    assert indexer.check().result == "partial" and clocked.pass_started() is not None


def test_m1_one_run_goes_on_with_the_pass_until_it_is_complete(kit):
    for i in range(7):
        mlflow.genai.register_prompt(name=kit.name(str(i)), template="t {{a}}", commit_message="c")
    small = PromptIndexer(
        kit.registry, kit.client, kit.index, LOG, prompt_filter=f"name LIKE '{kit.prefix}%'", per_round=3
    )
    prompts, experiments = small.run()
    assert (prompts.result, prompts.read, experiments.result) == ("ok", 7, "ok")
    assert kit.index.state()["checks"]["prompts"]["result"] == "ok"


def test_m2_an_alias_that_could_not_be_read_keeps_the_row_and_the_mark_and_the_round_is_not_ok(kit, monkeypatch):
    name = kit.name()
    kit.registry.register(name, "a {{b}}", "first")
    with changing(name):
        kit.client.set_prompt_alias(name, "champion", 1)
    assert kit.rows(name)[0]["published_version"] == "1"

    def unreadable(*args, **kwargs):
        raise TimeoutError("MLflow did not answer")

    with changing(name):
        kit.client.set_prompt_tag(name, "k", "v")
        monkeypatch.setattr(kit.registry, "_alias_map", lambda client, prompt: None)  # the one-call alias read failed
        monkeypatch.setattr(mlflow.MlflowClient, "get_prompt_version", unreadable)
    assert kit.rows(name)[0]["published_version"] == "1"  # not stored as "not published"
    assert name in kit.index.marks()
    report = kit.indexer.check()
    assert report.result == "partial" and name in kit.index.marks() and kit.rows(name)[0]["published_version"] == "1"
    monkeypatch.undo()
    assert kit.indexer.check().result == "ok" and kit.index.marks() == {}
    assert kit.rows(name)[0]["tags"]["k"] == "v"


def test_m3_an_older_read_does_not_bring_back_a_deleted_version(kit):
    name = kit.name()
    kit.registry.register(name, "a {{b}}", "first")
    kit.registry.register(name, "a {{b}} {{c}}", "second")
    started = kit.index.now()
    old = kit.indexer.snapshot(name)  # a slow reader that has seen versions 1 and 2
    kit.registry.delete_version(name, "2")
    kit.index.replace_prompt(old, started)  # it finishes after the deletion was read
    assert [v["version"] for v in kit.index.prompt_versions(name)] == ["1"] and kit.rows(name)[0]["versions"] == 1


def test_m3_an_older_read_does_not_bring_back_a_deleted_prompt(kit):
    name = kit.name()
    kit.registry.register(name, "a {{b}}", "first")
    started = kit.index.now()
    old = kit.indexer.snapshot(name)
    kit.registry.delete_version(name, "1")
    kit.client.delete_prompt(name) if kit.rows(name) else None
    kit.indexer.settle(name)
    assert kit.rows(name) == []
    kit.index.replace_prompt(old, started)
    assert kit.rows(name) == [] and kit.index.prompt_versions(name) == []
    kit.registry.register(name, "a {{b}}", "again")  # a prompt made again later is accepted
    assert kit.rows(name) and [v["version"] for v in kit.index.prompt_versions(name)]


def test_m3_an_older_read_does_not_bring_back_a_deleted_experiment(kit):
    exp_name = f"{kit.prefix}exp"
    kit.client.create_experiment(exp_name)
    assert kit.indexer.check_experiments().result == "ok"
    old = [r for r in kit.indexer.experiment_rows() if r.name == exp_name]
    assert old
    started = kit.index.now()
    kit.client.delete_experiment(old[0].experiment_id)
    kit.indexer.check_experiments()  # a complete listing no longer names it
    assert all(r["name"] != exp_name for r in kit.index.experiments())
    kit.index.replace_experiments(old, started, complete=False)
    assert all(r["name"] != exp_name for r in kit.index.experiments())


def test_s1_a_mark_for_a_prompt_that_was_never_created_is_cleared_by_the_check(kit):
    name = kit.name()
    kit.index.mark(name)  # the change failed after the mark, the prompt is not in MLflow and not listed
    report = kit.indexer.check()
    assert kit.index.marks() == {} and kit.rows(name) == [] and report.result == "ok"


def test_s4_both_engines_of_the_shared_connection_are_in_autocommit_and_an_untyped_error_is_not_its_own_cause(kit):
    from lighthouse_poc.platform import ops_sql

    kit.query("SELECT 1 AS one")  # opens the engines of this purpose
    reads, writes = ops_sql._engines["prompt_index"][1:]
    for engine in (reads, writes):  # no BEGIN around a read: one round trip
        with engine.connect() as connection:
            assert connection.connection.dbapi_connection.autocommit is True
    with pytest.raises(Exception) as raised:  # a missing table is not typed: it stays as it is
        kit.query(f"SELECT * FROM {kit.schema}.no_such_table")
    assert raised.value.__cause__ is not raised.value


def test_s3_an_experiment_made_by_activating_it_is_in_the_index(kit):
    from lighthouse_poc.config import load_profile
    from lighthouse_poc.tracking import activate_experiment

    name = f"{kit.prefix}activated"
    activate_experiment(load_profile("local-postgres"), LOG, name)
    assert any(r["name"] == name for r in kit.index.experiments())


def test_s2_status_compares_what_mlflow_says_and_not_only_names_and_marks(kit):
    name = kit.name()
    kit.registry.register(name, "a {{b}}", "first")
    assert not any(kit.indexer.compare().values())
    kit.client.set_prompt_alias(name, "champion", 1)  # directly in MLflow: same names, no mark, different content
    assert kit.indexer.compare()["differing"] == [name]
    kit.indexer.settle(name)
    assert not any(kit.indexer.compare().values())
    other = kit.name("x")
    mlflow.genai.register_prompt(name=other, template="t {{a}}", commit_message="c")
    assert kit.indexer.compare()["missing"] == [other]


def test_x148_the_tag_mlflow_adds_after_a_registration_does_not_make_the_index_differ(kit, monkeypatch):
    # register_prompt starts a thread that tags the prompt with its experiment after the call has returned:
    # the index may read the prompt before or after that, and must say the same either way
    key = "_mlflow_experiment_ids"
    release, tagged = threading.Event(), threading.Event()
    real = mlflow.MlflowClient.set_prompt_tag

    def set_prompt_tag(client, name, key, value):
        if key != "_mlflow_experiment_ids":
            return real(client, name, key, value)
        release.wait(60)  # only ends a broken run
        real(client, name, key, value)
        tagged.set()

    monkeypatch.setattr(mlflow.MlflowClient, "set_prompt_tag", set_prompt_tag)
    name = kit.name()
    kit.registry.register(name, "a {{b}}", "first")  # the index reads the prompt while MLflow's thread is held
    try:
        assert key not in (kit.client.get_prompt(name).tags or {})
    finally:
        release.set()
    assert tagged.wait(60) and kit.client.get_prompt(name).tags[key]
    assert not any(kit.indexer.compare().values())
    assert key not in kit.rows(name)[0]["tags"]
    kit.indexer.settle(name)  # read after the tag: the same row
    assert not any(kit.indexer.compare().values()) and key not in kit.rows(name)[0]["tags"]


# ---------------------------------------------------------------- second review of PR #285
def _direct(kit, count, tag=""):
    names = [kit.name(f"{tag}{i:02d}") for i in range(count)]
    for n in names:  # directly in MLflow: the index has never read them
        mlflow.genai.register_prompt(name=n, template="t {{a}}", commit_message="c")
    return names


def test_r2_one_prompt_that_cannot_be_read_does_not_make_a_run_list_again_and_again(kit):
    names = _direct(kit, 10)
    bad = names[3]
    real, listings = kit.indexer.snapshot, []

    def snapshot(name):
        if name == bad:
            raise TimeoutError("this prompt cannot be read")
        return real(name)

    kit.indexer.snapshot = snapshot
    complete = kit.indexer.complete_names
    kit.indexer.complete_names = lambda: listings.append(1) or complete()
    prompts, _ = kit.indexer.run(budget_seconds=30.0)
    assert prompts.result == "partial" and len(listings) <= 4  # a fixed small number of listings, not thousands
    assert len(kit.index.prompts()) == 9 and bad in kit.index.marks()  # the others are read, this one is marked
    # the pass is complete although one prompt is not: pages can use the index and read that one live
    assert kit.index.pass_started() is None and kit.index.state()["checks"]["prompts"]["checked_at"] is not None


def test_r2_checked_at_is_when_the_pass_started_and_a_round_outside_a_pass_never_moves_it(kit):
    from datetime import timedelta

    _direct(kit, 5)
    clocked = Clocked(kit.query, kit.index._execute, kit.schema, kit.index.now())
    start = clocked.at
    indexer = PromptIndexer(
        kit.registry,
        kit.client,
        clocked,
        LOG,
        prompt_filter=f"name LIKE '{kit.prefix}%'",
        stale_seconds=240.0,
        per_round=2,
    )
    assert indexer.check().result == "partial"  # 2 of 5 read
    clocked.at += timedelta(days=3)  # the machine slept; the pass is continued, not thrown away
    for _ in range(10):  # a pass of 5 prompts takes 3 rounds
        if indexer.check().result != "partial":
            break
        clocked.at += timedelta(seconds=1)
    else:
        raise AssertionError("the pass did not complete")
    assert clocked.state()["checks"]["prompts"]["checked_at"] == start  # the oldest row is as old as the pass
    clocked.at += timedelta(seconds=300)  # the next pass, on time and complete
    for _ in range(10):  # a pass of 5 prompts takes 3 rounds
        if indexer.check().result != "partial":
            break
        clocked.at += timedelta(seconds=1)
    else:
        raise AssertionError("the pass did not complete")
    shown = clocked.state()["checks"]["prompts"]["checked_at"]
    assert shown > start
    clocked.at += timedelta(seconds=10)  # well inside the interval: no new pass
    # outside a pass: a marked prompt that cannot be read, then one that can; the time stays
    name = kit.client.search_prompts(filter_string=f"name LIKE '{kit.prefix}%'")[0].name
    clocked.mark(name)
    real = indexer.snapshot
    indexer.snapshot = lambda n: (_ for _ in ()).throw(TimeoutError("down"))
    assert indexer.check().result == "partial"
    indexer.snapshot = real
    assert indexer.check().result == "ok" and clocked.pass_started() is None
    assert clocked.state()["checks"]["prompts"]["checked_at"] == shown


def test_r2_a_prompt_the_profile_names_but_nobody_registered_is_not_a_difference(kit):
    name = kit.name()
    kit.registry.register(name, "a {{b}}", "first")
    indexer = PromptIndexer(
        kit.registry,
        kit.client,
        kit.index,
        LOG,
        prompt_filter=f"name LIKE '{kit.prefix}%'",
        configured=f"{kit.prefix}nope",
    )
    assert not any(indexer.compare().values())
    assert indexer.check().result == "ok" and indexer.check().read == 0  # and it is not read again every round
