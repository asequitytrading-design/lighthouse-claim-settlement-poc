"""The Kong connection given in the app (revision 0030, ADR-042): addresses, key, Admin API, offered models.

The deployment's profile gives the first settings; a saved connection replaces them everywhere within seconds
(``LiveGateway`` stands in ``profile.gateway``). Secrets are stored encrypted and never leave the server again. A key is
only sent to the host it was entered for: another host needs the key again.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Any, Callable, Mapping
from urllib.parse import urlsplit

from ..config import AuthConfig, GatewayAdminConfig, GatewayConfig
from .live import Live
from .secret_box import SECRETS_ENV, SecretBox

TABLE = "gateway_connection"
COLUMNS = (
    "base_url",
    "key_header",
    "key_encrypted",
    "admin_kind",
    "admin_url",
    "admin_token_encrypted",
    "admin_workspace",
    "environment",
    "offered_models",
    "updated_by",
    "updated_at",
)
_HEADER = re.compile(r"^[A-Za-z0-9-]{1,64}$")
_RESERVED = {"host", "content-type", "content-length", "connection", "transfer-encoding", "cookie", "accept"}
_WORKSPACE = re.compile(r"^[A-Za-z0-9._~-]{1,64}$")
_ENVIRONMENT = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
_SECRET = re.compile(r"^[\x21-\x7e]{1,1000}$")  # printable, no space: safe in a header


class ConnectionInvalid(ValueError):
    def __init__(self, fields: dict[str, str]):
        super().__init__("the connection is not complete")
        self.fields = fields


@dataclass(frozen=True)
class Draft:
    """A connection as entered. A secret that was left empty is the one in use (``config`` holds it)."""

    config: GatewayConfig
    new_key: str | None = field(default=None, repr=False)
    new_token: str | None = field(default=None, repr=False)
    drop_token: bool = False


def origin(url: str | None) -> tuple:
    parts = urlsplit(url or "")
    return parts.scheme, parts.hostname, parts.port or {"http": 80, "https": 443}.get(parts.scheme)


class LiveConnection(Live):
    """The gateway's settings in force: the saved connection, or the deployment's own."""

    def __init__(
        self,
        file: GatewayConfig,
        query: Callable[[str], list[dict]],
        table: Callable[[str], str],
        dialect: Any,
        logger: logging.Logger,
        box: SecretBox | None = None,
        **options: Any,
    ):
        self.file, self._query, self._table, self._dialect = file, query, table, dialect
        self.box, self.row = box or SecretBox(), None
        super().__init__(self._load_config, file, logger, "gateway_connection", **options)

    def _load_config(self) -> GatewayConfig:
        rows = self._query(f"SELECT {', '.join(COLUMNS)} FROM {self._table(TABLE)} WHERE connection_id = 'main'")
        config = self.config_of(rows[0]) if rows else self.file
        self.row = rows[0] if rows else None
        return config

    def config_of(self, row: dict) -> GatewayConfig:
        """A stored secret that cannot be read stays "stored": no call goes out with another key instead."""
        auth = self.file.auth
        if row["key_encrypted"]:
            auth = AuthConfig("stored", row["key_header"], value=self.box.open(row["key_encrypted"]))
        elif auth.type != "none" and origin(row["base_url"]) != origin(self.file.base_url):
            auth = AuthConfig("stored", row["key_header"])  # the deployment moved since: its key is not for this host
        elif auth.type == "api_key_header":
            auth = replace(auth, header=row["key_header"])
        token = row["admin_token_encrypted"]
        # the deployment's token goes to the deployment's own Admin API only
        own = token is None and origin(row["admin_url"]) == origin(self.file.admin.url)
        admin = replace(
            self.file.admin,
            kind=row["admin_kind"],
            url=row["admin_url"],
            workspace=row["admin_workspace"],
            environment=row["environment"],
            token_env=self.file.admin.token_env if own else None,
            token_stored=bool(token),
            token=self.box.open(token) if token else None,
            models=tuple(m for m in (row["offered_models"] or "").split("\n") if m),
        )
        return replace(self.file, base_url=row["base_url"], auth=auth, admin=admin)

    # -------------------------------------------------------------- changes
    def draft(self, raw: Mapping[str, Any]) -> Draft:
        """The entered connection. Raises :class:`ConnectionInvalid` with what is wrong per field."""
        now, wrong = self.get(), {}

        def text(name: str) -> str:
            value = raw.get(name)
            return value.strip() if isinstance(value, str) else ""

        base_url, admin_url = text("base_url").rstrip("/"), text("admin_url").rstrip("/")
        managed = raw.get("managed") is True
        header, environment = text("key_header") or "apikey", text("environment")
        workspace, key, token = text("workspace") or None, text("key") or None, text("token") or None
        models = list(dict.fromkeys(m.strip() for m in str(raw.get("models") or "").split("\n") if m.strip()))
        _check_url(wrong, "base_url", base_url)
        if not _HEADER.match(header) or header.lower() in _RESERVED:
            wrong["key_header"] = "is not a header name Kong can read a key from"
        for name, value in (("key", key), ("token", token)):
            if value and not _SECRET.match(value):
                wrong[name] = "must not contain spaces or line breaks"
            elif value and not self.box.ready:
                wrong[name] = f"cannot be stored: this deployment has no {SECRETS_ENV} (see the steps on this page)"
        if managed:
            _check_url(wrong, "admin_url", admin_url)
            if workspace and not _WORKSPACE.match(workspace):
                wrong["workspace"] = "holds a character Kong does not allow"
            if not _ENVIRONMENT.match(environment):
                wrong["environment"] = "must be lowercase letters, digits and '-', at most 40"
        if len(models) > 200 or any(len(m) > 200 or any(ord(c) < 32 for c in m) for m in models):
            wrong["models"] = "can be at most 200 names of 200 characters, one per line"
        if not key and "base_url" not in wrong and origin(base_url) != origin(now.base_url):
            wrong.setdefault("key", "is needed again, because the address points to another host")
        auth = (
            AuthConfig("stored", header, value=key)
            if key
            else now.auth
            if now.auth.type == "none"
            else replace(now.auth, header=header)
        )
        drop = managed and raw.get("no_token") is True and not token
        old = now.admin
        if (
            managed
            and not token
            and not drop
            and "admin_url" not in wrong
            and _has_token(old)
            and origin(admin_url) != origin(old.url)
        ):
            wrong.setdefault("token", "is needed again, because the Admin API is on another host")
        if wrong:
            raise ConnectionInvalid(wrong)
        if managed:
            admin = replace(
                old, kind="kong", url=admin_url, workspace=workspace, environment=environment, models=tuple(models)
            )
            if token:
                admin = replace(admin, token_env=None, token_stored=True, token=token)
            elif drop:
                admin = replace(admin, token_env=None, token_stored=False, token=None)
        else:  # addresses stay, so switching it on again needs no typing
            admin = replace(old, kind="none", models=tuple(models))
        return Draft(replace(now, base_url=base_url, auth=auth, admin=admin), key, token, drop)

    def statements(self, draft: Draft, actor: str) -> list[str]:
        config, row, q = draft.config, self.row or {}, self._dialect.literal
        # an empty string is "no token": NULL would mean the deployment's own
        token = (
            self.box.seal(draft.new_token)
            if draft.new_token
            else ""
            if draft.drop_token
            else row.get("admin_token_encrypted")
        )
        values = dict(
            zip(
                COLUMNS,
                (
                    config.base_url,
                    config.auth.header or "apikey",
                    self.box.seal(draft.new_key) if draft.new_key else row.get("key_encrypted"),
                    config.admin.kind,
                    config.admin.url,
                    token,
                    config.admin.workspace,
                    config.admin.environment,
                    "\n".join(config.admin.models) or None,
                    actor,
                    datetime.now(timezone.utc),
                ),
                strict=True,
            )
        )
        table = self._table(TABLE)
        return [
            f"UPDATE {table} SET {', '.join(f'{c} = {q(v)}' for c, v in values.items())} WHERE connection_id = 'main'",
            f"INSERT INTO {table} (connection_id, {', '.join(values)})\nSELECT 'main', {', '.join(q(v) for v in values.values())}\n"
            f"WHERE NOT EXISTS (SELECT 1 FROM {table} WHERE connection_id = 'main')",
        ]

    def remove_statements(self) -> list[str]:
        return [f"DELETE FROM {self._table(TABLE)} WHERE connection_id = 'main'"]


def _has_token(admin: GatewayAdminConfig) -> bool:
    return bool(admin.token_stored or admin.token_env)


def _check_url(wrong: dict[str, str], name: str, url: str) -> None:
    try:
        parts = urlsplit(url)
        bad = parts.scheme not in ("http", "https") or not parts.hostname or (parts.port is not None and parts.port < 1)
    except ValueError:
        bad = True
    if bad:
        wrong[name] = "must start with http:// or https:// and name a host"
    elif (
        parts.username or parts.password or parts.query or parts.fragment or re.search(r"[\s\\]", url) or len(url) > 500
    ):
        wrong[name] = "must be an address only, without a user, a password or a query"


class LiveGateway:
    """Stands in ``profile.gateway``; every read sees the settings in force."""

    def __init__(self, connection: LiveConnection):
        self._connection = connection

    def __getattr__(self, name: str) -> Any:
        if name.startswith("__") or name == "_connection":
            raise AttributeError(name)
        return getattr(self._connection.get(), name)
