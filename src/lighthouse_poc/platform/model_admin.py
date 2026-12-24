"""Models added and edited in the app (Model Management, Catalog; ADR-041, revision 0029).

``config/model_catalog.yaml`` and ``config/model_pricing.yaml`` give a new environment its first models and prices. A
model saved in the app is a new version of its ``model_catalog`` row with ``edited_by`` set, and from then on the files
no longer change it; the same holds for a price. Everything that lists or calls models reads both through the profile:
``catalog_entries``, ``prices_in_force`` and ``profile.models``.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import Any, Callable

from ..config import ModelRoute
from ..exceptions import LighthouseError
from .live import Live
from .model_catalog import ROLES, STATUSES, TASKS, ModelEntry, load_model_catalog
from .model_dependents import DEFAULT, DEFAULT_CHAT, EMBEDDINGS, Dependent, agent_dependents, retire_refusal
from .pricing import PRICE_SOURCES, ModelPrice, load_rate_card
from .scd2 import Scd2Change, change_time

KEY = re.compile(r"[a-z][a-z0-9._-]{1,59}")
ROUTE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
LIMITS = {"model_service": 200, "family": 60, "provider": 60, "notes": 1000, "gateway_model": 200, "platform": 40}
MODEL_VERSION = re.compile(r"\d{1,6}(?:\.\d{1,6}){0,4}")
IN_USE = {"approved", "candidate"}
RETIRED = "retired"
COLUMNS = [
    "model_key",
    "model_service",
    "task",
    "family",
    "provider",
    "roles",
    "status",
    "embedding_dimensions",
    "verified_on",
    "notes",
    "record_hash",
    "valid_from",
    "valid_to",
    "is_current",
    "synced_by",
    "gateway_route",
    "gateway_model",
    "edited_by",
    "register_id",
    "model_version",
    "platform",
]


class ModelInvalid(LighthouseError):
    """The form has errors; ``fields`` maps each field to what is wrong with it."""

    def __init__(self, fields: dict[str, str]):
        super().__init__("; ".join(f"{k}: {v}" for k, v in fields.items()))
        self.fields = fields


@dataclass(frozen=True)
class Edited:
    """What was saved in the app: models with who and when, and prices."""

    models: dict[str, ModelEntry] = field(default_factory=dict)
    changed: dict[str, tuple[str, str]] = field(default_factory=dict)
    prices: tuple[ModelPrice, ...] = ()


def _roles(value: Any) -> tuple[str, ...]:
    """An array as the dialects return it: a list, or its text."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            value = value.strip("{}[]").replace('"', "").split(",")
    return tuple(str(r) for r in (value if value is not None else ()))


