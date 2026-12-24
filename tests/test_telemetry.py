"""X-113 (ADR-057): the OpenTelemetry line, the trace context, spans, slow calls and the queued writer."""

from __future__ import annotations

import io
import json
import logging
import os

import pytest
from opentelemetry import trace
from sqlalchemy import create_engine, text

from lighthouse_poc import logging_config, telemetry
from lighthouse_poc.logging_config import JsonFormatter, LineHandler


def _line(message="thing_done", name="lighthouse_poc.test", exc_info=None, **fields) -> dict:
    record = logging.LogRecord(name, logging.INFO, __file__, 1, message, (), exc_info)
    record.__dict__.update(fields)
    return json.loads(JsonFormatter().format(record))


def test_a_line_follows_the_opentelemetry_log_data_model():
    line = _line(job_id="j1", http_status=200, error_type="ValueError", environment="local")
    assert line["body"] == "thing_done" and line["severity_text"] == "INFO" and line["severity_number"] == 9
    assert line["resource"]["service.name"] and line["resource"]["service.version"]
    assert line["attributes"] == {
        "lighthouse.job_id": "j1",
        "http.response.status_code": 200,
        "error.type": "ValueError",
        "deployment.environment.name": "local",
    }


def test_an_unknown_field_is_left_out_and_named():
    line = _line(job_id="j1", answer_text="the member has a condition")
    assert line["attributes"]["lighthouse.dropped_fields"] == ["answer_text"]
    assert "condition" not in json.dumps(line)


def test_values_and_exception_messages_carry_no_secret_address_or_statement():
    try:
        try:
            raise KeyError("password=hunter2")
        except KeyError as cause:
            raise RuntimeError(
                "no such table (for ops.person@corp.example)\n[SQL: SELECT claim FROM t WHERE name = 'Jane']"
            ) from cause
    except RuntimeError:
        import sys

        line = _line(detail="token=abc123 for ops.person@corp.example", exc_info=sys.exc_info())
    printed = json.dumps(line)
    for leak in ("hunter2", "abc123", "ops.person@corp.example", "Jane", "SELECT claim", "raise RuntimeError"):
        assert leak not in printed
    attributes = line["attributes"]
    assert attributes["exception.type"] == "RuntimeError" and "KeyError" in attributes["exception.stacktrace"]


def test_a_librarys_message_is_scrubbed_too():
    line = _line("failed: Bearer abcdefgh12345 [SQL: SELECT 1]", name="mlflow.store")
    assert "abcdefgh12345" not in line["body"] and "SELECT" not in line["body"]


def test_every_line_inside_a_span_carries_its_trace_and_nothing_outside_does():
    assert "trace_id" not in _line()
    with telemetry.span("request", "request", new_trace=True):
        outer = _line()
        with telemetry.span("sql", "SELECT t"):
            inner = _line()
    assert len(outer["trace_id"]) == 32 and outer["trace_id"] == inner["trace_id"]
    assert outer["span_id"] != inner["span_id"]
    assert telemetry.current_ids() is None


def test_a_passed_on_traceparent_continues_the_trace():
    with telemetry.span("request", "request", new_trace=True):
        parent = telemetry.traceparent()
        first = telemetry.current_ids()
    with telemetry.span("job", "job", parent=parent, new_trace=True):
        assert telemetry.current_ids()[0] == first[0] and telemetry.current_ids()[1] != first[1]


def test_our_spans_never_become_the_context_of_opentelemetry_or_mlflow():
    """MLflow's traces hold prompt and answer text: they must not hang under, or travel with, ours."""
    with telemetry.span("request", "request", new_trace=True):
        assert not trace.get_current_span().get_span_context().is_valid
    assert os.environ["MLFLOW_ENABLE_OTLP_EXPORTER"] == "false"


def test_a_slow_call_is_one_line_with_names_only(monkeypatch, caplog):
    monkeypatch.setenv("LIGHTHOUSE_SLOW_CALL_MS", "0")
    logger = logging.getLogger("lighthouse_poc.telemetry")
    logger.addHandler(caplog.handler)
    try:
        with telemetry.span("mlflow", "mlflow/runs/search"):
            pass
    finally:
        logger.removeHandler(caplog.handler)
    record = next(r for r in caplog.records if r.getMessage() == "slow_call")
    assert (record.call_kind, record.call_name) == ("mlflow", "mlflow/runs/search") and record.duration_ms >= 0


@pytest.mark.parametrize(
    "statement,name",
    [
        ("SELECT * FROM main.obs.gateway_usage WHERE who = 'from secrets'", "SELECT main.obs.gateway_usage"),
        ("insert into `c`.s.t values ('a')", "INSERT c.s.t"),
        ("SELECT 1", "SELECT"),
        ("UPDATE t SET a = 'x'", "UPDATE t"),
    ],
)
def test_a_statement_is_named_without_its_text(statement, name):
    assert telemetry.sql_name(statement) == name


def test_an_engine_gets_a_span_for_each_statement_also_a_failing_one():
    seen = []
    telemetry.on_span_end(observer := lambda kind, name, seconds: seen.append((kind, name)))
    engine = telemetry.instrument_engine(create_engine("sqlite://"))
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
            with pytest.raises(Exception):  # noqa: B017
                connection.execute(text("SELECT * FROM nothing_here"))
    finally:
        telemetry._observers.remove(observer)
    assert seen == [("sql", "SELECT"), ("sql", "SELECT nothing_here")] and telemetry.current_ids() is None


def test_mlflow_calls_are_timed_and_named_by_the_api_path_only():
    assert telemetry.instrument_mlflow() and telemetry.instrument_mlflow()
    assert telemetry._mlflow_call_name("/api/2.0/mlflow/model-versions/search?filter=name") == (
        "mlflow/model-versions/search"
    )
    assert telemetry._mlflow_call_name("/api/2.0/mlflow-artifacts/artifacts/secret-name") == "mlflow"


def test_queued_writing_does_not_block_and_says_what_it_dropped():
    import threading

    release = threading.Event()

    class Stuck(io.StringIO):
        def write(self, value):
            release.wait(5)
            return super().write(value)

    out = Stuck()
    handler = LineHandler(out, queued=True, size=2)
    handler.setFormatter(JsonFormatter())
    for number in range(20):  # returns although nothing can be written
        handler.emit(logging.LogRecord("lighthouse_poc.t", logging.INFO, __file__, 1, f"line_{number}", (), None))
    assert handler.dropped > 0
    release.set()
    handler.flush_lines()
    handler.close()  # lines still waiting are written
    bodies = [json.loads(line)["body"] for line in out.getvalue().splitlines()]
    assert "line_0" in bodies and "log_lines_dropped" in bodies


def test_the_error_reference_and_a_job_id_reach_the_line():
    """The fields the old formatter dropped without a word."""
    line = _line(reference="ABC123", job_id="j", error_code="job_failed", step="claim", latency_ms=12)
    assert set(line["attributes"]) == {
        f"lighthouse.{name}" for name in ("reference", "job_id", "error_code", "step", "latency_ms")
    }
    assert logging_config.get_logger("lighthouse_poc.x").name == "lighthouse_poc.x"
