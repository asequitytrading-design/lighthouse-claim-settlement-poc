# Spec: Users and organizations: add, edit, suspend, bulk onboarding (UM)

**Status:** planned 2026-12-18 (product owner: the Lead); **UM1 done** (TL, revision 0034, #149); **UM2 built locally 2026-12-18** (SDE3, revision 0035, ADR-044; #153); **UM3 built locally 2026-12-18** (TL, no revision; #157); **UM4 done** (SDE3, no revision; #160); the plan is complete. Builds on access control (`docs/spec-access-control.md`,
ADR-028) and the icon-and-confirm rule (X-46). Items, owners and order are under *Work items*; their rows are on
the Work board in `docs/ledger.md`. Shared numbers claimed here: **revision 0034** (UM1), **revision 0035** and
**ADR-044** (UM2). No coupling-map version: every change stays in our own access tables and named queries.

## How to pick up an item (for the TL, the SDE3 and their assistant)

1. `git switch dev && git pull`, then `python3 scripts/setup_local.py`. Read your row on the Work board and the
   newest Progress log entries; `gh pr list --base dev` for open work.
2. Tell your assistant: *"Implement UM<n> from `docs/spec-user-org-management.md`"*. Everything it needs is in
   this file: the decisions, the rules, the routes, the files, the tests and *Done when*. Nothing here needs to be
   asked again; a question the spec does not answer goes to the Lead, and the answer is added here in the same
   pull request.
3. Branch `feat/um<n>-<slug>` from `dev`, draft pull request at the first push, row `in review #<pr>`, then
   `done #<pr>` in the same pull request (`docs/rules/team-workflow.md`).
4. Local stack only. Nothing on Databricks without the Lead's OK.

## What the Lead asked for (2026-12-18)

- Superadmins and org admins add people, edit them and suspend them, in a simple way. Every action on one person or one
  organization is an icon with its name on hover and focus (X-46); suspending asks first.
- One organization can have **several org admins**; the platform can have **several superadmins**.
- **Default organization: Platform Team. Default superadmin: Devender Thadkapalli** (named here by the Lead's decision;
  their e-mail and any other personal data are set at installation, never in git). Both come with the installation of every environment.
- **Org admins never create superadmins.** Only superadmins add superadmins (and auditors).
- Superadmins and org admins rename organizations, **except the default one (Platform Team)**. Names are **unique
  across the platform**.
- Org admins edit the people of their organization; superadmins step in where an organization has no org admin.
  **Editing never moves a person into another organization by accident**; when a person really changes organization,
  **only a superadmin moves them** (UM4).
- The **auditor** role can be given (today it is missing from every dropdown).
- Onboarding: one by one for one or two people; a **CSV upload** for many, with a **template to download**.
- Standard checks: uniqueness, attacks, WCAG 2.1 AA.

## Decisions

