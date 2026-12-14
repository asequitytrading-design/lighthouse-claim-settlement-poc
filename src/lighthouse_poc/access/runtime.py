"""Access control as the app runs it: store, authorizer, sign-in and provider from the profile.

``AccessRuntime.build`` reads ``access`` and ``platform.identity`` from the profile. Without a
platform store (profile ``local``) access control is unavailable and must be ``off``; with one, the
store is the access-control tables of revision 0010.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable

from ..exceptions import ConfigurationError
from .admin import AccessAdmin
from .authorizer import Authorizer, InMemoryBindings
from .catalog import RoleCatalog
from .model import AccessMode
from .providers import DevPersonaProvider, IdentityProvider, provider_for
from .signin import SignInService
from .store import AccessStore

if TYPE_CHECKING:
    from .memory_store import MemoryAccessStore


@dataclass
class AccessRuntime:
    mode: AccessMode
    catalog: RoleCatalog
    authorizer: Authorizer
    provider: IdentityProvider | None
    store: "AccessStore | MemoryAccessStore | None" = None
    signin: SignInService | None = None
    admin: AccessAdmin | None = None
    _dev_ready: bool = False

    @property
    def available(self) -> bool:
        return self.store is not None and self.provider is not None

    @classmethod
    def build(cls, profile, sql: Callable[[], tuple] | None, logger: logging.Logger,
              workspace: str | None = None) -> "AccessRuntime":
        access = profile.access
        mode = AccessMode(access.mode)
        catalog = RoleCatalog.load(access.roles_file)
        provider = provider_for(profile, workspace)
        store = None
        if profile.platform is not None and sql is not None and provider is not None:
            from ..platform.access_queries import AccessQueries
            from ..platform.queries import queries_for
            from ..platform.runtime import platform_names
            names = platform_names(profile)
            query, execute = sql()
            store = AccessStore(query, execute, AccessQueries(mkt=f"{names.catalog}.{names.marketplace}",
                                                              dialect=queries_for(profile).dialect), logger)
        if store is None and isinstance(provider, DevPersonaProvider):
            from .memory_store import MemoryAccessStore       # dev sign-in without a platform store
            store = MemoryAccessStore(logger)
        if mode is not AccessMode.OFF and store is None:
            raise ConfigurationError(
                f"access.mode {mode.value} needs a platform store and a sign-in provider (platform section and "
                "platform.identity in the profile); use access.mode off on this profile")
        authorizer = Authorizer(catalog, store or InMemoryBindings(), mode=mode, audit=store, logger=logger)
        signin = admin = None
        if store is not None:
            signin = SignInService(store, authorizer, access.session_hours, access.idle_minutes,
                                   access.bootstrap_superadmins)
            admin = AccessAdmin(store, authorizer)
        return cls(mode, catalog, authorizer, provider, store, signin, admin)

    def ensure_dev_directory(self) -> None:
        """Dev provider: create the personas' orgs and group mappings once (idempotent)."""
        if self._dev_ready or not isinstance(self.provider, DevPersonaProvider) or self.store is None:
            return
        directory = self.provider.directory
        for org_id, name in directory.organizations:
            if self.store.get_org(org_id) is None:
                self.store.create_org(org_id, name, "dev-directory")
        existing = {(m.idp_group, m.org_id, m.role) for org in [None, *(o for o, _ in directory.organizations)]
                    for m in self.store.mappings_for_org(org) if m.issuer == directory.issuer}
        for group, org_id, role in directory.group_mappings:
            if (group, org_id, role) not in existing:
                self.store.add_mapping(directory.issuer, group, org_id, role, "dev-directory")
        self._dev_ready = True
