"""US1 findings (docs/spec-use-case-studio.md, "US1 findings"): MLflow behaviours the scorer and
dataset design relies on, pinned on a throwaway local SQLite store so an MLflow upgrade that changes
one of them fails here first. No server, no model calls."""
from __future__ import annotations

import sqlite3

import mlflow
import pytest
from mlflow.exceptions import MlflowException
from mlflow.genai.judges import make_judge
from mlflow.genai.scorers import Guidelines, RegexMatch, get_scorer, scorer
from mlflow.genai.scorers.registry import list_scorer_versions


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    db = tmp_path_factory.mktemp("mlflow") / "m.db"
    previous = mlflow.get_tracking_uri()
    mlflow.set_tracking_uri(f"sqlite:///{db}")
    mlflow.set_experiment("us1-capabilities")
    yield db
    mlflow.set_tracking_uri(previous)


def test_judges_register_with_versions_and_old_versions_load(store):
    make_judge(name="plain", instructions="Is {{ outputs }} polite?", model="openai:/x",
               feedback_value_type=bool).register(name="plain")
    make_judge(name="plain", instructions="Is {{ outputs }} polite and short?", model="openai:/x",
               feedback_value_type=bool).register(name="plain")
    assert sorted(v for _, v in list_scorer_versions(name="plain")) == [1, 2]
    assert "short" not in get_scorer(name="plain", version=1).instructions
    Guidelines(name="tone", guidelines=["polite"], model="openai:/x").register(name="tone")
    assert get_scorer(name="tone").guidelines == ["polite"]


def test_builtin_deterministic_scorers_register_with_versions(store):
    RegexMatch(name="no_amount", pattern=r"\$\s?\d").register(name="no_amount")
    RegexMatch(name="no_amount", pattern=r"\$\s?\d+").register(name="no_amount")
    assert sorted(v for _, v in list_scorer_versions(name="no_amount")) == [1, 2]


def test_code_scorers_are_refused_outside_databricks(store, monkeypatch):
    monkeypatch.delenv("MLFLOW_SERVER_ENABLE_CUSTOM_SCORERS", raising=False)

    @scorer
    def has_reply(outputs) -> bool:
        return "reply" in (outputs or {})

    with pytest.raises(MlflowException, match="disabled by default outside of Databricks"):
        has_reply.register(name="has_reply")


def test_registration_stores_extra_headers_so_credentials_must_never_be_registered(store):
    fake = "FAKE-KEY-not-a-secret"
    Guidelines(name="leaky", guidelines=["polite"], model="openai:/x",
               extra_headers={"apikey": fake}).register(name="leaky")
    rows = sqlite3.connect(store).execute("SELECT * FROM scorer_versions").fetchall()
    assert any(fake in str(cell) for row in rows for cell in row)


def test_open_source_datasets_have_records_but_no_versions(store):
    from mlflow.genai import datasets
    dataset = datasets.create_dataset(name="us1_golden")
    dataset.merge_records([{"inputs": {"q": "a"}, "expectations": {"f": 1}}])
    dataset.merge_records([{"inputs": {"q": "b"}, "expectations": {"f": 2}}])
    again = datasets.get_dataset(dataset_id=dataset.dataset_id)
    assert len(again.to_df()) == 2 and again.version is None
    with pytest.raises(NotImplementedError, match="only supported for Databricks"):
        again.list_versions()