| # | Decision | Why |
|---|---|---|
| UM-D1 | **A person belongs to one organization, their home organization** (`principal.home_org_id`, also for people, not only service principals). It is set when they are added and **no edit form has an organization field**; the request schemas forbid extra fields. Changing a person's organization is only the superadmin's *Move* (UM-D12, UM4). | "not move that user to another org accidentally" |
| UM-D2 | **People can be added before they sign in.** Adding creates the person with status `invited`; at their first sign-in the identity is linked by e-mail, **only when the identity provider vouches for the address** (`email_verified` true in OIDC; the trusted headers of `databricks_apps` and `oidc_header` after their JWT check; dev personas locally). An unverified address links nothing and is refused with a catalogued notice. | Today *Add member* works only after a first sign-in, which makes onboarding many people impossible. |
| UM-D3 | **E-mail addresses are unique across the platform**, compared case-insensitively after trimming (`email_key`). Adding an address that exists elsewhere is refused with "already belongs to another organization; a superadmin can help", naming that organization only to superadmins. | No duplicate accounts; no silent move. |
| UM-D4 | **Organization names are unique across the platform**: compared after Unicode NFKC, trimming, collapsing spaces and case folding (`name_key`). 2-60 characters: letters, digits, spaces and `& - ' . ( ) ,`. The ID and slug never change. | "names are unique throughout the platform" |
| UM-D5 | **Platform Team (`agenticplatform`) cannot be renamed or suspended** by anyone in the app; the icon is shown disabled with the reason. | Installed with the platform; other names and the seed pack refer to it. |
| UM-D6 | **Who manages whom.** Org admins: the people of their own organization and its org roles (`org_admin`, `developer`, `reviewer`, `viewer`). Superadmins: platform roles (`superadmin`, `auditor`) and, where an organization has **no active org admin**, its people; a superadmin may always **suspend** anyone (security). Org admins never see platform roles in any form. Nobody edits, suspends or changes the roles of themselves (rule exists). Confirmed by the Lead 2026-12-18. The last org admin of an organization and the last superadmin cannot be suspended or lose the role (rule exists). | The Lead's words; the existing rules stay. |
| UM-D7 | **Roles in a form are checkboxes** of the roles the actor may grant, at least one. Most people need one; a developer who also reviews ticks both. Confirmed by the Lead 2026-12-18. Adding someone and setting their roles is one step. | Simple, and no loss against today. |
| UM-D8 | **The default superadmin** is installed from `access.bootstrap_superadmins` (`LIGHTHOUSE_BOOTSTRAP_SUPERADMINS=email:<address>` in the environment's secret configuration, never in git): at installation (notebook 00, the runbook, `lighthouse access bootstrap`) the person is created `invited` in Platform Team with the platform role `superadmin`; at their first sign-in the identity links (UM-D2). Today this happens only at the first sign-in; the result is the same. From `docs/spec-sign-in.md` (SI-D1, SI-D10) on, the platform also brings the account System, which signs in first and with a password. | "go with the installation" |
| UM-D12 | **Moving a person is a separate action of superadmins only** (`Move`, `ArrowRightLeft` icon), on the person's row and nowhere else, with a `ConfirmDialog` that shows what it changes (`GET …/move/impact`) and a reason (at least 5 characters, audited). The move: ends the person's roles in the old organization and gives the roles chosen for the new one (at least one); ends their sessions, so the next sign-in opens the new organization; prompts they own in the old organization **stay there and get a new owner** the superadmin picks among its members (required when there are any); prompts shared with them in the old organization are no longer visible to them (the shares end); their past work (versions, approvals, runs, conversations) keeps their name and stays with the old organization. Refused: moving themselves, into a suspended organization or the same one, a suspended person, the last org admin of the old organization, an `invited` person (edit their organization by removing and adding them). Platform roles do not change. | People change teams; a move must be deliberate, complete and leave nothing without an owner. |
| UM-D9 | **Suspend, not delete.** A suspended person cannot sign in; their sessions end at once; their roles, prompts and history stay; *Reactivate* brings everything back. A person who never signed in (`invited`) can be **removed** (nothing depends on them). | ADR-037: nothing is deleted that history refers to. |
| UM-D10 | **Identity-provider groups follow UM-D1**: a group mapping that would give a person a role in another organization than their home organization is not applied; the sign-in goes on and the audit records `other_org`. | Groups must not move people either. |
| UM-D11 | **CSV onboarding adds people only to the organization the admin is in**; the file has no organization column and no platform roles. The upload is checked first (preview), then applied; rows with a fault are skipped and listed, never half-applied. | Same safety as one by one. |

People who today hold roles in two organizations keep them (the revision of UM2 sets their home to the
organization of their oldest role, or Platform Team when they have one there, and lists them in its log); only new
roles follow UM-D1.

## Rules and checks (all items)

**Enforcement is on the server.** The UI hides what `useAccess().can()` denies; every route is declared in
`api/permissions.py` `ROUTES`; every change goes through `AccessAdmin` and is written to the access audit. A route
with an org in its path refuses a person or binding of another org (404, no hint that it exists).

**Attacks to test against (each gets a test):**
- Privilege escalation: an org admin granting `superadmin`/`auditor` (also by API with a crafted body); granting a role
  the actor does not hold; editing themselves; reaching another org's person by changing the ID in the path (IDOR).
- Moves (UM4): an org admin, auditor or developer calling the move route (403); a move without a reason, into the same or
  a suspended org, of the last org admin, of themselves; a new prompt owner from another org; a move while another
  request edits the same person (the second sees the conflict).
- Accidental or crafted moves: an `org_id` field in an edit or add body (refused by `extra="forbid"`); an e-mail of
  another org's person; a group mapping to another org (UM-D10).
- Account takeover at first sign-in: linking an `invited` person with an unverified e-mail claim (UM-D2).
- Uniqueness races: two adds of the same e-mail or two renames to the same name at once. Postgres: unique index on
  `email_key` and `name_key` (`per_dialect`), turned into the catalogued conflict; Unity Catalog has no unique
  constraint, so the service checks before writing and the store re-reads after writing (documented in the revision).
- Input: lengths, control characters and bidi overrides refused; Unicode NFKC before comparing; HTML is never rendered
  from names (React escapes; no `dangerouslySetInnerHTML`).
- CSV (UM3): size 256 KB and 500 rows at most; UTF-8 (BOM accepted); formula injection: a cell starting with `= + - @`,
  tab or carriage return is refused on upload and prefixed with `'` in every CSV the platform writes back; no file kept
  on disk; the upload counts as one audit event per person plus one for the file (row counts only).
- CSRF header on every change (exists); sessions of a suspended person end at once (exists, extend to UM2 statuses).
- Logs: principal IDs and counts only, never e-mails or names (CLAUDE.md); notices are catalogued (`api/errors.py`).

**Accessibility (WCAG 2.1 AA, `docs/brand-guidelines.md`):** icon buttons through `IconButton` with a name that says
which person ("Edit Jane Doe" is shown, the test data uses made-up names), `ConfirmDialog` for suspend, remove and role
removal; forms with labels, errors tied to fields (`aria-describedby`) and announced; the CSV preview is a table with
headers and a text summary ("12 to add, 2 with a fault"); keyboard only works end to end; `npm run a11y` covers the
new dialogs; colour is never the only sign of a status.

## Work items

Sizes: S ≤ 1 day, M 2-3 days. UM1 and UM2 can run at the same time; UM3 and UM4 need UM2 and can run at the same time.

| # | Item | Owner | Size | After |
|---|---|---|---|---|
| UM0 | This spec and the Work board rows | Lead | S | – |
| UM1 | Organizations: rename with unique names, Platform Team locked, icons | TL | S | UM0 |
| UM2 | People: add before sign-in, edit, suspend, platform roles (superadmin, auditor), one home organization, default superadmin at installation | SDE3 | M | UM0 |
| UM3 | Bulk onboarding by CSV with a template, preview and result | TL | S | UM2 |
| UM4 | Move a person to another organization (superadmins only) | SDE3 | S | UM2 |

### UM1: organizations

**Builds:**
- Revision **0034**: `organization.name_key` (backfilled with the normalisation of UM-D4); duplicates already present are
  reported by the revision (log + `lighthouse platform doctor`), never renamed silently; Postgres unique index on
  `name_key` (`per_dialect`, `None` with the reason for Databricks). Notebook 02 row, runbook upgrade step.
- Permission **`org.rename`** in `config/access/roles.yaml` for `superadmin` and `org_admin` (org admins: their own
  organization only, through the org scope). `org.manage` stays superadmin-only (suspend, reactivate).
- `access/names.py`: `org_name_key(name)` and `validate_org_name(name)` (UM-D4), used by create and rename.
  `AccessAdmin.rename_org(actor, org_id, name)`: permission, Platform Team refused (`default_org_locked`), unique
  (`org_name_taken`), audited (`org.rename`, old and new name not logged, only the ID). `create_org` uses the same check.
- `POST /api/access/orgs/{org_id}/name` `{name}` (declared in `ROUTES`); notices in `api/errors.py`:
  `org_name_taken`, `default_org_locked`, `org_name_invalid`.
- UI: *Organizations* page (superadmins) and the organization header on *Access & roles* (org admins): `Pencil` icon
  *Rename* → dialog with the name field and its rule; Platform Team's icon disabled with the reason; suspend and
  reactivate become icons (`Ban`, `RotateCcw`) with `ConfirmDialog` (suspend exists).
- `MemoryAccessStore` (dev personas without Postgres) implements the same.
- Demo script: step A6 in `docs/demo-script.md` (rename).
- `runtime.ensure_directory` may still rename local organizations from the personas file, but never Platform Team.

**Tests:** normalisation table (case, spaces, NFKC, look-alike widths); rename by org admin of own org (allowed), of
another org (404), of Platform Team (refused for everyone); name taken by another org in any spelling; create with a
taken name; viewer refused; offline SQL of 0034; `tests/test_postgres_platform.py` with the unique index and a race of
two renames; UI rule tests (icons, confirm) pass.

**Done when:** an org admin renames their organization from the icon, the name of another organization in any case or
spacing is refused with the catalogued notice, Platform Team cannot be renamed, and the KPI *Organization renames
refused* is in `docs/metrics.md`.

### UM2: people

**Builds:**
- Revision **0035**: `principal.email_key`; `principal.status` gains `invited` and `suspended` (`disabled` rows become
  `suspended`); `home_org_id` filled for people (rule under *Decisions*); people in two organizations listed in the log;
  duplicate `email_key` values reported, never merged; Postgres unique index on `email_key` where not null
  (`per_dialect`). Notebook 02 row, runbook step, seed pack unchanged (people are never seeded).
- **ADR-044**: people belong to one organization and can be added before their first sign-in (UM-D1, UM-D2, UM-D10).
- `AccessAdmin`:
  - `add_person(actor, org_id, email, display_name, roles)`: unique e-mail (UM-D3); an existing person of the same org
    gets the roles; an existing person without any org (signed in, no role) is placed in this org; one of another org is
    refused (`person_in_other_org`); creates `invited` otherwise. Roles checked by `BindingRules` (exists).
  - `edit_person(actor, org_id, principal_id, display_name, roles)`: replaces the person's manual org roles in this org
    with `roles` (grant and revoke through the existing rules, so last-admin and self-change hold); group roles are
    shown but not editable ("from group …"); e-mail editable only while `invited`.
  - `set_person_status(actor, org_id, principal_id, active)`: suspend or reactivate (UM-D9), last-admin check,
    sessions ended (exists in `set_principal_active`, which this replaces for people).
  - `remove_invited(actor, org_id, principal_id)`: only while `invited`.
  - `add_platform_person(actor, email, display_name, role)`: `superadmin` or `auditor`, superadmins only (rule exists),
    home Platform Team.
  - Who may manage the people of an org follows UM-D6: org admins of the org; superadmins where the org has no active
    org admin (`org_without_admin`), and suspend always.
- Sign-in (`access/signin.py`): link an `invited` person by verified e-mail (UM-D2; `VerifiedIdentity.email_verified`
  from each provider), set `active`; refuse unverified (`email_not_verified`); `sync_groups` skips other orgs (UM-D10).
- Installation (UM-D8): `lighthouse access bootstrap` (CLI) and notebook 00 step 1 create Platform Team (exists in 0010)
  and the default superadmin from `access.bootstrap_superadmins`; idempotent; prints only "created" or "already there".
  `docs/deployment-runbook.md` and `docs/required-config.md` say where the address is set.
- Routes (all in `ROUTES`; request bodies with `extra="forbid"`):
  - `GET /api/access/orgs/{org_id}/people?limit&offset&q&status`: one row per person (name, e-mail, roles with their
    source, status, last sign-in); search and status filter before paging.
  - `POST /api/access/orgs/{org_id}/people` `{email, display_name, roles}`
  - `POST /api/access/orgs/{org_id}/people/{principal_id}` `{display_name, roles, email?}`
  - `POST /api/access/orgs/{org_id}/people/{principal_id}/status` `{status}`; `GET .../impact` (last admin, owned prompts,
    open sessions, roles that stop)
  - `DELETE /api/access/orgs/{org_id}/people/{principal_id}` (invited only); `GET .../impact`
  - `GET /api/access/platform/people`, `POST /api/access/platform/people` `{email, display_name, role}`; removing a
    platform role uses the existing `DELETE /api/access/bindings/{id}` with its impact.
- UI (`AccessPages.tsx`): tab **People** replaces *Members*: score cards (people, invited, suspended), search, status
  filter, paginated table: name, e-mail, roles (badges, group roles marked), status, last sign-in, actions as icons:
  *Edit* (`Pencil`), *Suspend* / *Reactivate* (`Ban` / `RotateCcw`), *Remove* (`Trash2`, invited only). **Add person**
  (`primary` button) opens one dialog: e-mail, name, role checkboxes. Tab **Platform roles** (superadmins only): the
  same table for superadmins and auditors with *Add superadmin or auditor*. The old *Add member* dialog and its "after
  their first sign-in" text go. An organization without an org admin shows a warning to superadmins with *Add org admin*.
- Demo scripts: step A4 in `docs/demo-script.md` (People tab, add before sign-in, edit, suspend).

**Tests:** policy table for UM-D6 (org admin, superadmin with and without an org admin present, developer, viewer,
auditor); privilege escalation and IDOR cases from *Rules and checks*; `org_id` in a body refused; e-mail in any case
already in another org refused; invited → active at first sign-in with a verified e-mail, refused without; group mapping
to another org not applied; last org admin and last superadmin cannot be suspended; suspended person's session ends;
two org admins and two superadmins work; offline SQL of 0035; Postgres test with the unique index; bootstrap idempotent;
`npm run a11y` with the dialogs; UI rule tests pass.

**Done when:** an org admin adds a person who has not signed in yet, edits their roles and suspends them from icons; an
org admin cannot give or even see platform roles; a superadmin adds a second superadmin and an auditor; a fresh
installation has Platform Team and the default superadmin; KPIs *People added before first sign-in*, *Cross-org
additions refused* and *Time to onboard a person* in `docs/metrics.md`.

### UM3: bulk onboarding by CSV

**Builds:**
- Template: `GET /api/access/people/template.csv`: columns `email,display_name,roles` (roles separated by `;`, names
  from the org roles), three example rows with `example.com` addresses and made-up names, a header comment row is not
  used (CSV readers trip on it); the dialog shows the allowed roles next to the download.
- `access/onboarding.py`: `PeopleFile.parse(bytes)` (limits, encoding, header check, formula injection, duplicates in
  the file) and `OnboardingPlan.check(admin, actor, org_id, rows)` → per row `add`, `update roles`, `unchanged` or a fault
  (`invalid email`, `unknown role`, `platform role`, `in another organization`, `duplicate in file`, `would change your
  own roles`), using the same checks as `add_person` without writing.
- `POST /api/access/orgs/{org_id}/people/import?check=1` (preview, writes nothing) and without `check` (applies the rows
  without a fault, re-checking each; returns the same per-row list with the outcome). Multipart upload, 256 KB.
  Rate limit: 10 uploads per admin per hour (catalogued notice).
- UI: **Add people from a file** (`secondary` button next to *Add person*): step 1 download the template, choose the
  file; step 2 the preview table (row, e-mail, name, roles, outcome) with a summary line and *Add N people*; step 3 the
  result with **Download result** (CSV, injection-safe). Large lists paginate (ADR-022).
- Demo script: one step after A4.

**Tests:** the template parses back with no fault; every fault kind; BOM and CRLF; 501 rows and 257 KB refused; formula
cells refused and escaped in the result; preview writes nothing (store unchanged); apply skips faulty rows and adds the
rest; the same file twice gives `unchanged`; an org admin's file cannot touch another org or platform roles; a11y on the
three steps.

**Done when:** an org admin downloads the template, fills 20 people, sees the preview, adds them in one go and downloads
the result; nothing is added to another organization or given a platform role; KPI *People onboarded by file* in
`docs/metrics.md`.

### UM4: move a person to another organization (superadmins only)

**Builds:**
- `AccessAdmin.move_person(actor, principal_id, to_org_id, roles, new_owner_id, reason)` and
  `move_impact(...)` (UM-D12): `access.grant.any` on the platform (superadmins); every refusal of UM-D12 as a
  `BindingChangeRefused` with its rule; old roles revoked and new ones granted through `BindingRules` (last-admin
  holds); `home_org_id` changed (first, and only while it is still the old org: a second move of the same person in
  another server process gets `person_changed`); prompts, datasets and use cases owned in the old org given to
  `new_owner_id` (`store.reown_resource`, exists; agents and scorers stay with the old org, whose org admins edit them);
  shares to the person in the old org ended (`store.revoke_share`, exists); sessions ended; one audit event
  `person.move` at platform scope (org admins never see where the person went) with the old and new org IDs and the reason length, plus the usual grant and revoke events. Done as one
  unit: when a step fails, what was done is undone and the person stays where they were (test with a failing store).
- Group mappings (UM-D10) need nothing more: after the move, groups of the old organization are no longer applied; the
  impact says so when the person holds group roles there ("ask the identity-provider team to change their groups").
- Routes (in `ROUTES`, permission `access.grant.any`): `GET /api/access/people/{principal_id}/move/impact?to_org_id=`
  and `POST /api/access/people/{principal_id}/move` `{to_org_id, roles, new_owner_id?, reason}` (`extra="forbid"`).
  Add the move route to the rule test of X-46 (`test_retiring_deleting_and_revoking_ask_first`: the call sits in
  `onConfirm`).
- UI: on *People* (superadmins only) the row icon *Move to another organization* opens the dialog: organization (the
  others, active ones), roles there, new owner of their prompts (shown only when they own any), reason, and the impact
  (roles that end, prompts that change owner, shares that end, sessions ended). Confirm button *Move person*.
- Demo script: one step after A4 (as *Platform Admin*).

**Tests:** a superadmin moves a developer with two prompts and a share: roles, owner, share, sessions, home org, audit;
every refusal of UM-D12; org admin, auditor and developer get 403; the person's past versions and approvals still name
them; the same person cannot be moved twice at once; undo when a step fails; a11y on the dialog; UI rule tests pass.

**Done when:** a superadmin moves a person from Benefits Team to Platform Team in one dialog, nothing in the old
organization is left without an owner, the person signs in to the new organization, an org admin has no way to do it,
and the KPI *People moved* is in `docs/metrics.md`.

## KPIs (added by the items)

| Name | Definition | Unit | Collected | Target | Item |
|---|---|---|---|---|---|
| Organization renames refused | Renames refused as taken, invalid or the default organization | count / month | `org_rename_refused` log line | explained, near 0 | UM1 |
| People added before first sign-in | People added as `invited` ÷ people added | % | access audit `person.add` | > 80 % after go-live | UM2 |
| Cross-org additions refused | Adds, edits, file rows and group mappings refused because the person belongs to another organization | count / month | `person_in_other_org`, `other_org` audit reasons | explained | UM2, UM3 |
| Time to onboard a person | Minutes from *Add person* to their first sign-in with the right role | minutes, median | audit `person.add` → `sign_in` | < 1 day (people), < 10 min (admin work) | UM2 |
| People onboarded by file | People added through a file ÷ people added | % | audit `person.import` | reported | UM3 |
| People moved | Moves between organizations, and moves refused by rule | count / month | audit `person.move` | reported | UM4 |

## Not in this plan

SCIM provisioning from the identity provider; e-mail invitations sent by the
platform (people are told by their admin and sign in with SSO); deleting people who signed in; a person in two
organizations with a switcher for new people (existing ones keep theirs).
