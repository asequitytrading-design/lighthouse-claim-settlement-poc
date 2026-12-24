"""PF0: where a request's time goes (docs/spec-performance.md; PD-1, PD-7). Counts are exact, the log line and the header
carry no identity, and the probe reads the header."""

import asyncio
import json
import logging
import subprocess
import sys
import time
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from lighthouse_poc import telemetry
from lighthouse_poc.api import request_timing as rt
from lighthouse_poc.api.request_timing import RequestTimingMiddleware
from lighthouse_poc.api.services import AppServices
from lighthouse_poc.api.settings import AppSettings
from lighthouse_poc.config import load_profile
from lighthouse_poc.sessions.store import SqliteSessionStore
from tests.test_access_enforcement import Person, _app

ROOT = Path(__file__).resolve().parent.parent
PROBE = ROOT / "scripts" / "perf_probe.py"
LOG = logging.getLogger("test.request_timing")


def _probe():
    import importlib.util

    spec = importlib.util.spec_from_file_location("perf_probe", PROBE)
    module = importlib.util.module_from_spec(spec)
    sys.modules["perf_probe"] = module
    spec.loader.exec_module(module)
    return module


def _services(statements: list[str] | None = None, writes: list[str] | None = None) -> AppServices:
    seen = statements if statements is not None else []
    done = writes if writes is not None else []
    return AppServices(
        load_profile("local", env={}),
        AppSettings(session_store="sqlite", sqlite_path=":memory:"),
        SqliteSessionStore(":memory:"),
        LOG,
        query=lambda sql: (seen.append(sql), [{"n": 1}])[1],
        execute=done.append,
    )


def _app_with(services: AppServices) -> FastAPI:
    app = FastAPI()

    @app.get("/api/orgs/{org_id}/things")
    def things(org_id: str):  # a sync route: it runs in the thread pool, like the real ones
        services.sql.query("SELECT 1 /* cached */", ttl=60)  # a miss, a statement
        services.sql.query("SELECT 1 /* cached */", ttl=60)  # a hit
        services.sql._query_fn("SELECT 2")  # a statement that is not cached
        return {"ok": True}

    @app.post("/api/write")
    def write():
        services.sql._cache["x"] = rt.__dict__.get("CachedQuery") or type("C", (), {})()  # something to evict
        services.execute_all(["INSERT 1", "INSERT 2", "INSERT 3"])
        return {"ok": True}

    @app.get("/assets/app.js")
    def asset():
        return {"js": 1}

    app.add_middleware(RequestTimingMiddleware, logger=LOG)
    return app


def _records(caplog) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.getMessage() == "request_timing"]


# ---------------------------------------------------------------- the counters
def test_statements_cache_hits_and_misses_of_a_route_with_a_known_number_are_exact(caplog):
    seen: list[str] = []
    client = TestClient(_app_with(_services(seen)))
    with caplog.at_level(logging.INFO, logger=LOG.name):
        response = client.get("/api/orgs/org-1/things")
    assert response.status_code == 200 and len(seen) == 2  # the first query and "SELECT 2"; the second was cached
    (line,) = _records(caplog)
    assert (line.sql_statements, line.cache_hits, line.cache_misses, line.cache_evicted) == (2, 1, 1, 0)
    header = _probe().parse_server_timing(response.headers["server-timing"])
    assert header["sql"]["desc"] == "2 statements" and header["cache"]["desc"] == "hits=1 misses=1 evicted=0"
    assert {"total", "access", "sql", "cache"} <= set(header) and float(header["total"]["dur"]) >= float(
        header["sql"]["dur"]
    )


def test_a_write_counts_every_statement_and_the_cache_entries_it_drops(caplog):
    writes: list[str] = []
    client = TestClient(_app_with(_services(writes=writes)))
    with caplog.at_level(logging.INFO, logger=LOG.name):
        assert client.post("/api/write").status_code == 200
    (line,) = _records(caplog)
    assert writes == ["INSERT 1", "INSERT 2", "INSERT 3"] and line.sql_statements == 3 and line.cache_evicted == 1


def test_each_request_counts_for_itself():
    client = TestClient(_app_with(_services()))
    first = client.get("/api/orgs/a/things").headers["server-timing"]
    second = client.get("/api/orgs/b/things").headers["server-timing"]
    assert "2 statements" in first and "hits=1 misses=1" in first
    assert "1 statements" in second and "hits=2 misses=0" in second  # the cache now has it: not 2 + 1, a fresh count
    assert rt.current() is None  # nothing leaks out of a request


