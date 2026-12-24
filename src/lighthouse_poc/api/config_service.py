"""Settings saved in the app, applied while it runs (X-119, moved from ``services``)."""

from __future__ import annotations
import threading
import time
from .part import Part


class LiveConfigService(Part):
    def __init__(self, app, config_ttl):
        super().__init__(app)
        self._config_ttl = config_ttl
        self._config_read_at: float | None = None  # never read (monotonic time can be < TTL after boot)

    # ------------------------------------------------------------ live settings (notebook 06)
    def refresh_config(self, force: bool = False, background: bool = False) -> None:
        """Re-read <mkt>.app_config (at most once per TTL, only when requests arrive) and apply
        changes: a new store/cache, or a rebuilt copilot. Never fails a request. background=True
        (chat, models) does not make the request wait for the warehouse query."""
        if (
            not force
            and self._config_read_at is not None
            and time.monotonic() - self._config_read_at < self._config_ttl
        ):
            return
        self._config_read_at = time.monotonic()
        if background:
            threading.Thread(target=self._read_config, name="app-config", daemon=True).start()
            return
        self._read_config()

    def _read_config(self) -> None:
        try:
            from ..platform.app_config import merge_rows, read_sql
            from ..platform.runtime import platform_names

            rows = self.app.sql.read(
                read_sql(platform_names(self.profile), self.app.settings.app_name, self.app.queries.dialect)
            )
            models = {m["key"] for m in self.app.models(apply=False)}
            wanted = merge_rows(self.app.config, rows, models)
        except Exception as exc:  # table missing, warehouse asleep...: keep current
            self.app.config_status = f"kept current settings ({type(exc).__name__})"
            return
        self.app.config_status = f"read {len(rows)} stored settings"
        if wanted != self.app.config:
            self.apply_config(wanted)

    def apply_config(self, wanted) -> None:
        with self.app._lock:  # never switch in the middle of a turn
            old, self.app.config = self.app.config, wanted
            if wanted.session_store != old.session_store and self.app._store_factory:
                store, cache, effective = self.app._store_factory(wanted.session_store)
                self.app.store, self.app.cache = store, cache
                from dataclasses import replace

                self.app.settings = replace(self.app.settings, session_store=effective)
            self.app.chats._forget_agents()
        self.logger.info("app_config_applied", extra={"config": wanted.as_dict(), "previous": old.as_dict()})
