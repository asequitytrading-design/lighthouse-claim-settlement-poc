"""Usage dashboard of the demo UI: the Lakeview observability dashboard (platform/dashboard.py,
ADR-014) rebuilt over the same call-grain dataset, with the same filters and drill-down.

Like Lakeview, every chart aggregates one call-grain dataset (``v_model_call_cost``), so one
set of filters applies to all of them, and clicking a model, use case, activity, purpose or
status in a chart adds it as a filter (cross-filtering). Only the time window is pushed into
SQL; the dimension filters and aggregations run here on the cached rows, so changing a filter
answers without another warehouse query.

Pages (same as Lakeview):
  overview   KPIs, calls/cost per day by model, calls by model and status, tokens, latency and
             cost by model, latency percentiles (p50/p95/p99/max), rate card
  drill-down one model: cost by purpose, calls by use case and activity, calls by status code,
             input tokens and max latency per hour, the individual calls
"""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import date, datetime
from typing import Any, Iterable

FILTER_DIMENSIONS = ("model_key", "use_case_id", "activity", "purpose", "status")
CALL_COLUMNS = (
    "event_time",
    "event_date",
    "event_hour",
    "environment",
    "use_case_id",
    "activity",
    "purpose",
    "model_key",
    "model_service",
    "prompt_version",
    "run_id",
    "case_id",
    "status",
    "is_error",
    "status_code",
    "error_category",
    "latency_ms",
    "input_tokens",
    "output_tokens",
    "total_tokens",
    "input_cost_usd",
    "output_cost_usd",
    "total_cost_usd",
    "price_source",
    "gateway_confirmed",
    "app_recorded",
)
MAX_ROWS = 50000
CACHED_DAYS = 90  # the API caches one 90-day window and cuts shorter windows from it
TABLE_ROWS = 200


def calls_sql(
    view: str,
    days: int | None = None,
    start: date | None = None,
    end: date | None = None,
    dialect=None,
    org_clause: str | None = None,
) -> str:
    """The call-grain window query; time arithmetic comes from the PlatformStore dialect (R13)."""
    from ..platform.dialect import DatabricksDialect

    dialect = dialect or DatabricksDialect()
    if start or end:
        clauses = []
        if start:
            clauses.append(f"event_date >= DATE'{start.isoformat()}'")
        if end:
            clauses.append(f"event_date <= DATE'{end.isoformat()}'")
        where = " AND ".join(clauses)
    else:
        where = dialect.since("event_time", int(days or 7), "DAYS")
    if org_clause:  # access control: the organization's calls (AC9)
        where = f"{where} AND {org_clause}"
    return (
        f"SELECT {', '.join(CALL_COLUMNS)} FROM {view} WHERE {where} ORDER BY event_time DESC {dialect.page(MAX_ROWS)}"
    )


def _as_datetime(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00").replace(" ", "T"))
    except ValueError:
        return None


def in_window(
    rows: list[dict],
    days: int | None = None,
    start: date | None = None,
    end: date | None = None,
    now: datetime | None = None,
) -> list[dict]:
    """The rows of a time window, cut from a longer cached window (same rules as calls_sql:
    last ``days`` by event_time, or start/end inclusive by event date)."""
    if start or end:
        out = []
        for r in rows:
            day = _day(r.get("event_date") or r.get("event_time"))
            if day and (not start or day >= start.isoformat()) and (not end or day <= end.isoformat()):
                out.append(r)
        return out
    out = []
    for r in rows:
        moment = _as_datetime(r.get("event_time"))
        if moment is None:
            continue
        reference = now or (datetime.now(moment.tzinfo) if moment.tzinfo else datetime.utcnow())
        if (reference - moment).total_seconds() <= int(days or 7) * 86400:
            out.append(r)
    return out


def _num(value: Any) -> float:
    try:
        return float(value) if value is not None else 0.0
    except (TypeError, ValueError):
        return 0.0


def _day(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, (datetime, date)):
        return value.isoformat()[:10]
    return str(value)[:10]


def _hour(row: dict) -> str | None:
    value = row.get("event_hour") or row.get("event_time")
    if value is None:
        return None
    text = value.isoformat() if isinstance(value, (datetime, date)) else str(value)
    return text[:13].replace(" ", "T") + ":00"


def facets(rows: Iterable[dict]) -> dict[str, list[str]]:
    values: dict[str, set] = {d: set() for d in FILTER_DIMENSIONS}
    for row in rows:
        for d in FILTER_DIMENSIONS:
            if row.get(d) is not None:
                values[d].add(str(row[d]))
    return {d: sorted(v) for d, v in values.items()}


def apply_filters(rows: Iterable[dict], filters: dict[str, list[str]]) -> list[dict]:
    active = {d: set(v) for d, v in filters.items() if d in FILTER_DIMENSIONS and v}
    return [r for r in rows if all(str(r.get(d)) in allowed for d, allowed in active.items())]


def percentile(values: list[float], q: float) -> float | None:
    """Nearest-rank percentile (exact, unlike percentile_approx)."""
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, math.ceil(q * len(ordered)) - 1))
    return ordered[index]


