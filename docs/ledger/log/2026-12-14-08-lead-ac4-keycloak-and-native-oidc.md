# 2026-12-14 (Lead: AC4 Keycloak and native OIDC)

- AC4 built locally: `OidcProvider` (code + PKCE, signed state cookie, JWKS-verified ID token),
  `/auth/callback`, Keycloak 26.4 in `docker-compose.yml` with a realm generated from the dev personas,
  profile `local-oidc`. Tested: offline suite (fake IdP: state, nonce, audience, issuer, signature,
  expiry, tampered cookie, open redirect) and `pytest -m keycloak` against the local Keycloak (persona
  signs in, group becomes the org role). Not tested: Entra ID / Okta, ALB in front of ECS (AWS).
