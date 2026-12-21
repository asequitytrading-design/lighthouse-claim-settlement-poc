"""Secrets people enter in the app, encrypted before they are stored (ADR-042).

The key comes from the deployment (``LIGHTHOUSE_SECRETS_KEY``, a long random value from its secret store), never from
the database: a copy of the database alone does not give the secrets away. Another value makes stored secrets unreadable.
"""

from __future__ import annotations

import base64
import hashlib
import os
from typing import Mapping

from ..exceptions import ConfigurationError

SECRETS_ENV = "LIGHTHOUSE_SECRETS_KEY"
MIN_LENGTH = 32


class SecretBox:
    def __init__(self, env: Mapping[str, str] | None = None):
        self._value = ((os.environ if env is None else env).get(SECRETS_ENV) or "").strip()

    @property
    def ready(self) -> bool:
        if len(self._value) < MIN_LENGTH:
            return False
        try:
            self._fernet()
        except ImportError:
            return False
        return True

    def _fernet(self):
        from cryptography.fernet import Fernet

        return Fernet(base64.urlsafe_b64encode(hashlib.sha256(self._value.encode()).digest()))

    def seal(self, secret: str) -> str:
        if not self.ready:
            raise ConfigurationError(f"{SECRETS_ENV} is not set (at least {MIN_LENGTH} characters)")
        return self._fernet().encrypt(secret.encode()).decode()

    def open(self, sealed: str) -> str | None:
        """The secret; None when this deployment's key does not fit."""
        if not self.ready:
            return None
        from cryptography.fernet import InvalidToken

        try:
            return self._fernet().decrypt(sealed.encode()).decode()
        except InvalidToken:
            return None