def _group(rows: list[dict], keys: tuple[str, ...], measures: dict[str, tuple[str, str]]) -> list[dict]:
    """measures: output name -> (function, column); functions count | sum | avg | max."""
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for r in rows:
        groups[tuple(r.get(k) for k in keys)].append(r)
    out = []
    for key, members in groups.items():
        item = dict(zip(keys, key))
        for name, (fn, column) in measures.items():
            vals = [_num(m.get(column)) for m in members if m.get(column) is not None] if column != "*" else []
            if fn == "count":
                item[name] = len(members)
            elif fn == "sum":
                item[name] = round(sum(vals), 6)
            elif fn == "avg":
                item[name] = round(sum(vals) / len(vals), 1) if vals else None
            elif fn == "max":
                item[name] = max(vals) if vals else None
        out.append(item)
    return out


def _pivot(rows: list[dict], x: str, series: str, measure: str) -> tuple[list[dict], list[str]]:
    """Long rows -> one row per x with one column per series value (chart-ready)."""
    names = sorted({str(r[series]) for r in rows if r.get(series) is not None})
    table: dict[Any, dict] = {}
    for r in rows:
        point = table.setdefault(r[x], {x: r[x], **{n: 0 for n in names}})
        point[str(r[series])] = r[measure]
    return [table[k] for k in sorted(table, key=lambda v: str(v))], names


def kpis(rows: list[dict]) -> dict:
    latencies = [_num(r["latency_ms"]) for r in rows if r.get("latency_ms") is not None]
    return {
        "calls": len(rows),
        "errors": int(sum(_num(r.get("is_error")) for r in rows)),
        "input_tokens": int(sum(_num(r.get("input_tokens")) for r in rows)),
        "output_tokens": int(sum(_num(r.get("output_tokens")) for r in rows)),
        "cost_usd": round(sum(_num(r.get("total_cost_usd")) for r in rows), 6),
        "avg_latency_ms": round(sum(latencies) / len(latencies), 1) if latencies else None,
        "gateway_confirmed": sum(bool(r.get("gateway_confirmed")) for r in rows),
    }


def latency_table(rows: list[dict]) -> list[dict]:
    groups: dict[tuple, list[float]] = defaultdict(list)
    for r in rows:
        if r.get("latency_ms") is not None:
            groups[(r.get("model_key"), r.get("use_case_id"), r.get("activity"), r.get("purpose"))].append(
                _num(r["latency_ms"])
            )
    out = []
    for (model, use_case, activity, purpose), vals in groups.items():
        out.append(
            {
                "model_key": model,
                "use_case_id": use_case,
                "activity": activity,
                "purpose": purpose,
                "calls": len(vals),
                "latency_p50_ms": percentile(vals, 0.5),
                "latency_p95_ms": percentile(vals, 0.95),
                "latency_p99_ms": percentile(vals, 0.99),
                "latency_max_ms": max(vals),
            }
        )
    return sorted(out, key=lambda r: -r["calls"])


