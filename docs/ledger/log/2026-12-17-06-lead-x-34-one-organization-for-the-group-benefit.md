# 2026-12-17 (Lead: X-34 one organization for the Group Benefits developer)

- The test person is no longer a viewer in AgenticPlatform; the role goes at the next sign-in (group sync). Tests of a person in several organizations bring their own (`tests/access_people.py`).
- Profile `local-oidc`: an already imported Keycloak realm keeps the old group until it is imported again.
