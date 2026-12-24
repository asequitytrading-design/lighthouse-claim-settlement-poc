# Spec: Access control: organizations, roles, sign-in (AC)

**Status:** built locally AC1-AC11 and AC13 (2026-12-14; AC12 Databricks test pending), proposed 2026-12-14 (product lead: the Lead). Replaces roadmap item **R4** and widens it:
R4 assumed a single organization; this spec adds organizations, superadmins and a sign-in flow that
works with any OIDC provider (SSO). Items, owners and order are under *Work items and owners*, and
their rows are on the Work board in `docs/ledger.md`. Shared numbers claimed here: **ADR-028** (AC1; #38 merged ADR-027 first),
**Alembic revision 0010** (AC2), **coupling map 1.7.0** (AC2) and **1.8.0** (AC3).

**Database (decided 2026-12-20):** Postgres is the platform's relational database, with **pgvector** (embeddings, semantic cache) and **PgQueuer** (background jobs). In the POC phase it runs on **Databricks Lakebase**; once the dev environment is ready it runs on **Amazon RDS for PostgreSQL**, as the target architecture (AWS + Databricks + Kong) says. Locally: `local-postgres`.

**Target deployment (Lead, 2026-12-14):** the **AWS + Databricks + Kong** architecture
(`docs/architecture/lighthouse-architecture-aws-databricks-kong.html`). The platform UI and API run
in containers on **AWS ECS or EKS** behind a load balancer. Platform data, including every access-control
table, lives in **Amazon RDS for PostgreSQL** (`dialect: postgres`, already proven with `local-postgres`).
**Databricks is the engine** (MLflow prompt registry and evaluations, golden datasets, traces, jobs),
and **Kong** is the AI gateway. Sign-in is the app's own OIDC with the enterprise IdP (Entra ID or
Okta), or the load balancer's OIDC. Databricks Apps sign-in stays supported for the Databricks test
run (see *Development and testing*).

## Why

An enterprise (for example a Fortune 500 insurer) runs one Lighthouse platform to govern its agentic
work across several business units: Group Benefits, Individual Disability, Dental and so on. Each
unit needs its own use cases, prompts, datasets, agents, model budgets and reviewers, run by its own
admins. A small platform team (superadmins) runs all of them. Today the app knows *who* pressed a
button (`api/identity.py` returns an e-mail address used for `recorded_by`), but not *what that person may
do* or *for which unit*. Anyone who can reach the app can approve, publish or edit anything.

## Decisions (brainstorm 2026-12-14)

| # | Decision | Chosen | Not chosen, and why |
|---|---|---|---|
| AC-D1 | Tenancy | **One deployment = one enterprise with many organizations** (business units). Superadmins are the platform team. | A multi-company SaaS tier (tenant above org) adds a level that no client needs today. Keep `organization` free of enterprise-wide assumptions so a tenant level can be added later. |
| AC-D2 | Isolation between orgs | **Row level:** every org-owned record carries `org_id`; every named query filters by the caller's orgs. | Schemas or catalogs per org (physical separation, UC grants per org) are recorded in ADR-028 as the enterprise option. They are heavier to set up per org and not needed for the POC. |
| AC-D3 | Superadmin powers | **Replaced by ADR-045 (2026-12-19): the superadmin may do everything**, past separation of duties and sharing; audited with rule `override`. Before: **Manage only, audited:** organizations, members, role bindings, group mappings and platform settings in every org. **No approvals**: approving or publishing needs the org's **reviewer or org admin** role, and separation of duties applies to everyone. | Full "god mode" would break the governance story: an approval must be traceable to an accountable person in the org. |
| AC-D3a | Who approves within an org | **Org admins and reviewers** may approve, reject and publish within their own org (Lead, 2026-12-14), never their own work. | Reviewers only would leave small orgs without an approver when the admin is the only senior person. |
| AC-D11 | One person builds and approves (Lead, 2026-12-14, after the local check; ADR-029) | **Developers approve, reject and publish** in their org. **Self-approval is an organization setting** `self_approval: allowed \| blocked` (default `allowed`; org admins and superadmins change it, audited). When an author approves their own version it is recorded (`self_approved` on the decision, badge on Review & Publish, audit row); the evidence gate (an evaluation run) applies either way. With `blocked`, rule 2 applies as before. Reviewers keep the role for people who review without building. | A fixed two-person rule slows experiments when the developer is the only person on the use case; an implicit developer → reviewer grant in code would be a hidden rule (roles stay in `roles.yaml`, AC-D5). |
| AC-D9 | Default organization | **Platform Team** (`org_id`/`slug` `agenticplatform`): revision 0010 maps everything that exists today to it (use cases, agents, prompts, datasets, runs, decisions, usage). | A neutral `default` name would read as a placeholder in the UI. |
| AC-D10 | Hosting | **AWS ECS or EKS** for the app (stateless containers; sessions in RDS for PostgreSQL, not in memory), Databricks as the engine, Kong as the gateway | Databricks Apps hosting is kept only as a test target. |
| AC-D4 | Proving sign-in locally | **Dev login + Keycloak:** a persona picker with seeded synthetic users for quick local work (local profiles only), plus Keycloak in `docker-compose.yml` to prove real OIDC end to end (Authorization Code + PKCE, groups claim). | Dev login alone would leave real OIDC untested until the client's IdP. Keycloak alone would slow every local session. |
| AC-D5 | Where roles are defined | **Roles and their permissions in config** (`config/access/roles.yaml`, changed by pull request, like the model catalog). **Bindings in tables** (who has which role where), changed in the app and audited. | Roles in tables would let anyone with admin rights redefine what "reviewer" means, with no review. |
| AC-D6 | Policy engine | **A small in-house engine behind a `PolicyEngine` port** (RBAC + fixed rules). | OPA, Cedar or Casbin can replace it behind the same port when the client standardizes on one. Not needed for the POC. |
| AC-D7 | Identity key | Users are keyed on **(issuer, subject)** from the IdP. E-mail is an attribute. | E-mail changes (marriage, domain moves) and can be reused, so it is not a safe key. |
| AC-D8 | Rollout | `access.mode: off \| audit \| enforce` in the profile. `audit` evaluates every check and logs what would be denied, without blocking. | A big-bang switch-on would break the demo flows. |