def overview(rows: list[dict]) -> dict:
    for r in rows:
        r.setdefault("_day", _day(r.get("event_date") or r.get("event_time")))
    calls_daily, models = _pivot(
        _group(rows, ("_day", "model_key"), {"calls": ("count", "*")}), "_day", "model_key", "calls"
    )
    cost_daily, _ = _pivot(
        _group(rows, ("_day", "model_key"), {"cost": ("sum", "total_cost_usd")}), "_day", "model_key", "cost"
    )
    by_status, statuses = _pivot(
        _group(rows, ("model_key", "status"), {"calls": ("count", "*")}), "model_key", "status", "calls"
    )
    by_model = _group(
        rows,
        ("model_key",),
        {
            "calls": ("count", "*"),
            "errors": ("sum", "is_error"),
            "input_tokens": ("sum", "input_tokens"),
            "output_tokens": ("sum", "output_tokens"),
            "avg_latency_ms": ("avg", "latency_ms"),
            "input_cost_usd": ("sum", "input_cost_usd"),
            "output_cost_usd": ("sum", "output_cost_usd"),
            "cost_usd": ("sum", "total_cost_usd"),
        },
    )
    return {
        "kpis": kpis(rows),
        "models": models,
        "statuses": statuses,
        "calls_daily": [{"day": p.pop("_day"), **p} for p in calls_daily],
        "cost_daily": [{"day": p.pop("_day"), **p} for p in cost_daily],
        "by_status": by_status,
        "by_model": sorted(by_model, key=lambda r: -r["calls"]),
        "latency": latency_table(rows),
    }


CALL_TABLE_COLUMNS = (
    "event_time",
    "model_key",
    "use_case_id",
    "activity",
    "purpose",
    "status",
    "status_code",
    "error_category",
    "latency_ms",
    "input_tokens",
    "output_tokens",
    "total_cost_usd",
    "prompt_version",
    "case_id",
    "run_id",
    "gateway_confirmed",
    "app_recorded",
)


def calls_page(rows: list[dict], limit: int = 10, offset: int = 0) -> dict:
    """One page of the individual calls (newest first) for the drill-down table (R14)."""
    limit = max(1, min(int(limit), 500))
    offset = max(0, int(offset))
    page = [{c: r.get(c) for c in CALL_TABLE_COLUMNS} for r in rows[offset : offset + limit]]
    return {"calls": page, "total": len(rows), "limit": limit, "offset": offset}


def drilldown(rows: list[dict]) -> dict:
    for r in rows:
        r.setdefault("_hour", _hour(r))
    cost_purpose, purpose_models = _pivot(
        _group(rows, ("purpose", "model_key"), {"cost": ("sum", "total_cost_usd")}), "purpose", "model_key", "cost"
    )
    use_case, activities = _pivot(
        _group(rows, ("use_case_id", "activity"), {"calls": ("count", "*")}), "use_case_id", "activity", "calls"
    )
    codes, code_models = _pivot(
        _group(
            [{**r, "status_code": str(r.get("status_code") or "n/a")} for r in rows],
            ("status_code", "model_key"),
            {"calls": ("count", "*")},
        ),
        "status_code",
        "model_key",
        "calls",
    )
    tokens_hour, hour_models = _pivot(
        _group(rows, ("_hour", "model_key"), {"tokens": ("sum", "input_tokens")}), "_hour", "model_key", "tokens"
    )
    latency_hour, _ = _pivot(
        _group(rows, ("_hour", "model_key"), {"max": ("max", "latency_ms")}), "_hour", "model_key", "max"
    )
    table = calls_page(rows, TABLE_ROWS)["calls"]  # first page; the table pages via /api/dashboard/calls
    return {
        "kpis": kpis(rows),
        "cost_by_purpose": cost_purpose,
        "purpose_models": purpose_models,
        "calls_by_use_case": use_case,
        "activities": activities,
        "calls_by_status_code": codes,
        "code_models": code_models,
        "tokens_hourly": [{"hour": p.pop("_hour"), **p} for p in tokens_hour],
        "latency_hourly": [{"hour": p.pop("_hour"), **p} for p in latency_hour],
        "hour_models": hour_models,
        "calls": table,
        "calls_total": len(rows),
    }


def build(rows: list[dict], filters: dict[str, list[str]], page: str = "overview") -> dict:
    """The page's data for the filtered rows, plus filter choices over the whole window."""
    filtered = apply_filters(rows, filters)
    body = drilldown(filtered) if page == "drilldown" else overview(filtered)
    return {
        "page": page,
        "facets": facets(rows),
        "filters": {k: v for k, v in filters.items() if v},
        "rows_in_window": len(rows),
        "rows_filtered": len(filtered),
        "truncated": len(rows) >= MAX_ROWS,
        **body,
    }
