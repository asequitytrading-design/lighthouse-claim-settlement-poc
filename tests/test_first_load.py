"""PF6: a smaller first load. The built UI's hashed files go out compressed and cached for a year, ``index.html`` is
revalidated, the first load's JavaScript has a budget the build enforces, and every page but Home loads its code when
first opened (the retry and the loading notice are tested in ``apps/lighthouse_demo/web/src/lib/lazyRetry.test.ts``)."""

from __future__ import annotations

import asyncio
import gzip
import json
import re
import shutil
import subprocess
import zlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from lighthouse_poc.api.static_assets import CACHE_FOREVER, accepted_encodings
from tests.test_access_enforcement import _app

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "apps" / "lighthouse_demo" / "web"
SCRIPT = b"export const page = 'Nebula';\n" * 200


def _dist(tmp_path: Path, compressed: bool = True) -> Path:
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text('<script type="module" crossorigin src="/assets/index-abc123.js"></script>')
    (dist / "assets" / "index-abc123.js").write_bytes(SCRIPT)
    (dist / "assets" / "font-abc123.woff2").write_bytes(b"wOF2" + bytes(64))
    if compressed:
        (dist / "assets" / "index-abc123.js.gz").write_bytes(gzip.compress(SCRIPT))
        (dist / "assets" / "index-abc123.js.br").write_bytes(b"BROTLI" + SCRIPT[:20])  # stands for the brotli copy
    return dist


def _get(client: TestClient, path: str, **headers) -> tuple:
    with client.stream("GET", path, headers=headers) as response:
        return response, b"".join(response.iter_raw())


@pytest.fixture()
def client(tmp_path):
    app, _, _ = _app("off", web_dist=_dist(tmp_path))
    return TestClient(app)


# ------------------------------------------------------------------ compression and caching
def test_the_browser_gets_the_brotli_copy_when_it_accepts_it(client):
    response, body = _get(client, "/assets/index-abc123.js", **{"accept-encoding": "gzip, deflate, br"})
    assert response.status_code == 200 and response.headers["content-encoding"] == "br"
    assert body.startswith(b"BROTLI")
    assert response.headers["content-type"].startswith("text/javascript")
    assert response.headers["cache-control"] == CACHE_FOREVER and response.headers["vary"] == "Accept-Encoding"


def test_gzip_when_brotli_is_not_accepted_and_the_original_when_nothing_is(client):
    response, body = _get(client, "/assets/index-abc123.js", **{"accept-encoding": "br;q=0, gzip"})
    assert response.headers["content-encoding"] == "gzip" and gzip.decompress(body) == SCRIPT
    response, body = _get(client, "/assets/index-abc123.js", **{"accept-encoding": "identity"})
    assert "content-encoding" not in response.headers and body == SCRIPT
    assert response.headers["cache-control"] == CACHE_FOREVER and response.headers["vary"] == "Accept-Encoding"


def test_an_older_build_without_copies_still_serves_the_original(tmp_path):
    app, _, _ = _app("off", web_dist=_dist(tmp_path, compressed=False))
    response, body = _get(TestClient(app), "/assets/index-abc123.js", **{"accept-encoding": "br, gzip"})
    assert response.status_code == 200 and "content-encoding" not in response.headers and body == SCRIPT


def test_fonts_are_not_compressed_again_but_cached(client):
    response, _ = _get(client, "/assets/font-abc123.woff2", **{"accept-encoding": "br, gzip"})
    assert "content-encoding" not in response.headers and response.headers["cache-control"] == CACHE_FOREVER


def test_a_revalidation_and_head_keep_the_headers_and_a_missing_file_is_not_cached(client):
    first, _ = _get(client, "/assets/index-abc123.js", **{"accept-encoding": "gzip"})
    again = client.get(
        "/assets/index-abc123.js", headers={"accept-encoding": "gzip", "if-none-match": first.headers["etag"]}
    )
    assert again.status_code == 304 and again.headers["cache-control"] == CACHE_FOREVER
    head = client.head("/assets/index-abc123.js", headers={"accept-encoding": "br"})
    assert head.status_code == 200 and head.headers["content-encoding"] == "br"
    missing = client.get("/assets/index-old999.js", headers={"accept-encoding": "br"})
    assert missing.status_code == 404 and missing.headers.get("cache-control") != CACHE_FOREVER


def test_index_html_is_revalidated_never_cached_for_long(client):
    page = client.get("/", headers={"accept-encoding": "br, gzip"})
    assert page.status_code == 200 and page.headers["cache-control"] == "no-cache"


def test_api_responses_are_not_touched(client):
    response = client.get("/api/health", headers={"accept-encoding": "br, gzip"})
    assert "content-encoding" not in response.headers and "immutable" not in response.headers.get("cache-control", "")


@pytest.mark.parametrize(
    ("header", "allowed"),
    [
        ("gzip, deflate, br", {"gzip", "deflate", "br"}),
        ("br;q=0, gzip;q=0.5", {"gzip"}),
        ("*", {"br", "gzip"}),
        ("identity", {"identity"}),
        ("gzip;q=nonsense, br", {"br"}),
        (None, set()),
    ],
)
def test_accept_encoding_is_read_with_its_weights(header, allowed):
    assert accepted_encodings(header) == allowed


# ------------------------------------------------------------------ only the built UI's files (X-73)
OUTSIDE = b"not a file of the web UI"


