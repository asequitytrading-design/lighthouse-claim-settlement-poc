"""The local Keycloak realm, generated from config/access/dev_personas.yaml (item AC4).

    python -m lighthouse_poc.access.keycloak_realm > keycloak/lighthouse-realm.json

The realm carries the same synthetic personas and groups as the dev sign-in, so both paths lead to
the same roles. Passwords and the client secret are local-only defaults (like the demo Postgres
password); the realm is never used outside the local stack. A test keeps the committed file in step.
"""

from __future__ import annotations

import json
import sys

from .providers import DevDirectory

REALM = "lighthouse"
CLIENT_ID = "lighthouse-app"
LOCAL_SECRET = "lighthouse-local-only"
REDIRECTS = [
    "http://localhost:8787/auth/callback",
    "http://127.0.0.1:8787/auth/callback",
    "http://localhost:5173/auth/callback",
]


def build_realm(directory: DevDirectory | None = None) -> dict:
    directory = directory or DevDirectory.load()
    groups = sorted({g for g, _, _ in directory.group_mappings} | {g for p in directory.personas for g in p.groups})
    users = []
    for p in directory.personas:
        first, _, last = p.name.partition(" ")
        users.append(
            {
                "username": p.key,
                "email": p.email,
                "emailVerified": True,
                "enabled": True,
                "firstName": first,
                "lastName": last or first,
                "credentials": [{"type": "password", "value": LOCAL_SECRET, "temporary": False}],
                "groups": [f"/{g}" for g in p.groups],
            }
        )
    return {
        "realm": REALM,
        "enabled": True,
        "displayName": "Lighthouse (local)",
        "sslRequired": "none",
        "registrationAllowed": False,
        "loginWithEmailAllowed": True,
        "accessTokenLifespan": 300,
        "ssoSessionIdleTimeout": 3600,
        "ssoSessionMaxLifespan": 28800,
        "groups": [{"name": g, "path": f"/{g}"} for g in groups],
        "users": users,
        "clients": [
            {
                "clientId": CLIENT_ID,
                "name": "Lighthouse app",
                "enabled": True,
                "protocol": "openid-connect",
                "publicClient": False,
                "clientAuthenticatorType": "client-secret",
                "secret": LOCAL_SECRET,
                "standardFlowEnabled": True,
                "directAccessGrantsEnabled": False,
                "implicitFlowEnabled": False,
                "serviceAccountsEnabled": False,
                "redirectUris": REDIRECTS,
                "webOrigins": ["http://localhost:8787", "http://localhost:5173"],
                "attributes": {"pkce.code.challenge.method": "S256", "post.logout.redirect.uris": "+"},
                "protocolMappers": [
                    {
                        "name": "groups",
                        "protocol": "openid-connect",
                        "protocolMapper": "oidc-group-membership-mapper",
                        "consentRequired": False,
                        "config": {
                            "full.path": "false",
                            "claim.name": "groups",
                            "id.token.claim": "true",
                            "access.token.claim": "false",
                            "userinfo.token.claim": "true",
                        },
                    }
                ],
            }
        ],
    }


def render(directory: DevDirectory | None = None) -> str:
    return json.dumps(build_realm(directory), indent=2) + "\n"


if __name__ == "__main__":
    sys.stdout.write(render())
