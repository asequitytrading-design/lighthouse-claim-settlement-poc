#!/usr/bin/env python3
"""Measure the app's routes the way a person meets them (item PF0, docs/spec-performance.md, PD-1 and PD-4).

    python3 scripts/perf_probe.py http://localhost:8787 --cookie-file ~/.lighthouse-cookie
    python3 scripts/perf_probe.py https://<app-url> --cookie-file cookie.txt --runs 20 --scenario people --json out.json

Runs the scenarios of PD-4 (bootstrap, start, home, people, organizations, prompts, idle) ``--runs`` times each and prints, per
route: the first call (cold: the server's caches have not seen it), p50 and p95 of the others (warm), the
statements and SQL time the server counted for one request (its ``Server-Timing`` header, PF0) and the query-cache
hits and misses. Use it before and after a change, on the same app, with the same number of runs.

Read-only: only GET requests. The cookie file holds the person's ``lh_session`` cookie: either one ``name=value`` per line
or a browser's cookies.txt (only the cookies of the app's own host and its parent domains are used); it is sent to the
app you name and nowhere else (a redirect is not followed), never over plain http except to localhost, and never printed
or logged. Sign in with a person
who can see what the scenario reads (an org admin for ``people``). The app needs ``LIGHTHOUSE_REQUEST_TIMING`` on (the
default); without the header the probe still reports latency and says so.
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

SCENARIOS: dict[str, list[str]] = {
    "bootstrap": ["/auth/providers", "/api/me", "/api/access/roles"],
    # PF4: the shell's one call, liveness, the full check
    "start": ["/api/bootstrap", "/api/health", "/api/health/deep"],
    "home": ["/api/review/queue", "/api/prompts", "/api/usecases", "/api/models"],
    "people": ["/api/access/orgs/{org}/people?limit=10&offset=0"],
    "organizations": ["/api/access/orgs?limit=10&offset=0"],
    "prompts": ["/api/prompts"],
    "idle": ["/api/jobs?limit=10"],
}


@dataclass
class Sample:
    seconds: float
    status: int
    timing: dict[str, dict[str, str]] = field(default_factory=dict)  # Server-Timing metric -> its parameters


def parse_server_timing(header: str | None) -> dict[str, dict[str, str]]:
    """``total;dur=12.3, sql;dur=4.0;desc="3 statements"`` → {"total": {"dur": "12.3"}, "sql": {...}}."""
    metrics: dict[str, dict[str, str]] = {}
    for part in (header or "").split(","):
        name, *params = [p.strip() for p in part.split(";")]
        if not name:
            continue
        values = {}
        for param in params:
            key, _, value = param.partition("=")
            values[key.strip()] = value.strip().strip('"')
        metrics[name] = values
    return metrics


def percentile(values: list[float], p: float) -> float:
    """Nearest rank: the smallest value with at least p percent of the values at or below it."""
    if not values:
        return math.nan
    ordered = sorted(values)
    rank = max(1, math.ceil(p / 100 * len(ordered)))
    return ordered[rank - 1]


def _domain_matches(domain: str, host: str) -> bool:
    domain = domain.removeprefix("#HttpOnly_").lstrip(".").lower()
    return bool(domain) and (host == domain or host.endswith("." + domain))


def read_cookie_header(path: Path, host: str, https: bool = True) -> str:
    """The Cookie header value for ``host``. A browser's cookies.txt (seven tab-separated fields) usually holds every
    site the browser knows: only the cookies whose domain is the host or a parent of it are used (and a ``secure`` one
    only over https). Plain ``name=value`` lines have no domain and are used as given."""
    host = host.lower()
    pairs, seen = [], 0
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or (line.startswith("#") and not line.startswith("#HttpOnly_")):
            continue
        fields = line.split("\t")
        if len(fields) == 7:
            seen += 1
            domain, secure, name, value = fields[0], fields[3].upper() == "TRUE", fields[5], fields[6]
            if _domain_matches(domain, host) and (https or not secure):
                pairs.append(f"{name}={value}")
        elif "=" in line:
            pairs.append(line.rstrip(";"))
    if not pairs:
        hint = f" ({seen} cookies of other sites were left out)" if seen else ""
        raise SystemExit(f"no cookie for {host} in {path}{hint}: put the lh_session cookie there as name=value")
    return "; ".join(pairs)


def statements(sample: Sample) -> int | None:
    desc = sample.timing.get("sql", {}).get("desc", "")
    return int(desc.split()[0]) if desc.split()[:1] and desc.split()[0].isdigit() else None


def _ms(sample: Sample, metric: str) -> float | None:
    value = sample.timing.get(metric, {}).get("dur")
    return float(value) if value else None


def _cache(sample: Sample) -> tuple[int, int] | None:
    desc = sample.timing.get("cache", {}).get("desc", "")
    found = dict(item.split("=") for item in desc.split() if "=" in item)
    return (int(found["hits"]), int(found["misses"])) if {"hits", "misses"} <= set(found) else None


Fetch = Callable[[str], Sample]
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")
REDIRECTED = (
    "the app redirected (sign-in at the platform?): the cookie file needs the platform's cookies for this host too; "
    "the probe never follows a redirect, so the cookie goes nowhere else"
)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is an answer, not something to follow: ``urllib`` would send the Cookie header to the new host, and
    would time the sign-in page it leads to as the route's latency."""

    def redirect_request(self, *args, **kwargs):
        return None


OPENER = urllib.request.build_opener(_NoRedirect)