def _raw_get(app, path: str) -> tuple[int, bytes]:
    """GET with the path exactly as the server hands it over: an HTTP client would tidy ``..`` away first."""
    sent: list[dict] = []
    requests = [{"type": "http.request", "body": b"", "more_body": False}]

    async def receive() -> dict:
        if requests:
            return requests.pop()
        return await asyncio.Future()  # a client that stays connected until it has the answer

    async def send(message: dict) -> None:
        sent.append(message)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [(b"host", b"testserver")],
        "client": ("127.0.0.1", 50000),
        "server": ("testserver", 80),
    }
    asyncio.run(app(scope, receive, send))
    status = next(m["status"] for m in sent if m["type"] == "http.response.start")
    return status, b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")


@pytest.mark.parametrize("mode", ["off", "enforce"])
def test_a_path_that_leaves_the_built_ui_gets_the_page_not_the_file(tmp_path, mode):
    dist = _dist(tmp_path)
    outside = tmp_path / "outside.txt"
    outside.write_bytes(OUTSIDE)
    (dist / "linked.txt").symlink_to(outside)
    app, _, _ = _app(mode, web_dist=dist)
    page = (dist / "index.html").read_bytes()
    # "..%2F" reaches the app decoded, as "../"; a leading "//" makes the rest an absolute path
    for path in ("/../outside.txt", "/assets-none/../../outside.txt", f"/{outside}", "/linked.txt"):
        assert _raw_get(app, path) == (200, page), path
    response = TestClient(app).get("/..%2Foutside.txt")
    assert response.status_code == 200 and response.content == page
    for path in ("/assets/../../outside.txt", f"/assets/{outside}"):
        status, body = _raw_get(app, path)
        assert status == 404 and OUTSIDE not in body, path


def test_a_path_no_file_system_takes_gets_the_page(tmp_path):
    dist = _dist(tmp_path)
    app, _, _ = _app("off", web_dist=dist)
    page = (dist / "index.html").read_bytes()
    for path in ("/nul\x00.txt", "/" + "a" * 5000):
        assert _raw_get(app, path) == (200, page), path[:20]


def test_the_uis_own_files_and_pages_still_load(tmp_path):
    dist = _dist(tmp_path)
    (dist / "favicon.svg").write_text("<svg/>")
    app, _, _ = _app("off", web_dist=dist)
    page = (dist / "index.html").read_bytes()
    assert _raw_get(app, "/favicon.svg") == (200, b"<svg/>")
    for path in ("/", "/prompts", "/evaluations/a-run", "/index.html"):
        assert _raw_get(app, path) == (200, page), path


# ------------------------------------------------------------------ the budget
NODE = shutil.which("node")


def _budget(tmp_path: Path, raw: int, gz: int) -> subprocess.CompletedProcess:
    budget = tmp_path / "budget.json"
    budget.write_text(json.dumps({"initial_js_bytes": raw, "initial_js_gzip_bytes": gz}))
    return subprocess.run(
        [NODE, str(WEB / "scripts" / "bundle-budget.mjs"), str(tmp_path / "dist"), str(budget)],
        capture_output=True,
        text=True,
    )


@pytest.mark.skipif(NODE is None, reason="node not installed")
def test_the_budget_counts_the_entry_and_its_preloads_and_fails_over_it(tmp_path):
    dist = _dist(tmp_path)
    (dist / "assets" / "vendor-def456.js").write_bytes(SCRIPT)
    (dist / "assets" / "Evals-later.js").write_bytes(SCRIPT * 50)  # a page loaded later does not count
    (dist / "index.html").write_text(
        '<script type="module" crossorigin src="/assets/index-abc123.js"></script>'
        '<link rel="modulepreload" crossorigin href="/assets/vendor-def456.js">'
    )
    first_load = 2 * len(SCRIPT)
    ok = _budget(tmp_path, first_load, 10**6)
    assert ok.returncode == 0 and "in 2 file(s)" in ok.stdout, ok.stderr
    over = _budget(tmp_path, first_load - 1, 10**6)
    assert over.returncode == 1 and "bundle budget exceeded" in over.stderr and "lazyPage()" in over.stderr
    gz_over = _budget(tmp_path, 10**6, len(zlib.compress(SCRIPT)) // 2)
    assert gz_over.returncode == 1


def test_the_build_compresses_and_enforces_the_budget():
    package = json.loads((WEB / "package.json").read_text())
    assert package["scripts"]["build"].endswith(
        "vite build && node scripts/compress.mjs && node scripts/bundle-budget.mjs"
    )
    budget = json.loads((WEB / "bundle-budget.json").read_text())
    assert budget["initial_js_bytes"] <= 1284811 // 2 and budget["initial_js_gzip_bytes"] <= 359469 // 2


# ------------------------------------------------------------------ lazy pages
def test_every_page_but_home_loads_its_code_when_first_opened():
    app = (WEB / "src" / "App.tsx").read_text()
    static = re.findall(r'^import (?:\w+|\{[^}]*\})[^;]* from "\./components/(\w+)";', app, re.M)
    pages = {"AgentWorkspace", "AgentMarketplace", "Playground", "PromptRegistry", "Dashboard", "Evals", "CliGuide"}
    pages |= {"ReviewQueue", "DoctorPage", "PlatformPages", "ScorerLibrary", "AccessPages"}
    assert not pages & set(static), f"load these with lazyPage(): {sorted(pages & set(static))}"
    assert "<Suspense fallback={<PageLoading />}>" in app


def test_the_chart_library_stays_out_of_home_for_everybody():
    pulse = (WEB / "src" / "components" / "HomePulse.tsx").read_text()
    home = (WEB / "src" / "components" / "Home.tsx").read_text()
    assert "./Dashboard" not in pulse and "./Dashboard" not in home
    assert 'lazyPage(() => import("./HomeCharts"))' in home
