# Spec: Sign-in with the default System account, SSO and password (SI)

**Status:** planned 2026-12-23 (product owner: the Lead). Builds on ADR-028 (access control, sessions), ADR-042 (secrets key),
ADR-043 (prompt owners), ADR-044 (people, default superadmin) and ADR-045 (superadmins). Shared numbers claimed here: **revision
0042** and **ADR-056** (SI1). No coupling-map version. Order, files, rollout and risks: `docs/plan-sign-in.md`.

## How to pick up an item

1. `git switch dev && git pull`, then `python3 scripts/setup_local.py`; or `/next-item`.
2. **Read before building** (the assistant too): the item's section; the decisions, data and API below; *Rules for every
   item*; the item's wave in `docs/plan-sign-in.md`.
3. A question this file does not answer goes to the Lead; the answer is added here in the same pull request.

## What people get

A new installation can be opened at once: the platform brings an account named **System**, who is superadmin, signs in with a
password and adds the real superadmins and organization admins. Everyone else signs in with single sign-on. The scorer and
dataset drafting prompts and agents are there from the start and belong to System.

**There today:** superadmins, org admins and people are added in the app (`access/admin.py`, *Access & roles*); a superadmin at
installation (`lighthouse access bootstrap`, UM-D8), who can only use SSO; one sign-in provider per deployment
(`access/runtime.py`); sessions in `auth_session` (8 hours, 60 minutes idle). **Missing:** a password sign-in, several ways to
sign in at once, any access setting in the Databricks profiles (access control is off there), and the studio's prompts on an
installation from the zip (only `scripts/setup_local.py` registers them).

## Decisions

| # | Decision | Why |
|---|---|---|
| SI-D1 | **The revision creates System, never a password.** Person `System`, address `aiapsystem@example.com`, active, home Platform Team, roles superadmin (platform) and org admin (Platform Team). Without a password nobody can sign in as System. | The repository is public and the revision is in every client zip: a password in it would open every installation, and an applied revision cannot be changed. The org role is needed to own prompts (`sharing.py`, `assign_unowned`). |
| SI-D2 | **Each environment sets the first password as a secret,** `LIGHTHOUSE_SYSTEM_PASSWORD`. `lighthouse access bootstrap` or, if that did not run, the app's start stores it, **only while System has none**; later values are ignored. System must choose a new one at the first sign-in. | Works with notebook 00 and with any deployment tool; the value in the deployment is useless after the first sign-in. |
| SI-D3 | **Passwords are stored as a hash (`hashlib.scrypt`, own salt) sealed with `SecretBox`.** Without `LIGHTHOUSE_SECRETS_KEY` no password can be set or checked, and the bootstrap says so. | On Databricks the access tables can be read by whoever may read the schema, and statements may appear in the query history. No new dependency. |
| SI-D4 | **Only System has a password in this version** (assumed). The table and the service work for any person; the app offers it for nobody else. | Everyone else has SSO; passwords for all need one-time passwords, resets and a policy. A deployment without SSO needs that first: its own item then. |
| SI-D5 | **Wrong password, unknown name and waiting time give the same answer** in about the same time. After 5 wrong tries the account waits 15 minutes; the count is in the database (several processes). | No hint which part was wrong. Somebody can make System wait on purpose; the command of SI1 ends that. |
| SI-D6 | **SSO and password can be offered together.** `platform.identity` stays the main way; the password is offered when System has one. | The person setting up needs System, everyone else SSO, in one deployment. |
| SI-D7 | **Behind a proxy that signs people in (Databricks Apps, a load balancer) that sign-in stays automatic.** A person without a role there, or who signed out, gets the sign-in page with *Continue with single sign-on* and the password form. Signing out sets a marker, so the next request does not sign them in again. | Today a refused person gets an error page, and signing out signs in again at once. |
| SI-D8 | **Remember me** is one box for SSO and password. Unticked: the session ends with the browser, at the latest after 8 hours, 60 minutes idle. Ticked: 7 days, no idle limit. **Superadmins:** never longer than 8 hours and always the idle limit; ticked only survives closing the browser. Checked at every request, so a role given later counts (assumed). | Convenience for people; a superadmin's forgotten laptop opens everything. |
| SI-D9 | **System is for setting up.** The page *Platform roles* tells superadmins to add a personal superadmin and then suspend System. A System **without a password never counts as the last superadmin**. | What is done as System cannot be traced to a person; and an account nobody can use must not allow the last real superadmin to go. |
| SI-D10 | **The default superadmin of UM-D8 stays** (assumed): a personal account through SSO, installed next to System when the environment names one. | The first person to take over from System. |
| SI-D11 | **System owns what ships:** the prompts `studio_scorer_draft`, `studio_dataset_draft` and the Claims Copilot's prompt, and their agents (assumed for the Claims Copilot). Only where there is no owner yet; nothing a person changed is overwritten. | Prompt texts are in MLflow, which a revision cannot write; so this is a step of the installation. |
| SI-D12 | **Shipped prompts are registered, not published.** A person approves them (ADR-009). Until then the studio says which prompt waits. | Nobody approves on another's behalf, the platform neither. |
| SI-D13 | **A name given in Nebula wins over the sign-in provider's** (2026-12-25). The provider's name is used only when the person has none or it is an e-mail address, and only when it is a real name itself. An e-mail address is never stored as a name. | Found on a client's workspace: the provider sent the address, and every new sign-in replaced the name an admin had entered. |