def test_the_sql_timer_counts_the_time_of_a_slow_statement_and_a_failing_one():
    timing = rt.RequestTiming()
    token = rt._CURRENT.set(timing)
    try:
        with rt.sql_timer():
            time.sleep(0.02)
        with pytest.raises(RuntimeError), rt.sql_timer():
            raise RuntimeError("boom")
        with rt.access_timer():
            time.sleep(0.01)
    finally:
        rt._CURRENT.reset(token)
    assert timing.sql_statements == 2 and timing.sql_seconds >= 0.02 and timing.access_seconds >= 0.01


def test_without_a_request_the_counters_do_nothing():
    with rt.sql_timer(), rt.access_timer():
        rt.record_cache(hits=1)
    assert rt.current() is None


# ----------------------------------------------------------------- the log line
def test_the_line_has_the_route_template_and_no_identity_cookie_query_or_sql(caplog):
    seen: list[str] = []
    client = TestClient(_app_with(_services(seen)))
    secret = "lh_session=SECRETSESSION123"
    with caplog.at_level(logging.DEBUG, logger=LOG.name):
        client.get(
            "/api/orgs/org-secret-id/things?token=SECRETQUERY&email=jane@example.com",
            headers={"cookie": secret, "authorization": "Bearer SECRETBEARER", "x-request-id": "req-42"},
        )
    (line,) = _records(caplog)
    assert line.http_route == "/api/orgs/{org_id}/things" and line.http_method == "GET" and line.http_status == 200
    assert "req-42" not in str(vars(line))  # the trace ID replaces a request ID of the caller's choosing
    everything = json.dumps({k: str(v) for k, v in vars(line).items()})
    for leak in ("SECRETSESSION", "SECRETQUERY", "SECRETBEARER", "org-secret-id", "jane@example.com", "SELECT"):
        assert leak not in everything
    assert "org-secret-id" not in caplog.text and "SELECT" not in caplog.text


def test_the_trace_of_a_request_is_taken_from_traceparent_or_started_afresh(caplog):
    client = TestClient(_app_with(_services()))
    seen = []

    class Ids(logging.Handler):
        def emit(self, record):
            if record.getMessage() == "request_timing":
                seen.append(telemetry.current_ids())

    LOG.addHandler(Ids())
    with caplog.at_level(logging.INFO, logger=LOG.name):
        client.get("/api/orgs/a/things", headers={"traceparent": f"00-{'a' * 32}-{'b' * 16}-01"})
        client.get("/api/orgs/a/things", headers={"traceparent": "00-<html>-x-01"})
        client.get("/api/orgs/a/things")
    LOG.handlers.clear()
    assert seen[0][0] == "a" * 32 and seen[0][1] != "b" * 16  # the caller's trace, a span of our own
    assert len({trace for trace, _ in seen}) == 3


def test_only_api_and_auth_paths_are_logged_but_every_response_has_the_header(caplog):
    client = TestClient(_app_with(_services()))
    with caplog.at_level(logging.INFO, logger=LOG.name):
        response = client.get("/assets/app.js")
    assert "server-timing" in response.headers and _records(caplog) == []


def test_a_path_no_route_matched_is_logged_as_unmatched_never_as_itself(caplog):
    client = TestClient(_app_with(_services()))
    with caplog.at_level(logging.INFO, logger=LOG.name):
        assert client.get("/api/orgs/xyz-secret/missing").status_code == 404
    (line,) = _records(caplog)
    assert line.http_route == "unmatched" and line.http_status == 404 and "xyz-secret" not in str(vars(line))


def test_the_middleware_leaves_other_scopes_alone():
    seen = []

    async def inner(scope, receive, send):
        seen.append(scope["type"])

    asyncio.run(RequestTimingMiddleware(inner, LOG)({"type": "lifespan"}, None, None))
    assert seen == ["lifespan"]


# ------------------------------------------------------------------- the switch
def test_the_app_has_the_header_and_the_switch_turns_it_off():
    on, _, _ = _app()
    assert "server-timing" in Person(on, "ap-admin").get("/api/me").headers
    assert AppSettings.from_env({"LIGHTHOUSE_REQUEST_TIMING": "off"}).request_timing is False
    assert AppSettings.from_env({}).request_timing is True
    assert AppSettings.from_env({"LIGHTHOUSE_REQUEST_TIMING": "ON"}).request_timing is True


def test_the_access_time_is_in_the_header_of_a_signed_in_request():
    app, _, _ = _app()
    header = _probe().parse_server_timing(Person(app, "ap-admin").get("/api/me").headers["server-timing"])
    assert float(header["access"]["dur"]) >= 0 and "sql" in header