## Concepts

```
Platform (one enterprise deployment)
 ├─ superadmins, auditors                  ← platform-scope role bindings
 └─ Organization (business unit)            ← org-scope role bindings, IdP group mappings, model budget
     └─ Resources: use case, prompt, dataset, scorer, agent, eval run, conversation, model route
          └─ owner (a principal)            ← optional resource-scope bindings (shared with)
```

- **Principal:** a *user* (a person signed in through the IdP) or a *service principal* (an agent,
  job or CI pipeline with its own identity). IdP **groups** are not principals. They grant roles
  through `idp_group_mapping`.
- **Role:** a named bundle of permissions with a scope (`platform` or `org`). Defined in config.
- **Permission:** `<resource>.<action>`, for example `prompt.version.approve`, `dataset.record.edit`,
  `agent.invoke`, `org.member.manage`, `error.details.view`.
- **Role binding:** principal (or IdP group, through a mapping) × role × scope (platform, an org,
  or one resource) × optional expiry.
- **Active org:** a user who belongs to several orgs picks one (org switcher). Every request runs
  in exactly one org, except superadmin and auditor views across all orgs, which say so on the page.

## Roles (initial `config/access/roles.yaml`)

| Permission (group) | Superadmin | Auditor | Org admin | Developer | Reviewer | Viewer |
|---|---|---|---|---|---|---|
| Create, suspend and rename organizations | ✓ | – | – | – | – | – |
| Manage org members, role bindings, IdP group mappings | ✓ (all orgs) | – | ✓ (own org) | – | – | – |
| Org settings: model routes allowed, budget, defaults | ✓ | – | ✓ | – | – | – |
| Create and edit use cases, prompts, datasets, scorers, agents | – | – | ✓ | ✓ (own + shared with) | – | – |
| Edit golden set (dataset records) | – | – | ✓ | ✓ (own + shared with) | – | – |
| Retire prompt versions nothing relies on (`prompt.version.retire`), or a whole prompt no live agent, configuration or the app uses (`prompt.retire`); nothing deleted, retired is final (ADR-037) | – | – | ✓ | ✓ (own + shared with) | – | – |
| Retire a use case nothing relies on any more (`usecase.retire`): no agent, prompt or evaluation of it left; nothing deleted (ADR-037) | – | – | ✓ | ✓ (own + shared with) | – | – |
| Add and edit models and prices (`model.catalog.edit`, ADR-041; organization admins: only those of Platform Team) | ✓ | – | ✓ | – | – | – |
| Configure the connection to the AI gateway (`gateway.connection.manage`, ADR-042; organization admins: only those of Platform Team) | ✓ | – | ✓ | – | – | – |
| Propose and edit entries of the model register, and assess models (`model.register.propose`, `model.assess`, MM8; organization admins: only those of Platform Team; the role `model_council` too) | ✓ | – | ✓ | – | – | – |
| Decide on register entries and set the assessment parameters (`model.register.decide`, `model.parameter.manage`; only the role `model_council` in Platform Team, granted by superadmins) | ✓ | – | – | – | – | – |
| Run evaluations, playground, chat with agents | – | – | ✓ | ✓ | ✓ | – |
| Approve, reject or publish a prompt version (`@champion`) | – | – | ✓ (own org) | ✓ (AC13) | ✓ | – |
| Approve or publish **own** version | – | – | only where the org's `self_approval` is `allowed` (default; recorded as self-approved) | same | same | – |
| Set the org's self-approval (`org.settings.manage`) | ✓ | – | ✓ | – | – | – |
| Choose the model behind a gateway alias (`gateway.model.manage`, AG4) | ✓ | – | – | – | – | – |
| Stop and resume an agent's model calls (`org.settings.manage`, AG7) | ✓ | – | ✓ | – | – | – |
| See every prompt of the organization (`prompt.view.all`, ADR-043); everybody else sees the prompts they own and the shared ones | ✓ | ✓ (all orgs) | ✓ | – | ✓ | – |
| Share a prompt (`prompt.share`): inside as Can view or Can edit, outside as Can view only | ✓ | – | ✓ | ✓ (own) | – | – |
| Give a prompt another owner (`prompt.owner.assign`) | ✓ | – | ✓ | – | – | – |
| View runs, traces, dashboards, registry | ✓ | ✓ (all orgs) | ✓ | ✓ | ✓ | ✓ |
| View error details (log lines and actual error, ADR-023) | ✓ | – | ✓ | – | – | – |
| View the access audit | ✓ | ✓ | ✓ (own org) | – | – | – |