## Data (revision 0042)

- **`principal_credential`** (`{mkt}`): `principal_id` (key), `password_sealed`, `must_change`, `failed_count`, `locked_until`,
  `changed_at`, `changed_by` (`install`, `self`, `command`). Never in the seed pack, exports, logs or an API answer.
- **`auth_session.remembered`** (boolean, empty means no).
- **Rows:** System with the fixed ID `system-account` (not `system`, which the code already writes as the actor of automatic
  steps), its `email_key`, an identity (`urn:lighthouse:password`, `system-account`), its two role
  bindings (source `bootstrap`). Re-runnable. If another person already has the address, nothing is added and the log says so
  with the principal ID. Downgrade removes only what the revision added.

An SSO account with the same address never becomes System: only `invited` people are linked by address (UM-D2).

## API

| Route | Who | Item |
|---|---|---|
| `POST /auth/password/login` `{username, password, remember}` → as `/api/me`, with `must_change_password` | public | SI2 |
| `POST /auth/password/change` `{current, new}` | the signed-in person with a password | SI2 |
| `POST /auth/continue` (proxy sign-in after signing out) | public | SI2 |
| `GET /auth/login?next=&remember=` (SSO; the choice travels in the signed state cookie) | public | SI2 |
| `GET /auth/providers`, `GET /api/bootstrap`: also `password` (offered), `proxy` (main way is a proxy), `refused` (code of a refused proxy sign-in) | public | SI2 |

A session with `must_change_password` reaches only `/api/me`, `/api/bootstrap`, the change route and signing out; every other
`/api` call answers 403 `password_change_required`. Changing the password ends the person's other sessions.

New passwords: 12 to 128 characters, not the user name, not the current one. Notices: `password_sign_in_failed`,
`password_change_required`, `password_rejected`, `password_sign_in_unavailable`.

## Rules for every item

- A password never appears in git, a log, an audit event, an error detail, a command line argument or a test's real value; tests
  make their own. `api/error_details.py` masks the new fields.
- State-changing `/auth/password/*` and `/auth/continue` accept JSON from the app's own origin only (X-75's check).
- Audit: `sign_in` with provider `password`, `password.failed`, `password.set`, by principal ID.
- Checked on Postgres and in offline SQL for Databricks; local stack only until AC12.

# Work items

Sizes: S up to 1 developer day, M 2-3 developer days.

| # | Item | Owner | Size | After |
|---|---|---|---|---|
| SI0 | This spec, the implementation plan and the Work board rows | Lead | S | – |
| SI1 | System account and password service | TL | M | SI0 |
| X-141 | A person's name survives sign-in | SDE3 | S | – |
| SI2 | Several ways to sign in, remembered sessions | TL | M | SI1, X-74, X-75, X-141 |
| SI3 | Sign-in page with SSO, password and remember me | SDE3 | S | SI2 |
| SI4 | Shipped prompts and agents installed, owned by System | SDE3 | S | SI1 |
| SI5 | Access settings for Databricks | Lead | S | SI3, SI4 |

### SI1: System account and password service

**Builds:** revision **0042** and **ADR-056** (this design); `access/passwords.py`: `PasswordHasher` (scrypt n=2^15, r=8, p=1,
parameters kept with the hash, at most two at a time) and `PasswordService` (set first, verify, change, reset, waiting time) on
the access store, SQL and in-memory; `lighthouse access bootstrap` and the app's start set the first password (SI-D2; one
conditional insert, safe with several replicas); `lighthouse access system-password`, which asks for the new password on the
terminal, never as an argument, sets `must_change`, ends the waiting time and System's sessions; the last-superadmin rule of
SI-D9 in `access/admin.py`; `AccessAdmin.bootstrap_superadmin`, which does nothing once any superadmin exists, no longer counts
System (otherwise the revision would switch off SI-D10 at the first sign-in); `setup_local.py` writes a random `LIGHTHOUSE_SYSTEM_PASSWORD` to `.env` when it is empty;
`docs/required-config.md`, runbook, notebooks 00, 02 (revision table) and 08.