# ------------------------------------------------------------------- the probe
def test_the_probe_parses_the_header_and_reports_nearest_rank_percentiles():
    probe = _probe()
    parsed = probe.parse_server_timing(
        'total;dur=12.5, access;dur=2.0, sql;dur=4.1;desc="3 statements", cache;desc="hits=2 misses=1 evicted=0"'
    )
    assert parsed["total"] == {"dur": "12.5"} and parsed["sql"] == {"dur": "4.1", "desc": "3 statements"}
    assert probe.parse_server_timing(None) == {} and probe.parse_server_timing("") == {}
    values = [float(n) for n in range(1, 101)]
    assert (probe.percentile(values, 50), probe.percentile(values, 95), probe.percentile(values, 100)) == (50, 95, 100)
    assert probe.percentile([7.0], 95) == 7.0 and probe.percentile([], 50) != probe.percentile([], 50)  # nan


def test_the_probe_measures_cold_and_warm_and_reads_statements_from_the_header():
    probe = _probe()
    calls = {"n": 0}

    def fetch(path):
        calls["n"] += 1
        slow = 0.05 if calls["n"] == 1 else 0.001  # the first call is the cold one
        timing = probe.parse_server_timing(
            'total;dur=3.0, sql;dur=1.5;desc="4 statements", cache;desc="hits=1 misses=0 evicted=0"'
        )
        return probe.Sample(slow, 200, timing)

    (row,) = probe.measure(["/api/x?a=1"], fetch, runs=5)
    assert row["route"] == "/api/x" and row["status"] == [200] and calls["n"] == 5
    assert row["cold_ms"] == 50.0 and row["warm_p95_ms"] == 1.0 and row["statements"] == 4 and row["cache"] == (1, 0)
    assert "p95" in probe.render({"home": [row]})


def test_the_probe_says_when_the_header_is_missing_and_when_a_call_is_refused():
    probe = _probe()
    (row,) = probe.measure(["/api/x"], lambda path: probe.Sample(0.001, 403), runs=3)
    assert row["status"] == [403] and row["timing_header"] is False and row["warm_p50_ms"] is None
    assert "no Server-Timing header" in probe.render({"x": [row]})


def test_the_probe_reads_both_cookie_formats_and_never_prints_them(tmp_path):
    probe = _probe()
    simple = tmp_path / "c1.txt"
    simple.write_text("lh_session=SECRETVALUE\nlh_csrf=OTHERSECRET\n")
    netscape = tmp_path / "c2.txt"
    netscape.write_text(
        "# Netscape HTTP Cookie File\n#HttpOnly_localhost\tFALSE\t/\tFALSE\t0\tlh_session\tSECRETVALUE\n"
    )
    assert probe.read_cookie_header(simple, "localhost") == "lh_session=SECRETVALUE; lh_csrf=OTHERSECRET"
    assert probe.read_cookie_header(netscape, "localhost") == "lh_session=SECRETVALUE"
    empty = tmp_path / "c3.txt"
    empty.write_text("# nothing\n")
    with pytest.raises(SystemExit) as refused:
        probe.read_cookie_header(empty, "localhost")
    assert "SECRET" not in str(refused.value)


def test_a_cookies_txt_of_many_sites_gives_the_app_only_its_own_cookies(tmp_path):
    probe = _probe()
    jar = tmp_path / "cookies.txt"
    row = "{d}\tTRUE\t/\t{secure}\t0\t{n}\t{v}"
    jar.write_text(
        "# Netscape HTTP Cookie File\n"
        + "\n".join(
            [
                row.format(d=".example.org", secure="TRUE", n="lh_session", v="OURS"),  # a parent domain
                row.format(d="#HttpOnly_app.example.org", secure="FALSE", n="lh_csrf", v="OURSTOO"),
                row.format(d="other.example.net", secure="TRUE", n="bank", v="NOTOURS1"),
                row.format(d="example.org.evil.test", secure="TRUE", n="trick", v="NOTOURS2"),  # only looks like it
                row.format(d="notexample.org", secure="TRUE", n="trick2", v="NOTOURS3"),
            ]
        )
        + "\n"
    )
    header = probe.read_cookie_header(jar, "app.example.org")
    assert header == "lh_session=OURS; lh_csrf=OURSTOO" and "NOTOURS" not in header
    assert probe.read_cookie_header(jar, "app.example.org", https=False) == "lh_csrf=OURSTOO"  # secure: not over http
    with pytest.raises(SystemExit) as none:
        probe.read_cookie_header(jar, "elsewhere.test")
    assert "5 cookies of other sites were left out" in str(none.value) and "OURS" not in str(none.value)