class LiveCatalog(Live):
    """The models and prices saved in the app. ``get`` is :class:`Edited`."""

    def __init__(
        self,
        query: Callable[[str], list[dict]],
        table: Callable[[str], str],
        dialect: Any,
        logger: logging.Logger,
        **options: Any,
    ):
        super().__init__(self._edited, Edited(), logger, "model_catalog", **options)
        self._query, self._table, self._dialect = query, table, dialect

    def _edited(self) -> Edited:
        rows = self._query(
            f"SELECT model_key, model_service, task, family, provider, roles, status, embedding_dimensions, "
            f"verified_on, notes, gateway_route, gateway_model, edited_by, valid_from, register_id, model_version, platform "
            f"FROM {self._table('model_catalog')} WHERE is_current = TRUE AND edited_by IS NOT NULL"
        )
        prices = self._query(
            f"SELECT model_key, effective_from, currency, input_usd_per_1m_tokens, output_usd_per_1m_tokens, "
            f"price_source, notes FROM {self._table('model_price')} WHERE edited_by IS NOT NULL"
        )
        return Edited(
            {
                r["model_key"]: ModelEntry(
                    key=r["model_key"],
                    model_service=r["model_service"],
                    task=r["task"],
                    status=r["status"],
                    roles=_roles(r["roles"]),
                    family=r["family"],
                    provider=r["provider"],
                    embedding_dimensions=r["embedding_dimensions"],
                    verified=str(r["verified_on"]) if r["verified_on"] else None,
                    notes=r["notes"],
                    gateway_route=r["gateway_route"],
                    gateway_model=r["gateway_model"],
                    register_id=r.get("register_id"),
                    model_version=r.get("model_version"),
                    platform=r.get("platform"),
                )
                for r in rows
            },
            {r["model_key"]: (r["edited_by"], str(r["valid_from"])) for r in rows},
            tuple(
                ModelPrice(
                    p["model_key"],
                    str(p["effective_from"])[:10],
                    float(p["input_usd_per_1m_tokens"]),
                    float(p["output_usd_per_1m_tokens"]),
                    p["price_source"],
                    p["currency"],
                    p["notes"],
                )
                for p in prices
            ),
        )

    def statements(
        self, entry: ModelEntry, price: ModelPrice | None, actor: str, at: datetime | None = None
    ) -> list[str]:
        """The model's next version (or its first), and its price from a day on."""
        at, q, who = at or change_time(), self._dialect.literal, actor[:200]
        table, prices = self._table("model_catalog"), self._table("model_price")
        values = {
            "model_service": entry.model_service,
            "task": entry.task,
            "family": entry.family,
            "provider": entry.provider,
            "roles": list(entry.roles),
            "status": entry.status,
            "embedding_dimensions": entry.embedding_dimensions,
            "notes": entry.notes,
            "record_hash": entry.record_hash(),
            "synced_by": who,
            "gateway_route": entry.gateway_route,
            "gateway_model": entry.gateway_model,
            "edited_by": who,
            "register_id": entry.register_id,
            "model_version": entry.model_version,
            "platform": entry.platform,
        }
        first = {
            "model_key": entry.key,
            "verified_on": None,
            "valid_from": at,
            "valid_to": None,
            "is_current": True,
            **values,
        }
        change = Scd2Change(table, {"model_key": entry.key}, COLUMNS, self._literal)
        sql = [
            *change.statements(values, at),  # nothing happens without a current row; then the first one is written
            f"INSERT INTO {table} ({', '.join(COLUMNS)})\nSELECT {', '.join(self._typed(c, first[c]) for c in COLUMNS)}\n"
            f"WHERE NOT EXISTS (SELECT 1 FROM {table} WHERE model_key = {q(entry.key)} AND is_current = TRUE)",
        ]
        if price is not None:
            where = f"model_key = {q(price.model_key)} AND effective_from = DATE {q(price.effective_from)}"
            number = self._dialect.double_type
            given = {
                "currency": q(price.currency),
                "input_usd_per_1m_tokens": f"CAST({price.input_per_1m_tokens!r} AS {number})",
                "output_usd_per_1m_tokens": f"CAST({price.output_per_1m_tokens!r} AS {number})",
                "price_source": q(price.price_source),
                "synced_at": q(at),
                "synced_by": q(who),
                "edited_by": q(who),
            }
            sql += [
                f"UPDATE {prices} SET {', '.join(f'{c} = {v}' for c, v in given.items())} WHERE {where}",
                f"INSERT INTO {prices} (model_key, effective_from, {', '.join(given)})\n"
                f"SELECT {q(price.model_key)}, DATE {q(price.effective_from)}, {', '.join(given.values())}\n"
                f"WHERE NOT EXISTS (SELECT 1 FROM {prices} WHERE {where})",
            ]
        return sql

    def _literal(self, value: Any) -> str:
        return (
            f"CAST({value} AS INT)"
            if isinstance(value, int) and not isinstance(value, bool)
            else self._dialect.literal(value)
        )

    def _typed(self, column: str, value: Any) -> str:
        """A SELECT without a table gives NULL no type: name it where the column is not text."""
        kinds = {"embedding_dimensions": "INT", "verified_on": "DATE", "valid_to": "TIMESTAMP"}
        return f"CAST(NULL AS {kinds[column]})" if value is None and column in kinds else self._literal(value)


class LiveModels(Mapping):
    """``profile.models``: the profile's own routes, with the routes given in the app on top."""

    def __init__(self, file: Mapping[str, ModelRoute], catalog: LiveCatalog):
        self.file, self._catalog = dict(file), catalog
        self._seen: tuple[Any, dict[str, ModelRoute]] | None = None

    def _now(self) -> dict[str, ModelRoute]:
        edited = self._catalog.get()
        if self._seen is None or self._seen[0] is not edited:
            self._seen = (edited, {**self.file, **{e.key: r for e in edited.models.values() if (r := self._route(e))}})
        return self._seen[1]

    def _route(self, entry: ModelEntry) -> ModelRoute | None:
        own = self.file.get(entry.key)
        if not (entry.gateway_route or entry.gateway_model):
            return own
        if own is None:
            return ModelRoute(
                alias=entry.key, route=entry.gateway_route, upstream_model=entry.gateway_model, task=entry.task
            )
        return replace(
            own, route=entry.gateway_route or own.route, upstream_model=entry.gateway_model or own.upstream_model
        )

    def __getitem__(self, key: str) -> ModelRoute:
        return self._now()[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._now())

    def __len__(self) -> int:
        return len(self._now())