**Tests:** no password, no sign-in; first password set once although two processes start together; a changed secret afterwards
changes nothing; no secrets key; wrong key; fifth wrong try and the waiting time across two service instances; unknown name does
the same work; address already taken; an SSO sign-in with System's address becomes another person; the last real superadmin is
protected while System has no password; the personal default superadmin still gets the role at their first sign-in; upgrade and downgrade on Postgres, offline SQL; no password or hash in logs and in the
seed pack.

**Done when:** on a fresh local database the revisions and one command give a System account whose password only the environment
knows, and `PasswordService` accepts it and asks for a new one.

### X-141: a person's name survives sign-in

**Builds:** the rule SI-D13 in one function of `access/signin.py`, used for a known person, an invited one and a new one. Today `sign_in`
writes `identity.display_name or principal.display_name` at every new sign-in, and the providers in `access/providers.py` and `oidc.py`
fall back to the e-mail address when they get no name; they now pass none. Without a name Home greets without one, and
lists and the header show the address as today, as an address. Local personas keep the names of their file. No revision; names already
replaced are corrected once by an admin in *Access & roles*, and the release notes say so.

**Tests:** on the memory and the SQL store and for every provider: a stored name stays after three sign-ins; a stored address is
replaced by a real name and never by another address; an empty name stays empty when the provider has only the address; a changed
address is still recorded; Home with and without a name.

**Done when:** behind a proxy that sends only the address, a person whom an admin named is greeted by that name after signing out and in.

### SI2: several ways to sign in, remembered sessions

**Builds:** the routes above, declared in `permissions.py`; `AccessRuntime` holds the main provider and the password way;
`SignInService` takes `remember` and applies SI-D8 at every request; session cookies without an age when not remembered; proxy
sign-in as in SI-D7: a refused person gets the page's start call answered with `refused` instead of an error, a marker cookie
after signing out, `/auth/continue` clears it; the middleware rule for `must_change_password`; notices in `api/errors.py`;
`openapi.json` and the generated types.

**Tests:** each main provider with and without the password way; a proxy person without a role, then System by password in the
same browser, then signed out, then *Continue*; remember me for a developer and a superadmin, and for someone who becomes
superadmin meanwhile; the idle limit; every other route refused until the password is changed; other sessions end after a change;
a request from another origin refused; access mode off and audit behave as today.

**Done when:** with the local Keycloak a developer signs in with SSO and System with the password in the same deployment, and
signing out behind a proxy stays signed out.

### SI3: sign-in page

**Builds:** in `components/Access.tsx`: *Continue with single sign-on* first, then *User name* and *Password* (show and hide),
*Remember me* with what it means for this deployment, *Sign in*; the page *Choose a new password* after the first sign-in and
*Change password* in the user menu for people who have one; the refused person's message with the other way below it; the hint
of SI-D9 on *Platform roles*; dev personas stay on local profiles. `docs/demo-script.md`.

**Tests:** password managers recognise the fields (`autocomplete`); Enter submits; errors are announced and keep the user name;
only the offered ways are shown; the page a person came from opens afterwards; `npm run a11y`; 1440 px and a narrow window.

**Done when:** a new installation is opened in the browser as System, the password is changed, and System adds a superadmin.

### SI4: shipped prompts and agents installed, owned by System

**Builds:** `lighthouse platform defaults install` with its logic in core (taken out of `setup_local.py`, which then calls it):
registers the shipped prompts that are missing or only have an older shipped version, never over a person's own version; gives
prompts and agents of SI-D11 without an owner to System, through `PromptSharing` and the Agent Registry's own service; prints what it did; notebook 00
step after the migrations, runbook, Copilot guide; the studio's notice names the prompt that waits for approval.

**Tests:** fresh installation; a second run changes nothing; a person's version and a person's ownership stay; an older shipped
version gets the new one, unpublished; prompt names with catalog and schema; System missing (step says to migrate first).

**Done when:** on a fresh installation the Prompt Registry and the Agents page show the shipped entries with owner System, and
the studio works once a person has approved its prompts.

### SI5: access settings for Databricks

**Builds:** in `databricks.yaml` and `databricks-serving.yaml` the `access` section (mode from `LIGHTHOUSE_ACCESS_MODE`, default
`off`) and the identity `databricks_apps`; bundle variables and `lh_env.py` pass the mode; the two secrets come from a secret
scope as app resources, never as plain values; doctor lines (mode, System has a password, a personal superadmin exists, System
still active); the rollout of `docs/plan-sign-in.md` in the runbook and the Copilot guide.

**Tests:** rendered bundle for each mode; no secret value in any rendered file; doctor lines; the default changes nothing for an
installed workspace.

**Done when:** a workspace goes from off to `audit` to `enforce` by configuration alone, as the runbook says; AC12 then tests it
on Databricks.

## Left out

Passwords for other people, forgotten-password e-mails, a second factor for System, and signing in as somebody else.