Superadmins hold every permission (ADR-045, replacing AC-D3). The viewer is read-only: view permissions only (a test checks it). Org admins approve within their own org (AC-D3a). A platform-team member who also builds
in an org holds an org role there as well, and each binding is audited separately.

## Rules the engine enforces (not configurable)

1. **Deny by default.** A route or CLI command without a declared permission fails a test (AC5).
2. **Separation of duties:** in an organization whose `self_approval` is `blocked`, the principal who
   created a prompt version, or last changed the dataset version an eval run used, cannot approve or
   publish that version. This holds for everyone, superadmins included. With `allowed` (the default,
   AC-D11) the author may, and the decision is recorded as self-approved.
3. **Last admin:** an org always keeps at least one org admin. The platform always keeps at least one
   superadmin.
4. **No self-elevation:** nobody grants a role they do not hold, and nobody changes their own bindings.
5. **Suspended org or disabled principal:** every check fails, existing sessions are revoked, and
   records are kept.
6. **Expiry:** a binding past `expires_at` no longer counts. Expiry exists for temporary access
   (access requests are a later item).
7. **Audit:** every grant, revoke, org change, superadmin action, sign-in, sign-out and denied
   privileged action is written to `access_audit`. Audit rows never hold prompt or response text.

## Sign-in flow (the groundwork for SSO)

```
Browser ──► /auth/login ──► IdentityProvider (dev | databricks_apps | oidc_header | oidc)
                              │ verified claims: issuer, subject, email, name, groups
                              ▼
                       SignInService
                         1. find or create principal by (issuer, subject)   (JIT provisioning)
                         2. refresh e-mail, name, last_sign_in_at
                         3. sync group-derived bindings from idp_group_mapping (source=idp_group)
                         4. refuse if disabled / no org and not superadmin   (catalogued notice)
                         5. pick active org (Platform Team if a member, else the first; switchable)
                         6. issue session (server-side row + signed HttpOnly cookie), audit
                              ▼
                       GET /api/me → principal, orgs, active org, roles, effective permissions
```

**Providers** (`platform.identity` in the profile; the `IdentityResolver` port now returns a
`Principal`, not a string):

