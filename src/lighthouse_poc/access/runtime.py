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
from .providers import DevDirectory, DevPersonaProvider, IdentityProvider, provider_for
from .signin import SignInService
from .store import AccessStore

if TYPE_CHECKING:
    from .ports import AccessStorePort


@dataclass
class AccessRuntime:
    mode: AccessMode
    catalog: RoleCatalog
    authorizer: Authorizer
    provider: IdentityProvider | None
    store: "AccessStorePort | None" = None
    signin: SignInService | None = None
    admin: AccessAdmin | None = None
    seed: "DevDirectory | None" = None  # orgs + group mappings to write for ``seed_issuer``
    seed_issuer: str | None = None
    _seeded: bool = False

    @property
    def enforced(self) -> bool:
        return self.mode is AccessMode.ENFORCE

    @property
    def available(self) -> bool:
        return self.store is not None and self.provider is not None

    @classmethod
    def build(
        cls, profile, sql: Callable[[], tuple] | None, logger: logging.Logger, workspace: str | None = None
    ) -> "AccessRuntime":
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
            platform_queries = AccessQueries(
                mkt=f"{names.catalog}.{names.marketplace}", dialect=queries_for(profile).dialect
            )
            if access.store == "ops":
                # People, bindings, sessions and the audit on the operational Postgres (Lakebase); who owns prompts
                # and what is shared stays in the platform store (PF8, ADR-047).
                from ..platform.access_sql import access_queries_for, ops_access_sql
                from .store import ResourceTarget

                ops_query, ops_execute = ops_access_sql(profile, logger)
                store = AccessStore(
                    ops_query,
                    ops_execute,
                    access_queries_for(profile),
                    logger,
                    resources=ResourceTarget(query, execute, platform_queries),
                )
            else:
                store = AccessStore(query, execute, platform_queries, logger)
        if store is None and isinstance(provider, DevPersonaProvider):
            from .memory_store import MemoryAccessStore  # dev sign-in without a platform store

            store = MemoryAccessStore(logger)
        if mode is not AccessMode.OFF and store is None:
            raise ConfigurationError(
                f"access.mode {mode.value} needs a platform store and a sign-in provider (platform section and "
                "platform.identity in the profile); use access.mode off on this profile"
            )
        authorizer = Authorizer(catalog, store or InMemoryBindings(), mode=mode, audit=store, logger=logger)
        signin = admin = None
        if store is not None:
            signin = SignInService(
                store, authorizer, access.session_hours, access.idle_minutes, access.bootstrap_superadmins
            )
            admin = AccessAdmin(store, authorizer)
        seed = issuer = None
        if isinstance(provider, DevPersonaProvider):
            seed, issuer = provider.directory, provider.directory.issuer
        elif access.seed_group_mappings and provider is not None and provider.key == "oidc":
            if not str(profile.name).startswith("local"):
                raise ConfigurationError("access.seed_group_mappings is for local profiles only")
            seed, issuer = DevDirectory.load(access.personas_file), provider.settings.issuer
        return cls(mode, catalog, authorizer, provider, store, signin, admin, seed, issuer)

    def ensure_directory(self) -> None:
        """Local sign-in: create the personas file's orgs and its group mappings for the issuer in use
        (dev personas, or the local Keycloak) once; idempotent."""
        if self._seeded or self.seed is None or self.store is None:
            return
        directory = self.seed
        for org_id, name in directory.organizations:
            org = self.store.get_org(org_id)
            if org is None:
                self.store.create_org(org_id, name, "dev-directory")
            elif org.name != name:  # the file is where local organizations are named
                self.store.rename_org(org_id, name)
        existing = {
            (m.idp_group, m.org_id, m.role)
            for org in [None, *(o for o, _ in directory.organizations)]
            for m in self.store.mappings_for_org(org)
            if m.issuer == self.seed_issuer
        }
        for group, org_id, role in directory.group_mappings:
            if (group, org_id, role) not in existing:
                self.store.add_mapping(self.seed_issuer, group, org_id, role, "dev-directory")
        self._seeded = True