# ------------------------------------------------------------------ reading
def catalog_entries(profile: Any) -> list[ModelEntry]:
    """Every model: the file's, each replaced by its edited version, then those added in the app."""
    entries, live = load_model_catalog(), getattr(profile, "catalog", None)
    edited = live.get().models if live is not None else {}
    known = {e.key for e in entries}
    return [edited.get(e.key, e) for e in entries] + [edited[k] for k in sorted(set(edited) - known)]


class OfferedModels(Mapping):
    """The routes of models that are not retired: what people may choose and start. ``profile.models`` keeps retired
    ones, because the gateway still has their routes and the rules about who may call them."""

    def __init__(self, profile: Any):
        self._profile = profile

    def _now(self) -> dict[str, ModelRoute]:
        from .model_register import ModelPolicy  # MM8: in enforce, only models the register allows are offered

        retired = {e.key for e in catalog_entries(self._profile) if e.status == RETIRED}
        policy = ModelPolicy(self._profile)
        return {
            k: m
            for k, m in self._profile.models.items()
            if k not in retired and (m.kind == "mock" or policy.offered(k))
        }

    def __getitem__(self, key: str) -> ModelRoute:
        return self._now()[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._now())

    def __len__(self) -> int:
        return len(self._now())


def why_not_retire(
    key: str, defaults: Iterable[str], agents: Iterable[Any], embeddings_in_index: str | None = None
) -> str | None:
    """Why the model has to stay, or None. ``agents``: registry entries; a retired agent uses nothing.
    ``embeddings_in_index``: the embeddings model the knowledge index uses (X-124). Read from the rows *Who depends on
    it* lists (MM2, :mod:`lighthouse_poc.platform.model_dependents`), so both always agree."""
    rows = [Dependent(DEFAULT, k, k, DEFAULT_CHAT, blocks_retire=True) for k in defaults if k == key]
    if embeddings_in_index == key:
        rows.append(Dependent(DEFAULT, EMBEDDINGS, key, EMBEDDINGS, blocks_retire=True))
    return retire_refusal(key, rows + agent_dependents(key, agents, None))


def prices_in_force(profile: Any, today: date | None = None) -> dict[str, ModelPrice]:
    """The price of each model today. Of two with the same first day, the one given in the app counts."""
    live, day = getattr(profile, "catalog", None), (today or date.today()).isoformat()
    rates = [*load_rate_card(), *(live.get().prices if live is not None else ())]
    return {p.model_key: p for p in sorted(rates, key=lambda p: p.effective_from) if p.effective_from <= day}