| Provider | Where | How the user is verified | Groups from |
|---|---|---|---|
| `oidc` (**primary on AWS**) | the app itself on ECS/EKS (Keycloak locally; Entra ID or Okta at the client) | Authorization Code + PKCE, `state` + `nonce`, ID token validated against the issuer's JWKS | `groups_claim` (default `groups`) |
| `oidc_header` (AWS option) | ALB OIDC authentication in front of ECS/EKS, or oauth2-proxy as an EKS sidecar | the proxy's signed JWT (`x-amzn-oidc-data`) **verified** (key by `kid`, `iss`, `exp`, `alg`, and `signer` equal to `access.alb_arn`, X-74); plain headers only with `access.trust_unsigned_headers: true` | JWT claim or `X-Auth-Request-Groups` |
| `dev` | local profiles only (refused on any non-local profile and for requests not from this computer) | persona picker over `config/access/dev_personas.yaml` | the persona's groups, mapped by the file's `group_mappings` (written to `idp_group_mapping`, so group sync runs as with a real IdP) |
| `databricks_apps` | Databricks Apps (test target only) | the Apps front door (workspace SSO, Entra ID); forwarded headers | workspace SCIM `Me` with the forwarded user token when *user authorization* is on; otherwise app-managed bindings only |
| `none` | tests and scripts | – | – (access mode must be `off`) |

OIDC settings live in `config/workspace.yaml` (issuer, client ID, redirect URI, groups claim). The
client secret is a secret reference, never a value. Moving from Keycloak to Entra ID or Okta changes
only that file. Known Entra detail: users in more than 200 groups get a groups "overage" claim instead
of the list. Then use **app roles** or a Graph lookup (later item; noted in the runbook).

**Built in AC3:** `access/providers.py` (providers return a `VerifiedIdentity`; the sign-in service makes the
`Principal`), `access/signin.py`, `access/runtime.py` (store, authorizer, provider from the profile;
dev sign-in on a profile without a platform store uses `access/memory_store.py`), `api/auth.py`
(middleware, `/auth/providers`, `/auth/dev/login`, `/auth/login` (AC4), `/auth/logout`, `/api/me`,
`/api/me/org`) and the catalogued notices `not_signed_in`, `identity_rejected`, `sign_in_refused`,
`no_org_access`, `separation_of_duties`, `action_not_permitted`, `role_change_refused`. Header
providers sign in only when `access.mode` is not `off`; a refused sign-in blocks `/api` only in
`enforce` (audit never blocks). Profile `local-postgres` runs `identity: dev` with `access.mode: audit`.

