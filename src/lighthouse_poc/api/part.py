"""One area of ``AppServices`` (X-116 to X-119). ``app`` is the composition root: everything shared is reached there."""

from __future__ import annotations

from typing import Any


class Part:
    def __init__(self, app: Any):
        self.app = app

    @property
    def profile(self):
        return self.app.profile

    @property
    def logger(self):
        return self.app.logger