# ------------------------------------------------------------------ the form
def model_from_form(
    raw: Mapping[str, Any],
    profile: Any,
    key: str | None = None,
    defaults: tuple[str, ...] = (),
    today: date | None = None,
) -> tuple[ModelEntry, ModelPrice | None]:
    """The model and, when it changed, its price. ``key``: the model being edited; None for a new one."""
    errors: dict[str, str] = {}
    text = lambda name: str(raw.get(name) or "").strip() or None
    known = {e.key: e for e in catalog_entries(profile)}
    old = known.get(key) if key else None
    name = key or text("key") or ""
    if key is None and not KEY.fullmatch(name):
        errors["key"] = "needs 2 to 60 lower-case letters, digits, dots, - or _, and starts with a letter"
    elif key is None and (name in known or (name in profile.models and profile.models[name].kind == "mock")):
        errors["key"] = "is already used by another model"  # a route of the profile alone may join the catalog (X-48)
    for item, limit in LIMITS.items():
        value = text(item) or ""
        if len(value) > limit or any(ord(c) < 32 and c not in "\n\t" for c in value):
            errors[item] = f"can have at most {limit} characters"
    if not text("model_service"):
        errors["model_service"] = "is required"
    task, status = text("task") or "chat", text("status") or ""
    if task not in TASKS:
        errors["task"] = "must be chat or embeddings"
    if status not in STATUSES:
        errors["status"] = "must be one of " + ", ".join(sorted(STATUSES))
    elif name in defaults and status not in IN_USE:
        errors["status"] = "must stay approved or candidate, because this is a default model"
    roles = (
        ("embedding",) if task == "embeddings" else tuple(r for r in ("app", "judge") if r in (raw.get("roles") or ()))
    )
    if not roles or set(raw.get("roles") or ()) - ROLES:
        errors["roles"] = "needs at least one choice"
    dimensions = raw.get("embedding_dimensions") if task == "embeddings" else None
    if task == "embeddings" and (
        isinstance(dimensions, bool) or not isinstance(dimensions, int) or not 0 < dimensions <= 100_000
    ):
        errors["embedding_dimensions"] = "is required for embeddings: a whole number above 0"
    route, served = text("gateway_route"), text("gateway_model")
    by_route = profile.gateway.kind == "kong"
    if not by_route:
        route = None
    elif route and not ROUTE.fullmatch(route):
        errors["gateway_route"] = "can have letters, digits, dots, - and _ only"
    elif "judge" in roles and route and not served:
        errors["gateway_model"] = "is required for a judge, so that scores always come from the same model"
    register_id, version, platform = _register_fields(raw, old, profile, text, errors)
    price = _price(raw, name, prices_in_force(profile, today).get(key) if key else None, today or date.today(), errors)
    if errors:
        raise ModelInvalid(errors)
    own = getattr(profile.models, "file", profile.models).get(name)
    entry = ModelEntry(
        key=name,
        model_service=text("model_service"),
        task=task,
        status=status,
        roles=roles,
        family=text("family"),
        provider=text("provider"),
        embedding_dimensions=dimensions,
        verified=old.verified if old else None,
        notes=text("notes"),
        gateway_route=None if own and own.route == route else route,  # the profile's own route: not copied
        gateway_model=None if own and own.upstream_model == served else served,
        register_id=register_id,
        model_version=version,
        platform=platform,
    )
    return entry, price


def _register_fields(raw, old, profile, text, errors):
    """The register entry, version and platform the model names (MM8). A form that leaves a field out keeps what the
    model had; an empty value clears it."""
    given = lambda name: (text(name) if name in raw else getattr(old, name, None)) or None  # noqa: E731
    register_id, version, platform = given("register_id"), given("model_version"), given("platform")
    if version and not MODEL_VERSION.fullmatch(version):
        errors["model_version"] = "must be whole numbers with dots, such as 4.6"
    if platform and (len(platform) > LIMITS["platform"] or any(ord(c) < 32 for c in platform)):
        errors["platform"] = f"can have at most {LIMITS['platform']} characters"
    if register_id and "register_id" in raw and register_id != getattr(old, "register_id", None):
        register = getattr(profile, "register", None)
        found = register.get() if register is not None else None
        if found is None:
            errors["register_id"] = "could not be checked now because the register cannot be read; please try again"
        elif register_id not in found:
            errors["register_id"] = "is not an entry of the register"
    return register_id, version, platform


def _price(
    raw: Mapping[str, Any], key: str, now: ModelPrice | None, today: date, errors: dict[str, str]
) -> ModelPrice | None:
    given = {n: raw.get(n) for n in ("input_usd_per_1m", "output_usd_per_1m")}
    if all(v in (None, "") for v in given.values()):
        if now is not None:
            errors["input_usd_per_1m"] = "cannot be removed; enter the new price"
        return None
    for name, value in given.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value < 1_000_000:
            errors[name] = "must be a number, 0 or more"
    source = raw.get("price_source") or "list"
    if source not in PRICE_SOURCES:
        errors["price_source"] = "must be one of " + ", ".join(sorted(PRICE_SOURCES))
    if set(errors) & {*given, "price_source"}:
        return None
    if now and (now.input_per_1m_tokens, now.output_per_1m_tokens, now.price_source) == (
        *map(float, given.values()),
        source,
    ):
        return None
    return ModelPrice(
        key, today.isoformat(), float(given["input_usd_per_1m"]), float(given["output_usd_per_1m"]), source
    )