**Built in AC4:** `access/oidc.py` (`OidcProvider`: discovery, Authorization Code + PKCE S256, `state`
and `nonce` in a 10-minute HMAC-signed cookie keyed by `LIGHTHOUSE_SESSION_SECRET` so any replica can
finish a sign-in, ID token verified against the JWKS for signature, issuer, audience, expiry and nonce,
return path limited to this app), `/auth/callback` (a failure redirects to `/signin?error=<code>&reference=`),
Keycloak in `docker-compose.yml` with realm `keycloak/lighthouse-realm.json` generated from the personas
file (`python -m lighthouse_poc.access.keycloak_realm`), profile `local-oidc`
(`access.seed_group_mappings` writes the personas' group mappings for the Keycloak issuer; local only),
and the e2e test `pytest -m keycloak` (`LIGHTHOUSE_TEST_KEYCLOAK=1`).

**Built in AC5:** `api/permissions.py` (`ROUTES`: every (method, route) declares a permission, a
resource kind or public; a test walks the app's routes both ways, so an undeclared route fails the
build and is refused at run time), the guard in `api/auth.py` (matches the route, builds the resource:
the prompt, dataset or use case named in the path with its org and owner from `org_resource`, else the
active org; asks the authorizer), `api/org_scope.py` (with `enforce`, lists of prompts, review queue,
playground prompts, datasets, use cases and evaluation runs show only the active org's items, the run
filter applied before paging; creating a prompt or dataset assigns it to the active org with the creator
as owner, also in `audit`). The signed-in principal is the recorded user. Audit mode never blocks or
filters. Still open: SQL-level `org_id` predicates on usage and dashboard queries (AC9), conversation
ownership (AC10), separation of duties on the version author (AC8). Local profiles stay in `audit` until
the UI signs in (AC6).

**Built in AC8:** `access/sod.py`. A version's author is the registry tag `lighthouse_author_principal`
(set from the signed-in principal when the app registers or creates a version); the decision and publish
routes check `prompt.version.approve` / `.reject` / `.publish` on a `prompt_version` resource carrying
that author, so the author is refused (`separation_of_duties` notice) and an org admin or reviewer of
the prompt's org approves anyone else's version; rejecting one's own version is allowed. The release
decision records `org_id`, `author_principal_id` and `reviewer_principal_id` (`ApprovalRecord`,
`ReleaseDecisionRow`). `lighthouse promote` runs the same check when `access.mode` is not `off`, as the
principal named by `LIGHTHOUSE_USER` (`access/cli.py`; the person must have signed in to the app once).
Versions registered before AC8 (no author tag) have no author to refuse; the dataset-editor part of rule
2 waits for dataset authorship on `eval_dataset_change` (later item).

**Built in AC9:** every model call carries an org: `UsageContext.org_id` (default Platform Team) is the
request tag `lh_org`; a signed-in request charges its calls to the active org and records the principal
(`usage.org_scope`, set by the access middleware); `model_invocation.org_id` / `principal_id`;
`gateway_usage.org_id` from the tag; Kong receives `X-Lighthouse-Org`. Usage summary, recent calls and the
dashboard take `org_id` (named query `org_events`: calls recorded without an org belong to Platform Team);
with `enforce` an org member sees only the active org, platform roles see all or choose one. The overview
returns `chargeback` (calls, tokens, cost per org and month; `org_chargeback`). The org filter control in
the UI comes with AC6.

**Built in AC6:** the UI signs in. With `enforce` and nobody signed in, the app opens on *Sign in to
Lighthouse* (`/signin`: test persons for identity `dev`, *Sign in with single sign-on* for `oidc`;
`?error=&reference=` from the SSO callback shown as a notice). The account menu (top right of the fixed header since X-13)
shows the person, their roles and the active organization, switches organization and signs out. Every
change the UI sends carries the `lh_csrf` value in `X-Lighthouse-CSRF`. `useAccess().can(permission)`
hides what a role cannot do (Create prompt, New version, Run evaluation, Approve / Reject); the API
enforces the same rules. *Admin → Access & roles* (members with **Add member** / **Revoke**,
identity-provider group mappings, the org's access audit) and *Admin → Organizations* (create, suspend,
reactivate) replace the preview, backed by `/api/access/*` (`api/access_admin.py`, feature `access`),
every list paginated. In audit mode nothing is hidden. The built UI's static files (`/assets`) are
public, so the sign-in page loads before anyone has signed in.

**Built in AC7:** every catalogued failure keeps its details under the notice's reference, in memory
only (500 entries, 24 hours, per app instance; `api/error_details.py`): the error and each cause
(type and message), the last 40 traceback lines and up to 50 log lines of the same request, with
tokens, passwords, connection-string secrets and e-mail addresses masked. A person holding
`error.details.view` for the organization the request ran in (org admins; superadmins for every one)
sees **View details** on the notice and opens them through `GET /api/errors/{reference}`. The policy
decides even in audit mode, so details never reach anyone else; unknown, expired and other-org
references all answer 404. With access control off nothing is served and the server log stays the
only place. Nothing is written to a table.

**Built in AC10:** agents belong to one organization (`agent.org_id`, unassigned = Platform Team):
with `enforce` the Agents page lists the active org's agents and calling another org's agent answers
"agent unavailable". Conversations carry `principal_id` and `org_id` (both session stores; older
conversations have no owner and stay with Platform Team); enforced, a person lists, opens, continues
and deletes only their own (someone else's answers "not found"). Audit records owners and hides nothing.
Service principals for jobs and CI: `AccessAdmin.create_service_principal` (org admin or superadmin of the
org; one org role, never more than the creator holds; audited), used by the CLI through
`LIGHTHOUSE_PRINCIPAL_ID`. Agent tools work on the shared synthetic claims data, so there is no per-org
tool data to refuse yet; the tool context carries the org through usage attribution (AC9).

**Sessions:** a server-side `auth_session` row (so sign-out, disabling a user and suspending an org
take effect at once) with an opaque ID in a cookie marked `HttpOnly`, `Secure` and `SameSite=Lax`.
Limits: 8 h absolute and 1 h idle (profile settings). The ID rotates at sign-in. Requests that change
state also need the `X-Lighthouse-CSRF` header (double submit). Tokens and cookies are never logged.

**CLI:** `lighthouse` resolves its principal from the profile: the dev persona or
`LIGHTHOUSE_USER` locally, the token's current user on Databricks. It runs the same `authorize`
checks against the platform store when `access.mode` is not `off`. `lighthouse promote --reviewer` is
checked against the signed-in principal (AC8).

## Data model (revision 0010, Databricks SQL subset, translated per dialect)

New tables in `{mkt}` (Amazon RDS for PostgreSQL in the target; the same revision also runs on Delta for the
Databricks test run):

| Table | Key columns |
|---|---|
| `organization` | `org_id` PK, `slug` (unique), `name`, `status` (`active`/`suspended`), `created_at`, `created_by` |
| `principal` | `principal_id` PK, `kind` (`user`/`service`), `email`, `display_name`, `status` (`active`/`disabled`), `home_org_id` (services), `owner_principal_id` (services), `created_at`, `last_sign_in_at` |
| `principal_identity` | (`issuer`, `subject`) PK, `principal_id`, `provider`, `first_seen_at`, `last_seen_at` |
| `role_binding` | `binding_id` PK, `principal_id`, `role`, `scope_type` (`platform`/`org`/`resource`), `scope_id`, `source` (`manual`/`idp_group`/`bootstrap`), `granted_by`, `granted_at`, `expires_at`, `revoked_at`, `revoked_by` |
| `idp_group_mapping` | `mapping_id` PK, `issuer`, `idp_group`, `org_id` (NULL = platform scope), `role`, `created_by`, `created_at` |
| `org_resource` | (`resource_type`, `resource_name`) PK, `org_id`, `owner_principal_id`, `created_at`: assigns resources that live outside our tables (MLflow prompts, UC datasets, scorers) to orgs |
| `auth_session` | `session_hash` PK, `principal_id`, `active_org_id`, `provider`, `issued_at`, `last_seen_at`, `expires_at`, `revoked_at` |
| `resource_share` | `share_id` PK, resource, `org_id`, `grantee_type` (`person`/`org`), `grantee_id`, `access` (`view`/`edit`), `outside`, who and when shared and revoked: who a prompt is shared with (ADR-043, 0033) |
| `access_audit` | `event_id` PK, `occurred_at`, `actor_principal_id`, `action`, `org_id`, `target_type`, `target_id`, `outcome` (`allow`/`deny`/`would_deny`), `reason`, `request_id` |

New `org_id` column on `use_case`, `agent`, `agent_version`, `release_decision`,
`eval_dataset_change`, `eval_run`, `model_invocation` and `gateway_usage` (as built in AC2; NULL =
Platform Team for rows written before AC5 stamps the active org). Also `owner_principal_id` on
`use_case` and `agent`, `author_principal_id` and `reviewer_principal_id` on `release_decision`,
`started_by` on `eval_run` and `principal_id` on `model_invocation`. Snapshots and case results follow
their change or run. Per-org `app_config` overrides are a later item (its key is app + setting).
Conversations in the session store get `org_id` and `principal_id` in AC10.

**Data migration in the same revision:** create org **Platform Team** (`agenticplatform`). Every
existing row and every existing prompt or dataset (as `org_resource` rows) goes to it. The current `recorded_by` values stay as text.
Bootstrap superadmins come from `config/workspace.yaml` → `access.bootstrap_superadmins` (issuer +
subject or e-mail, placeholders in the repository) at first sign-in, with `source=bootstrap`.

**Seed pack (as built in AC2):** `SeedTable` entries for `organization`, `idp_group_mapping` and
`org_resource`. People are **never seeded** (`principal`, `principal_identity`, `role_binding`),
nor are `auth_session` and `access_audit`: demo personas come from the dev login (AC3) and the
Keycloak realm (AC4). `issuer` and the principal-id columns are in `PERSON_FIELDS` (an Entra issuer
carries the tenant ID), so the hand-over zip replaces them. Rows from a pack exported before 0010 are
imported into Platform Team.


**Revision 0011 (AC13, ADR-029):** `organization.self_approval` (`allowed` | `blocked`), existing rows
filled with `allowed`.

## Architecture (where the code goes)

```
src/lighthouse_poc/access/
  model.py        Principal, Role, Permission, Scope, Binding, Decision (frozen dataclasses)
  catalog.py      RoleCatalog: loads and validates config/access/roles.yaml
  policy.py       PolicyEngine port + RbacPolicyEngine (deny by default, SoD, last admin, expiry)
  authorizer.py   Authorizer.check(principal, permission, resource) → Decision; audit-mode logging
  store.py        AccessStore port; SQL through platform/queries.py + dialect (no inline SQL)
  signin.py       SignInService (provisioning, group sync, sessions)
  providers/      dev.py, databricks_apps.py, oidc_header.py (JWT verification), oidc.py (authlib)
  audit.py        AccessAuditWriter
  errors.py       typed exceptions: NotSignedIn, NoOrgAccess, PermissionDenied, SeparationOfDuties, …
src/lighthouse_poc/api/
  auth.py         /auth/login, /auth/callback, /auth/logout, /api/me, /api/me/org
  access_api.py   /api/orgs, /api/orgs/{id}/members|bindings|group-mappings, /api/access/audit
  deps.py         require(permission, resource=…) FastAPI dependency; current_principal; active_org
```

- `api/identity.py` becomes the provider registry (port 12). `as_callable` stays as a shim until every
  caller takes a `Principal`.
- **Enforcement point:** each route declares `Depends(require("prompt.version.approve", …))`. A test
  walks the FastAPI route table and fails on any route (except `/auth/*` and health) without a
  declared permission.
- **Org filtering:** each named query over org-owned tables takes `:org_ids`. A test walks
  `platform/queries.py` and fails on such a query without that parameter. Cross-org isolation tests
  call every list endpoint as an org A user and assert that no org B rows come back.
- **Usage tags (ADR-013/015):** the usage tracker adds `org_id` (and the principal ID, never the
  e-mail) to request tags. Kong gets an `x-lighthouse-org` header, so a consumer group per org can carry
  rate limits and budgets. `gateway_usage.org_id` feeds a per-org cost view (chargeback).
- **Agents:** registry entries are org-scoped. `agent.invoke` is checked. An agent acts *for the calling
  user*: tools receive the principal and org and refuse other orgs' data. Scheduled or CI runs use a
  service principal of the org. On-behalf-of credentials toward Unity Catalog are a later item.
- **UI:** a sign-in page (dev persona picker or an *SSO sign-in* button), a user menu with an org
  switcher, and a `useAccess()` hook that hides or disables buttons from `/api/me` (the server still
  enforces). Admin pages: *Access & roles* (members, bindings, group mappings, audit; paginated,
  ADR-022), *Organizations* (superadmin). New catalogued notices (ADR-023): not signed in, no access to
  this org, action not permitted (names the org admin), separation of duties ("you created this
  version; another reviewer must approve it").

## Portability (ADR-021)

Port 12 *Identity* moves from "partial" to "exists": providers `dev`, `databricks_apps`,
`oidc_header` and `oidc`. On AWS, the ALB OIDC or Cognito route uses `oidc_header`. RDS for PostgreSQL
holds the tables in the target. UC grants per org (AC-D2 enterprise option) stay in `platform/app_grants.py` as a
mapping, not a dependency. The coupling map is bumped by AC2 (tables) and AC3 (identity providers).

## Development and testing (Lead, 2026-12-14)

- **Local only while building:** every item is developed, implemented and tested on the local stack
  (Keycloak, `local-postgres` as the stand-in for RDS, local MLflow, Kong, Ollama). **No Databricks
  calls, deploys, migrations or app starts** during AC1-AC11, and no item's done-when needs Databricks.
- **One Databricks test at the end:** once the complete package is merged (all AC items), it is tested
  once as a Databricks App (`databricks_apps` provider, revision 0010 on the workspace) under item
  **AC12**, with the Lead's OK, and stopped afterwards (`python scripts/demo_env.py down`). An
  ECS/EKS deployment is a later item.

## Work items and owners

Owners are roles. Sizes: S ≤ 1 day, M 2-3 days, L 4-5 days.

| # | Item | Owner | Size | After | Done when |
|---|---|---|---|---|---|
| **Phase 0** |||||
| AC0 | This spec and the Work board rows | Lead | S | – | merged into `dev` |
| **Phase 1: foundation** |||||
| AC1 | `access/` core: model, `RoleCatalog` + `config/access/roles.yaml`, `PolicyEngine` port + RBAC engine (rules 1-7), `Authorizer` with `access.mode`; ADR-028 | Lead | M | AC0 | table-driven tests cover every cell of the role matrix and every rule; no I/O in the engine |
| AC2 | Revision 0010 (tables, `org_id` columns, data migration into the Platform Team org), named queries + dialect, `AccessStore`, seed pack entries + `PERSON_FIELDS`, notebook 02 row, runbook upgrade steps, coupling map 1.5.0 | SDE3 | L | AC1 (interfaces) | offline-SQL test; `tests/test_postgres_platform.py` green at 0010; seed export/import round-trips; zip scan passes |
| AC3 | Sign-in: providers return `Principal` (`dev`, `oidc_header` with ALB JWT verification, `databricks_apps` for the test run), `SignInService` (JIT, group sync, sessions, CSRF), `/auth/*`, `/api/me`, notices; coupling map 1.6.0 | TL | L | AC1, AC2 | a persona signs in locally; a spoofed header is refused when the JWT is missing or invalid; disabling a user ends their session |
| AC4 | Keycloak in `docker-compose.yml` (realm export: Platform Team + one more org, synthetic personas, groups), native `oidc` provider (code + PKCE, JWKS; the primary provider on AWS), `local-oidc` profile | TL | M | AC3 | sign-in through Keycloak; groups become org roles; an e2e test runs under a `keycloak` marker |
| **Phase 2: enforcement** |||||
| AC5 | `require()` on every route + permission map, org filter on every named query, route and query coverage tests, cross-org isolation tests, audit mode → enforce | SDE3 | L | AC2, AC3 | 100 % of routes declare a permission; isolation tests pass; demo flows pass in `enforce` with the demo personas |
| AC6 | UI: sign-in page, user menu + org switcher, `useAccess()` gating, *Access & roles* page (members, bindings, group mappings, audit) and *Organizations* page replace the ComingSoon preview; demo scripts updated | Lead | L | AC3, AC5 (API) | `npm run build`; every list paginated; no "demo/POC" wording; both demo scripts updated |
| AC7 | Admin error details (ADR-023): *View details* on notices for `error.details.view` (log lines and actual error by reference) | Lead | S | AC5, AC6 | non-admins never receive the details (API test) |
| AC8 | Separation of duties end to end: version author recorded at creation; review, approve and publish (reviewer or org admin of the org) in API and CLI checked against the principal; CLI principal resolution | SDE3 | M | AC5 | self-approval refused in API and CLI with the catalogued notice; an org admin can approve another person's version; release decision records author and reviewer principal IDs |
| **Phase 3: platform reach** |||||
| AC9 | Org attribution: tracker tags `org_id`, Kong `x-lighthouse-org`, `gateway_usage.org_id`, per-org filter on Observability, chargeback view | TL | M | AC2 | every tracked call carries an org; dashboard filters by org |
| AC10 | Agents and service principals: org-scoped Agent Registry, `agent.invoke`, conversations carry principal + org, tools refuse other orgs, service principal for jobs and CI | TL | M | AC5 | a user of org A cannot open or call an org B agent or its conversations |
| AC11 | Docs and rules: CLAUDE.md access rules, `docs/metrics.md` KPIs, runbook (Entra app registration, groups claim, overage; ALB OIDC on ECS/EKS), architecture "Still to agree" row closed, ledger R4 → done | Lead | S | AC6-AC10 | docs match the code |
| **Phase 4: package test** |||||
| AC13 | Developers approve; `organization.self_approval` (revision 0011, ADR-029) checked by the engine in API and CLI, set on the Organizations / Access & roles pages; self-approved decisions recorded and badged; "Waiting for your review" first on Home and a count on Review queue | Lead | M | AC8 | an author approves their own version where allowed and is refused where blocked (API and CLI tests); a viewer still changes nothing |
| AC12 | Test the complete package once as a Databricks App: revision 0010 on the workspace, sign-in through the workspace, the demo flows per persona, then stop everything | Lead + all | S | AC1-AC11 | findings recorded in the ledger and fixed; nothing left running |

**Later (not planned yet):** SCIM provisioning endpoint (deprovisioning without sign-in), on-behalf-of
credentials toward Unity Catalog, schema or catalog per org (AC-D2 option), access requests with
approval and expiry, Entra group overage through Graph, an external PDP (OPA or Cedar) behind
`PolicyEngine`, attribute-based rules (data classification), and a tenant level above org (AC-D1).

## KPIs (added to `docs/metrics.md` by the items that build them)

- **Authorization coverage:** routes and CLI commands with a declared permission ÷ total (target 100 %; AC5 test).
- **Cross-org leaks:** isolation-test failures (target 0).
- **Self-approvals recorded:** release decisions where reviewer = author (allowed orgs: reported, not a target; blocked orgs: target 0; AC8, AC13).
- **Audit completeness:** privileged actions with an `access_audit` row ÷ privileged actions (target 100 %).
- **Sign-in latency:** p95 of `/auth/callback` excluding the IdP round trip (target < 500 ms).
- **Time to onboard an org:** minutes from "create org" to its first developer signed in with the
  right role (target < 10, no code change).
- **Would-deny rate in audit mode:** denied checks ÷ checks before switching to `enforce` (target: explained, then 0 for demo flows).

## Testing

Unit tests for the engine, catalog and providers (JWT fixtures with a local key, offline). Platform
SQL on local Postgres (`LIGHTHOUSE_TEST_PG_URL`). API tests per role with `TestClient` and dev
personas. Keycloak e2e under a pytest marker (skipped when Keycloak is not running). Security tests:
spoofed identity headers, a missing CSRF header, expired and revoked sessions, a disabled user, a
suspended org, a superadmin trying to approve, and removing the last admin.