def _serve(handler):
    import http.server
    import threading

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def test_a_redirect_is_not_followed_so_the_cookie_goes_nowhere_else_and_is_reported(tmp_path, capsys):
    import http.server

    probe = _probe()
    other_saw: list[str | None] = []

    class Other(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            other_saw.append(self.headers.get("Cookie"))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"the platform's sign-in page")

        def log_message(self, *args):
            pass

    other = _serve(Other)

    class App(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{other.server_address[1]}/signin")
            self.end_headers()

        def log_message(self, *args):
            pass

    app = _serve(App)
    try:
        sample = probe.make_fetch(f"http://127.0.0.1:{app.server_address[1]}", "lh_session=SECRETVALUE", 5)(
            "/api/evals/jobs"
        )
        assert sample.status == 302  # the redirect itself, not the page it leads to
        assert other_saw == []  # the other host never saw the cookie, or anything
        jar = tmp_path / "c.txt"
        jar.write_text("lh_session=SECRETVALUE\n")
        code = probe.main(
            [
                f"http://127.0.0.1:{app.server_address[1]}",
                "--cookie-file",
                str(jar),
                "--runs",
                "2",
                "--scenario",
                "idle",
            ]
        )
        err = capsys.readouterr().err
        assert code == 1 and "not every call answered 200" in err and "redirected" in err and "SECRET" not in err
        assert other_saw == []
    finally:
        app.shutdown()
        other.shutdown()


def test_a_redirect_while_finding_the_organization_is_reported_not_followed(tmp_path, capsys):
    import http.server

    probe = _probe()

    class App(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(307)
            self.send_header("Location", "http://127.0.0.1:9/elsewhere")
            self.end_headers()

        def log_message(self, *args):
            pass

    app = _serve(App)
    try:
        jar = tmp_path / "c.txt"
        jar.write_text("lh_session=SECRETVALUE\n")
        probe.main(
            [
                f"http://127.0.0.1:{app.server_address[1]}",
                "--cookie-file",
                str(jar),
                "--runs",
                "2",
                "--scenario",
                "people",
            ]
        )
        err = capsys.readouterr().err
        assert "redirected" in err and "skipped people" in err and "SECRET" not in err
    finally:
        app.shutdown()


def test_the_probe_refuses_plain_http_to_a_remote_host_but_not_to_localhost(tmp_path):
    cookie = tmp_path / "c.txt"
    cookie.write_text("lh_session=x\n")
    remote = subprocess.run(
        [sys.executable, str(PROBE), "http://app.example.org", "--cookie-file", str(cookie)],
        capture_output=True,
        text=True,
    )
    assert remote.returncode != 0 and "clear text" in remote.stderr
    local = subprocess.run(
        [
            sys.executable,
            str(PROBE),
            "http://localhost:9",
            "--cookie-file",
            str(cookie),
            "--runs",
            "2",
            "--scenario",
            "idle",
        ],
        capture_output=True,
        text=True,
    )
    assert "clear text" not in local.stderr  # it tries (and fails to connect), it does not refuse


def test_the_probe_only_sends_get_requests_and_refuses_odd_addresses(tmp_path):
    source = PROBE.read_text()
    assert "method=" not in source and "POST" not in source and "DELETE" not in source
    cookie = tmp_path / "c.txt"
    cookie.write_text("lh_session=x\n")
    out = subprocess.run(
        [sys.executable, str(PROBE), "file:///etc/passwd", "--cookie-file", str(cookie)], capture_output=True, text=True
    )
    assert out.returncode != 0 and "http://" in out.stderr


def test_the_json_the_server_prints_carries_the_timing_fields_and_nothing_else_about_the_caller(caplog):
    from lighthouse_poc.logging_config import JsonFormatter

    client = TestClient(_app_with(_services()))
    with caplog.at_level(logging.INFO, logger=LOG.name):
        client.get("/api/orgs/org-secret-id/things?token=SECRETQUERY", headers={"cookie": "lh_session=SECRETSESSION"})
    (line,) = _records(caplog)
    printed = JsonFormatter().format(line)
    event = json.loads(printed)
    fields = event["attributes"]
    assert fields["http.route"] == "/api/orgs/{org_id}/things" and fields["http.response.status_code"] == 200
    assert fields["lighthouse.sql_statements"] == 2
    names = {"total_ms", "access_ms", "sql_ms", "cache_hits", "cache_misses", "cache_evicted"}
    assert {f"lighthouse.{name}" for name in names} <= set(fields)
    assert not any(leak in printed for leak in ("SECRET", "org-secret-id", "SELECT"))


def test_a_stream_is_logged_with_its_time_to_first_byte_apart_from_its_lifetime(caplog):
    from fastapi.responses import StreamingResponse

    app = FastAPI()

    @app.get("/api/stream")
    def stream():
        def frames():
            yield "first\n"
            time.sleep(0.3)  # the stream goes on after the response started
            yield "last\n"

        return StreamingResponse(frames(), media_type="text/event-stream")

    app.add_middleware(RequestTimingMiddleware, logger=LOG)
    with caplog.at_level(logging.INFO, logger=LOG.name):
        assert TestClient(app).get("/api/stream").status_code == 200
    (line,) = _records(caplog)
    # the 0.3 s falls after the response started, so it lies between the two however slow the machine is
    # (no upper limit on the first byte; 1 ms for rounding)
    assert line.total_ms - line.ttfb_ms >= 299
