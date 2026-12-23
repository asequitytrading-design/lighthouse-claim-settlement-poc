"""``scripts/demo_env.py`` warms the deployed app up through its proxy sign-in (X-75)."""

from __future__ import annotations

import importlib.util
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]


class _App(BaseHTTPRequestHandler):
    """The rule of the app behind a proxy sign-in: a change needs the cookies of an earlier call and their token."""

    def _answer(self, status: int, body: dict, cookies: tuple[str, ...] = ()) -> None:
        self.send_response(status)
        for cookie in cookies:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def do_GET(self):
        cookies = ("lh_session=s1; Path=/; HttpOnly", "lh_csrf=t1; Path=/") if self.server.signs_in else ()
        self._answer(200, {}, cookies)

    def do_POST(self):
        assert self.headers["Authorization"] == "Bearer token"
        session = "lh_session=s1" in (self.headers["Cookie"] or "")
        if self.server.signs_in and not (session and self.headers["X-Lighthouse-CSRF"] == "t1"):
            return self._answer(403, {"detail": {"code": "csrf_failed"}})
        self._answer(200, {"ready": True, "steps": {}})

    def log_message(self, *args):
        pass


@pytest.mark.parametrize("signs_in", [True, False])  # access control on, and off (no cookies)
def test_the_warm_up_reads_first_and_sends_the_token(signs_in):
    spec = importlib.util.spec_from_file_location("demo_env", ROOT / "scripts" / "demo_env.py")
    demo_env = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(demo_env)
    server = ThreadingHTTPServer(("127.0.0.1", 0), _App)
    server.signs_in = signs_in
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    w = SimpleNamespace(config=SimpleNamespace(authenticate=lambda: {"Authorization": "Bearer token"}))
    try:
        assert demo_env.warmup(w, f"http://127.0.0.1:{server.server_address[1]}")["ready"] is True
    finally:
        server.shutdown()
        server.server_close()