def make_fetch(base: str, cookie: str, timeout: float) -> Fetch:
    def fetch(path: str) -> Sample:
        request = urllib.request.Request(base + path, headers={"Cookie": cookie, "Accept": "application/json"})
        started = time.perf_counter()
        try:
            with OPENER.open(request, timeout=timeout) as response:
                response.read()
                status, header = response.status, response.headers.get("Server-Timing")
        except urllib.error.HTTPError as exc:
            status, header = exc.code, exc.headers.get("Server-Timing")
        return Sample(time.perf_counter() - started, status, parse_server_timing(header))

    return fetch


def measure(paths: list[str], fetch: Fetch, runs: int) -> list[dict]:
    rows = []
    for path in paths:
        samples = [fetch(path) for _ in range(runs)]
        cold, warm = samples[0], samples[1:] or samples
        ok = [s for s in warm if s.status == 200]
        rows.append(
            {
                "route": path.split("?")[0],
                "status": sorted({s.status for s in samples}),
                "cold_ms": round(cold.seconds * 1000, 1),
                "warm_p50_ms": round(percentile([s.seconds * 1000 for s in ok], 50), 1) if ok else None,
                "warm_p95_ms": round(percentile([s.seconds * 1000 for s in ok], 95), 1) if ok else None,
                "statements": _median([statements(s) for s in ok]),
                "sql_ms": _median([_ms(s, "sql") for s in ok]),
                "server_ms": _median([_ms(s, "total") for s in ok]),
                "cache": _cache(ok[-1]) if ok else None,
                "timing_header": any(s.timing for s in samples),
            }
        )
    return rows


def _median(values: list) -> float | None:
    found = [v for v in values if v is not None]
    return round(statistics.median(found), 1) if found else None


def render(report: dict[str, list[dict]]) -> str:
    out = []
    head = f"{'route':44} {'status':>6} {'cold':>8} {'p50':>8} {'p95':>8} {'stmts':>6} {'sql ms':>7} {'cache h/m':>10}"
    for scenario, rows in report.items():
        out += ["", f"== {scenario}", head]
        for r in rows:
            cache = f"{r['cache'][0]}/{r['cache'][1]}" if r["cache"] else "-"
            cell = lambda v: "-" if v is None else f"{v:g}"  # noqa: E731
            status = ",".join(str(s) for s in r["status"])
            out.append(
                f"{r['route'][:44]:44} {status:>6} {cell(r['cold_ms']):>8} {cell(r['warm_p50_ms']):>8} "
                f"{cell(r['warm_p95_ms']):>8} {cell(r['statements']):>6} {cell(r['sql_ms']):>7} {cache:>10}"
            )
            if not r["timing_header"]:
                out.append("   (no Server-Timing header: is LIGHTHOUSE_REQUEST_TIMING off, or a proxy removing it?)")
    out += [
        "",
        "times in ms; cold = the first call, p50/p95 = the other calls; stmts and sql ms = server-side, per call",
    ]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("url", help="the app's address, for example http://localhost:8787")
    parser.add_argument("--cookie-file", required=True, type=Path, help="the signed-in person's cookie (never printed)")
    parser.add_argument("--runs", type=int, default=10, help="calls per route; the first is the cold one (default 10)")
    parser.add_argument("--scenario", action="append", choices=sorted(SCENARIOS), help="default: all")
    parser.add_argument("--timeout", type=float, default=30.0, help="seconds per call (default 30)")
    parser.add_argument("--json", type=Path, help="also write the numbers here")
    args = parser.parse_args(argv)
    base = args.url.rstrip("/")
    parsed = urllib.parse.urlparse(base)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise SystemExit("the address must start with http:// or https://")
    if parsed.scheme == "http" and parsed.hostname not in LOCAL_HOSTS:
        raise SystemExit("the cookie would travel in clear text: use https:// (http:// is for localhost only)")
    if args.runs < 2:
        raise SystemExit("--runs must be at least 2 (one cold call and one warm)")
    cookie = read_cookie_header(args.cookie_file.expanduser(), parsed.hostname, parsed.scheme == "https")
    fetch = make_fetch(base, cookie, args.timeout)
    report: dict[str, list[dict]] = {}
    for name in args.scenario or list(SCENARIOS):
        paths = SCENARIOS[name]
        if any("{org}" in p for p in paths):
            org = _active_org(base, cookie, args.timeout)
            paths = [p.replace("{org}", urllib.parse.quote(org)) for p in paths] if org else []
            if not paths:
                print(
                    f"skipped {name}: /api/me did not name an active organization (is the cookie valid?)",
                    file=sys.stderr,
                )
                continue
        report[name] = measure(paths, fetch, args.runs)
    print(render(report))
    if args.json:
        args.json.write_text(json.dumps(report, indent=2), encoding="utf-8")
    bad = [r for rows in report.values() for r in rows if r["status"] != [200]]
    if bad:
        routes = ", ".join(sorted({r["route"] for r in bad}))
        print(f"\nnot every call answered 200: {routes} (cookie expired, or no permission?)", file=sys.stderr)
        if any(300 <= code < 400 for r in bad for code in r["status"]):
            print(REDIRECTED, file=sys.stderr)
        return 1
    return 0


def _active_org(base: str, cookie: str, timeout: float) -> str:
    request = urllib.request.Request(base + "/api/me", headers={"Cookie": cookie, "Accept": "application/json"})
    try:
        with OPENER.open(request, timeout=timeout) as response:
            return ((json.load(response).get("active_org")) or {}).get("org_id", "")
    except urllib.error.HTTPError as exc:
        if 300 <= exc.code < 400:
            print(f"/api/me: {REDIRECTED}", file=sys.stderr)
        return ""
    except (urllib.error.URLError, ValueError, OSError):
        return ""


if __name__ == "__main__":
    sys.exit(main())
