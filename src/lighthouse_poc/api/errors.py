"""User-facing errors: one catalogue that turns any failure into a polite, factual notice.

People use this app, so a failure never surfaces as a bare "Internal Server Error" or a stack
trace. Every error response (and every chat error event) carries the same shape:

    {"detail": {"code", "title", "message", "action", "retryable", "reference", "status"}}

``title`` says what happened, ``message`` the factual state of the system (what still works,
that nothing was lost), ``action`` what the person can do next (often: try later, or ask the
workspace administrator), ``reference`` a short ID that is also in the server log, so an
administrator can find the technical cause. Raw exception text is never sent to the browser.

Rules are matched in order against the exception, its type and its causal chain; the first match
wins and the last rule is the generic fallback. Add a rule (with a test) when a new failure mode
shows up instead of special-casing it in an endpoint.
"""

from __future__ import annotations

import logging
import re
import uuid
from dataclasses import asdict, dataclass, field, replace
from typing import Iterable

ADMIN = "your workspace administrator"


def _status(code: int) -> str:
    """An HTTP status in error text ("HTTP 429", "status_code=429", "429 Client Error"), not any number."""
    return rf"(HTTP/?[\d.]*\s+{code}\b|status(_code)?\W{{0,3}}{code}\b|\b{code} (Client Error|Too Many|Unauthori|Forbidden))"


@dataclass(frozen=True)
class UserFacingError:
    code: str
    status: int
    title: str
    message: str
    action: str
    retryable: bool
    reference: str = ""

    def body(self) -> dict:
        return {"detail": asdict(self)}


@dataclass(frozen=True)
class ErrorRule:
    code: str
    status: int
    title: str
    message: str
    action: str
    retryable: bool = False
    patterns: tuple[str, ...] = ()  # regex, case-insensitive, over the exception chain text
    types: tuple[str, ...] = ()  # exception class names anywhere in the chain
    categories: tuple[str, ...] = ()  # ModelInvocationError.category / agent error category
    _compiled: tuple[re.Pattern, ...] = field(default=(), init=False, repr=False, compare=False)

    def __post_init__(self):
        object.__setattr__(self, "_compiled", tuple(re.compile(p, re.I) for p in self.patterns))

    def matches(self, text: str, type_names: set[str], categories: set[str]) -> bool:
        return (
            any(p.search(text) for p in self._compiled)
            or bool(type_names.intersection(self.types))
            or bool(categories.intersection(self.categories))
        )


# modules whose exceptions are answers to a request that cannot be done now, not faults of the system
EXPECTED_REFUSALS = (
    "lighthouse_poc.access",
    "lighthouse_poc.platform.model_upgrades",
    "lighthouse_poc.platform.model_register",
)

ORG_ADMIN = "an administrator of your organization"

RULES: tuple[ErrorRule, ...] = (
    # ---- access control (ADR-028): matched by type first, before any text pattern below
    ErrorRule(
        "not_signed_in",
        401,
        "Please sign in",
        "This page needs to know who you are, and there is no active sign-in for this browser (it may "
        "have expired after a period without use). Nothing was changed.",
        "Please sign in again. If signing in does not work, please contact your workspace administrator.",
        types=("NotSignedIn",),
    ),
    ErrorRule(
        "identity_rejected",
        401,
        "Your sign-in could not be confirmed",
        "The sign-in information that reached the app could not be verified, so the app did not load or "
        "change anything.",
        f"Please sign in again. If this keeps happening, please contact {ADMIN} and mention the reference below.",
        types=("IdentityRejected",),
    ),
    ErrorRule(
        "email_not_verified",
        403,
        "Your e-mail address is not confirmed yet",
        "An administrator added you with this address, but your sign-in service has not confirmed that it is yours, "
        "so the account was not opened. Nothing was changed.",
        f"Please confirm your address with your sign-in service, then sign in again. If it stays like this, please "
        f"contact {ADMIN}.",
        types=("EmailNotVerified",),
    ),
    ErrorRule(
        "sign_in_refused",
        403,
        "This account cannot use the platform yet",
        "You signed in successfully, but your account is disabled or no organization has given it a role "
        "yet. Nothing was changed.",
        f"Please ask {ORG_ADMIN} (or a platform administrator) to add you to an organization with the role you need.",
        types=("SignInRefused",),
    ),
    ErrorRule(
        "no_org_access",
        403,
        "You are not a member of this organization",
        "The organization you chose has not given your account a role, so its data is not shown. Your other "
        "organizations are unaffected.",
        f"Please choose one of your organizations, or ask {ORG_ADMIN} you need to join to add you.",
        types=("NoOrgAccess",),
    ),
    ErrorRule(
        "separation_of_duties",
        403,
        "Another reviewer needs to approve this",
        "You created this version (or the evidence it relies on), and the platform never lets the author "
        "approve or publish their own work. Nothing was changed.",
        "Please ask another reviewer or an administrator of your organization to review and approve it.",
        types=("SeparationOfDutiesViolation",),
    ),
    ErrorRule(
        "prompt_not_shared",
        403,
        "This prompt is not shared with you",
        "You see the prompts you own and the ones shared with you. This one is neither, or it does not exist. "
        "Nothing was changed.",
        f"Please ask its owner, or {ORG_ADMIN}, to share it with you.",
        types=("PromptNotShared",),
    ),
    ErrorRule(
        "prompt_view_only",
        403,
        "You can view this prompt, not change it",
        "The prompt is shared with you as Can view, so nothing was changed.",
        "Please clone it to work on a copy of your own, or ask its owner to share it as Can edit.",
        types=("PromptViewOnly",),
    ),
    ErrorRule(
        "action_not_permitted",
        403,
        "Your role does not allow this",
        "Your account is signed in, but its role in this organization does not include this action, so "
        "nothing was changed. Pages you can use keep working.",
        f"If you need to do this, please ask {ORG_ADMIN} for the role that allows it.",
        types=("PermissionDenied",),
    ),
    ErrorRule(  # before role_change_refused: PersonMoveRefused is a BindingChangeRefused
        "person_move_refused",
        409,
        "This person cannot be moved",
        "The move would break a rule that keeps organizations whole (nobody moves themselves, every organization "
        "keeps an org admin, and prompts keep an owner). Nothing was changed.",
        "Please read what the move dialog says stands in the way, then try again.",
        types=("PersonMoveRefused",),
    ),
    ErrorRule(
        "role_change_refused",
        409,
        "This role change is not allowed",
        "The change would break a rule that keeps the platform safe (nobody changes their own roles, every "
        "organization keeps an administrator, and roles can only be granted by someone who holds them). "
        "Nothing was changed.",
        "Please ask another administrator of the organization or a platform administrator to make the change.",
        types=("BindingChangeRefused",),
    ),
    ErrorRule(
        "experiment_not_found",
        404,
        "Experiment not found",
        "No experiment with this ID is visible to you, so nothing was changed.",
        "Please reload the list and choose the experiment again.",
        types=("ExperimentNotFound",),
    ),
    ErrorRule(
        "experiment_not_assignable",
        409,
        "This experiment cannot be changed here",
        "It belongs to the platform itself or to a use case defined in the evaluation specs. Nothing was changed.",
        "Please choose an experiment marked as made outside the platform.",
        types=("ExperimentNotAssignable",),
    ),
    ErrorRule(
        "org_not_found",
        404,
        "Organization not found",
        "No organization with this name exists, so nothing was changed.",
        "Please check the name, or choose an organization from the list.",
        types=("OrgNotFound",),
    ),
    ErrorRule(
        "org_name_taken",
        409,
        "This organization name is already used",
        "Another organization has this name (names are compared without regard to capital letters or extra spaces), "
        "so nothing was changed.",
        "Please choose a different name.",
        types=("OrgNameTaken",),
    ),
    ErrorRule(
        "default_org_locked",
        409,
        "Platform Team cannot be changed here",
        "Platform Team comes with the platform and other settings refer to it, so it cannot be renamed or suspended. "
        "Nothing was changed.",
        "Please choose another organization.",
        types=("DefaultOrgLocked",),
    ),
    ErrorRule(
        "org_name_invalid",
        400,
        "This organization name cannot be used",
        "A name has 2 to 60 characters: letters, digits, spaces and & - ' . ( ) , only. Nothing was changed.",
        "Please change the name and try again.",
        types=("OrgNameInvalid",),
    ),
    ErrorRule(
        "person_in_other_org",
        409,
        "This person belongs to another organization",
        "This e-mail address already belongs to a person of another organization. A person belongs to one "
        "organization, so nothing was changed.",
        "Please check the address. If the person really changes organization, a superadmin can help.",
        types=("PersonInOtherOrg",),
    ),
    ErrorRule(
        "person_not_found",
        404,
        "Person not found",
        "No person with this ID is in this organization, so nothing was changed.",
        "Please reload the list and choose the person again.",
        types=("PersonNotFound",),
    ),
    ErrorRule(
        "org_has_admin",
        409,
        "This organization's admins manage its people",
        "The organization has an active org admin, so platform administrators only suspend its people. "
        "Nothing was changed.",
        "Please ask an org admin of the organization to make the change.",
        types=("PeopleManagedByOrgAdmin",),
    ),
    ErrorRule(
        "person_not_invited",
        409,
        "This person has already signed in",
        "Only a person who never signed in can be removed or get another e-mail address: their history refers to "
        "the others. Nothing was changed.",
        "Please suspend the person instead; you can reactivate them at any time.",
        types=("PersonNotInvited",),
    ),
    ErrorRule(
        "email_taken",
        409,
        "This e-mail address was just added",
        "Somebody added a person with this address at the same moment, so this request changed nothing.",
        "Please reload the list: the person is probably there already.",
        retryable=True,
        types=("EmailTaken",),
    ),
    ErrorRule(
        "person_changed",
        409,
        "This person was just changed",
        "Someone else moved or changed this person a moment ago, so this move changed nothing.",
        "Please reload the list and check where the person is now before moving them.",
        retryable=True,
        types=("PersonChanged",),
    ),
    ErrorRule(
        "people_file_invalid",
        400,
        "This file cannot be used",
        "The file does not follow the template (size, encoding, columns or a cell that starts with = + - @), so "
        "nothing was added.",
        "Please download the template, correct the file and upload it again.",
        types=("PeopleFileInvalid",),
    ),
    ErrorRule(
        "register_file_invalid",
        400,
        "This file cannot be used",
        "The file does not follow the register's template (size, encoding, columns or a cell that starts with = + - @), "
        "so nothing was imported.",
        "Please download the template, correct the file and import it again.",
        types=("RegisterFileInvalid",),
    ),
    ErrorRule(
        "import_rate_limited",
        429,
        "Too many files in the last hour",
        "Files can be uploaded ten times an hour for each administrator, so this one was not read and nothing was "
        "added.",
        "Please wait a while and upload it again.",
        retryable=True,
        types=("ImportRateLimited",),
    ),
    ErrorRule(
        "person_invalid",
        400,
        "This e-mail address or name cannot be used",
        "An e-mail address looks like name@example.com; a name has 1 to 100 characters, without < > or invisible "
        "characters. Nothing was changed.",
        "Please correct it and try again.",
        types=("PersonInvalid",),
    ),
    ErrorRule(
        "access_request_refused",
        400,
        "This request could not be completed",
        "The request did not meet the platform's access rules (for example an organization name in the "
        "wrong format, or one that already exists). Nothing was changed.",
        "Please correct the request and try again.",
        types=("DuplicateOrg", "AccessError"),
    ),
    # ---- the AI gateway's settings (ADR-039)
    ErrorRule(
        "model_not_allowed",
        409,
        "This model may not be used here",
        "The model register does not allow this model for this use, so nothing was started and nothing was changed.",
        f"Please choose another model, or ask {ADMIN} whether the model can be proposed to the model council.",
        types=("ModelNotAllowed",),
    ),
    ErrorRule(
        "model_register_unreadable",
        503,
        "The model register could not be read",
        "The register of allowed models is kept in the platform tables, which did not answer, so nothing was started or changed.",
        f"Please try again in a minute. If it keeps happening, please contact {ADMIN} and mention the reference below.",
        retryable=True,
        patterns=(r"register could not be (read|written)",),
        types=("ModelRegisterUnreadable",),
    ),
    ErrorRule(
        "model_retire_unreadable",
        503,
        "The model was not retired",
        "What uses the model (its agents or the knowledge index) could not be read, so it was not retired and nothing was "
        "changed.",
        f"Please try again in a minute. If it keeps happening, please contact {ADMIN} and mention the reference below.",
        retryable=True,
        patterns=(r"could not be read, so (it|this model) was not retired",),
    ),
    ErrorRule(
        "model_notices_unreadable",
        503,
        "The model notices could not be read",
        "The notices of models are kept in the platform tables, which did not answer, so nothing was changed.",
        f"Please try again in a minute. If it keeps happening, please contact {ADMIN} and mention the reference below.",
        retryable=True,
        patterns=(r"notices could not be read",),
    ),
    ErrorRule(
        "gateway_admin_off",
        409,
        "The gateway is managed elsewhere",
        "This environment does not change the AI gateway's settings, so agents get their keys from the gateway's own "
        "team. Nothing was changed.",
        f"Please ask {ADMIN} who manages the gateway.",
        types=("GatewayAdminOff",),
    ),
    ErrorRule(
        "gateway_admin_unreachable",
        503,
        "The AI gateway did not answer",
        "The gateway's settings cannot be changed at the moment. Agents that already have a key keep working, as long "
        "as the gateway itself is running.",
        f"Please try again in a minute. If it keeps happening, please contact {ADMIN} and mention the reference below.",
        retryable=True,
        types=("GatewayAdminUnreachable",),
    ),
    ErrorRule(
        "gateway_admin_not_allowed",
        502,
        "The AI gateway refused the change",
        "The platform's account is not allowed to change the gateway's settings. Agents that already have a key keep "
        "working.",
        f"Please ask {ADMIN} to check the platform's access to the gateway, and mention the reference below.",
        types=("GatewayAdminNotAllowed",),
    ),
    ErrorRule(
        "gateway_registry_unavailable",
        503,
        "The agent list could not be read",
        "The gateway is compared with the Agent Registry, which cannot be read right now. Nothing was changed in the "
        "gateway.",
        f"Please try again later, or ask {ADMIN} to check the platform's database.",
        retryable=True,
        types=("GatewayRegistryUnavailable",),
    ),
    ErrorRule(
        "gateway_admin_refused",
        502,
        "The AI gateway did not accept the change",
        "The gateway answered in a way the platform did not expect, so the change may not be complete.",
        f"Please check the agent's state on the AI Gateway page. If it is not in sync, contact {ADMIN} and mention the "
        "reference below.",
        types=("GatewayAdminError",),
    ),
    ErrorRule(
        "daily_compute_limit",
        503,
        "Daily compute limit reached",
        "The Databricks workspace behind this app has used its compute allowance for today, so data "
        "cannot be loaded or saved at the moment. Nothing has been lost: your prompts, runs and "
        "datasets are stored safely and will be available again once the allowance resets.",
        f"Please try again later. If you need access sooner, please contact {ADMIN} about the "
        "workspace's compute limit.",
        retryable=True,
        patterns=(
            r"free daily limit",
            r"daily (usage |compute )?limit",
            r"come back again tomorrow",
            r"QUOTA_EXCEEDED",
            r"quota (has been )?exceeded",
        ),
    ),
    ErrorRule(
        "rate_limited",
        429,
        "Too many requests right now",
        "The model or data service is receiving more requests than it currently allows. Your "
        "request was not completed, and nothing was changed.",
        "Please wait a minute and try again. If this keeps happening, please let "
        f"{ADMIN} know so they can review the rate limits.",
        retryable=True,
        patterns=(_status(429), r"too many requests", r"rate.?limit", r"RESOURCE_EXHAUSTED", r"REQUEST_LIMIT_EXCEEDED"),
        categories=("rate_limit",),
    ),
    ErrorRule(
        "warehouse_unavailable",
        503,
        "The data warehouse is not available",
        "The SQL warehouse this app reads from is stopped, starting or could not be found, so the "
        "data on this page cannot be shown yet. Nothing has been lost.",
        "If the warehouse is starting, please try again in a minute or two. Otherwise, please ask "
        f"{ADMIN} to check that the SQL warehouse is running and that the app can use it.",
        retryable=True,
        patterns=(
            r"warehouse\b.*\b(stopped|starting|not running|deleted|does not exist|not found)",
            r"no (running )?sql warehouse",
            r"WAREHOUSE_(NOT_FOUND|STOPPED|DOES_NOT_EXIST)",
        ),
    ),
    # Before session_store_unavailable: a missing table on Postgres also names psycopg
    ErrorRule(
        "setup_incomplete",
        503,
        "Part of the platform is not set up yet",
        "A table, schema or view this page needs does not exist yet in this workspace. This "
        "usually means a platform migration has not been applied after an update. Nothing has "
        "been lost.",
        f"Please ask {ADMIN} to apply the pending platform migrations (`lighthouse platform db "
        'upgrade`, or notebook 02 "Apply pending migrations").',
        patterns=(
            r"TABLE_OR_VIEW_NOT_FOUND",
            r"SCHEMA_NOT_FOUND",
            r"CATALOG_NOT_FOUND",
            r"(table|view|schema) .* (does not exist|not found|cannot be found)",
            # Postgres: a table or column of a newer revision is missing (schema behind head)
            r"UndefinedTable",
            r"UndefinedColumn",
            r"(relation|column) \"[^\"]+\" does not exist",
        ),
        types=("MigrationError",),
    ),
    # Before session_store_unavailable: both name psycopg, but this one takes sign-in down, not only the conversations
    ErrorRule(
        "access_store_not_granted",
        503,
        "Sign-in and access checks are not set up yet",
        "The database that keeps people, roles and sessions is running, but this app is not allowed to use its tables "
        "yet, so no page can check who you are. Nothing was changed.",
        f"Please ask {ADMIN} to run `lighthouse platform ops grant` for the app's identity (runbook: access tables on "
        "the operational store).",
        types=("AccessStoreNotGranted",),
    ),
    ErrorRule(
        "access_store_unavailable",
        503,
        "Sign-in and access checks are not available",
        "The database that keeps people, roles and sessions cannot be reached, so no page can check who you are. "
        "Nothing was changed.",
        f"Please try again shortly. If it continues, please ask {ADMIN} to check that the operational database "
        "(Lakebase) is running and that the app can reach it.",
        retryable=True,
        types=("AccessStoreUnavailable",),
    ),
    ErrorRule(
        "session_store_unavailable",
        503,
        "Conversation storage is not available",
        "The database that keeps copilot conversations (Lakebase) is stopped or cannot be reached. "
        "Pages that do not use conversations keep working.",
        f"Please try again shortly. If it continues, please ask {ADMIN} to start the Lakebase "
        "instance or switch the app to local session storage.",
        retryable=True,
        patterns=(r"lakebase", r"psycopg", r"could not connect to server", r"connection to server .* failed"),
    ),
    ErrorRule(
        "signed_out",
        401,
        "Your sign-in has expired",
        "The app could not confirm your identity with Databricks, so it did not load or change anything.",
        f"Please refresh the page to sign in again. If this keeps happening, please contact {ADMIN}.",
        patterns=(
            _status(401),
            r"unauthori[sz]ed",
            r"invalid (access )?token",
            r"token (has )?expired",
            r"cannot configure default credentials",
            r"default auth",
        ),
        categories=("auth",),
    ),
    ErrorRule(
        "permission_denied",
        403,
        "Access has not been granted",
        "Your account, or the app's service principal, does not have permission for the data or "
        "service this page needs. Nothing was changed.",
        f"Please ask {ADMIN} to grant the required access (for the app: `lighthouse platform app "
        "grants`). Mention the reference below so they can see exactly what was refused.",
        patterns=(
            r"PERMISSION_DENIED",
            _status(403),
            r"forbidden",
            r"insufficient privileges",
            r"does not have .* (privilege|permission)",
            r"not authori[sz]ed to",
        ),
        categories=("permission",),
    ),
    ErrorRule(
        "datasets_unavailable",
        409,
        "Golden datasets are not available in this environment",
        "This environment keeps prompts in an open-source MLflow registry, which has no place for "
        "versioned golden datasets yet. Use cases, prompts and the golden-set seed files still work; "
        "nothing was changed.",
        "To work with golden datasets, use a Databricks environment. If you need them here, "
        f"please ask {ADMIN} about the planned dataset store for this environment.",
        types=("DatasetStoreUnavailable",),
    ),
    ErrorRule(
        "dataset_changed",
        409,
        "This golden dataset was changed in the meantime",
        "Someone saved another version since you opened it. Your change was not saved, so nothing of theirs is lost.",
        "Please reload the golden dataset and make your change again.",
        types=("DatasetChanged",),
    ),
    ErrorRule(  # before dataset_not_saved: a subclass of it
        "dataset_edit_undone",
        503,
        "Your change to the golden dataset was not saved",
        "The change did not reach the storage. The records are as they were before it.",
        "Please reload the golden dataset and make your change again.",
        types=("DatasetEditUndone",),
    ),
    ErrorRule(
        "dataset_not_saved",
        503,
        "The golden dataset could not be saved or read",
        "The records did not reach the storage, or could not be read back. Earlier versions are unchanged.",
        f"Please try again in a moment. If it continues, please let {ADMIN} know and mention the reference below.",
        retryable=True,
        types=("DatasetNotSaved",),
    ),
    ErrorRule(
        "dataset_not_restored",
        500,
        "The golden dataset was only partly changed",
        "The change failed part way and some records could not be put back, so records may be missing.",
        f"Please check the records before using this dataset, and let {ADMIN} know with the reference below.",
        types=("DatasetNotRestored",),
    ),
    ErrorRule(
        "scorer_store_unavailable",
        503,
        "Prompt scorer storage is not available",
        "The storage that keeps prompt scorer files is not set up here or did not answer. Nothing was saved, and "
        "existing prompt scorers are unchanged.",
        f"Please try again in a few minutes. If it keeps happening, please ask {ADMIN} to check the scorer storage.",
        types=("ScorerStoreUnavailable",),
    ),
    ErrorRule(
        "scorer_file_damaged",
        409,
        "This scorer version cannot be used",
        "Its file is missing from the storage or differs from what was saved, so it was not used. Other "
        "versions are not affected.",
        f"Please choose another version or save a new one, and tell {ADMIN} so the file can be restored.",
        types=("ScorerFileChanged", "ScorerFileMissing"),
    ),
    ErrorRule(
        "scorer_not_found",
        404,
        "Scorer version not found",
        "This use case has no scorer with this name and version.",
        "Please reload the list and choose the scorer again.",
        types=("ScorerNotFound",),
    ),
    ErrorRule(
        "scorer_format_invalid",
        422,
        "This scorer file needs a correction",
        "The file does not follow the scorer format, so nothing was saved.",
        "Please correct the points listed and save again.",
        types=("ScorerFormatError",),
    ),
    ErrorRule(
        "scorer_check_needed",
        409,
        "Check this scorer first",
        "A scorer can be approved only after it judged all of its own examples correctly. Nothing was changed.",
        "Please run the check. If an example is judged wrongly, save a corrected version and check that one.",
        types=("ScorerCheckNeeded",),
    ),
    ErrorRule(
        "scorer_already_decided",
        409,
        "This version was already decided",
        "Someone approved, rejected or retired this scorer version before, so nothing was changed.",
        "Please reload the scorer. To change it, save a new version.",
        types=("ScorerAlreadyDecided",),
    ),
    ErrorRule(
        "use_case_not_found",
        404,
        "Use case not found",
        "No use case with this name can be changed here. Nothing was changed.",
        "Please reload the list and choose the use case again.",
        types=("UseCaseNotFound",),
    ),
    ErrorRule(
        "use_case_name_taken",
        409,
        "This name is already used",
        "Another use case or experiment has this name, so nothing was created.",
        "Please choose another name.",
        types=("UseCaseNameTaken",),
    ),
    ErrorRule(
        "eval_config_invalid",
        422,
        "This configuration needs a correction",
        "The selection cannot be evaluated as it is, so nothing was saved or started.",
        "Please correct the points listed and try again.",
        types=("EvalConfigInvalid",),
    ),
    ErrorRule(
        "eval_config_outdated",
        409,
        "This configuration can no longer be run",
        "Something it fixes has changed since it was saved, so a run would measure something else. Nothing was started.",
        "Please save a new configuration with the current versions.",
        types=("EvalConfigOutdated",),
    ),
    # background jobs (spec-async-jobs Q2, QD-5, QD-6); a finished job keeps the code in job.notice_code
    ErrorRule(
        "job_not_found",
        404,
        "Job not found",
        "There is no such background job, or it is not one you can see.",
        "Please reload the Activity page and open the job from there.",
        types=("JobNotFound",),
    ),
    ErrorRule(
        "job_limit_reached",
        429,
        "Too many jobs are waiting",
        "You already have as many jobs of this kind waiting as one person may have at a time. Nothing new was started.",
        "Please wait until some of them have started, or cancel one you no longer need, then try again.",
        retryable=True,
        types=("JobLimitReached",),
    ),
    ErrorRule(
        "job_not_cancellable",
        409,
        "This job cannot be cancelled",
        "It has finished already, or this kind of work cannot be stopped once it runs. Nothing was changed.",
        "Please wait for it to finish; its result shows on the Activity page.",
        types=("JobNotCancellable",),
    ),
    ErrorRule(
        "job_payload_invalid",
        422,
        "The request could not be started",
        "Some of what was sent for this job is missing or not in the expected form. Nothing was started.",
        f"Please reload the page and try again. If it happens again, please contact {ADMIN}.",
        types=("JobPayloadInvalid",),
    ),
    ErrorRule(
        "job_access_changed",
        403,
        "Your access changed before the job started",
        "The job was not run because the person who started it may no longer do this here: their account was "
        "suspended, their role was removed or they moved to another organization. Nothing was changed.",
        f"If the work is still needed, please ask {ORG_ADMIN} to restore the access, then start it again.",
        types=("JobAccessChanged",),
    ),
    ErrorRule(
        "job_feed_access_changed",
        403,
        "Your access to activity changed",
        "Live updates of background jobs stopped because your account may no longer see them here: it was "
        "suspended, a role was removed or you moved to another organization. Jobs keep running as before.",
        f"If you still need to follow these jobs, please ask {ORG_ADMIN} to restore the access, then reload the page.",
    ),
    ErrorRule(
        "job_request_invalid",
        422,
        "The job list could not be read",
        "The request for background jobs asked for something the list does not offer: an unknown status, a page "
        "size other than 10, 25, 50 or 100, or a negative offset. Nothing was changed.",
        "Please reload the page; if a saved link brought you here, open the Activity page from the menu instead.",
        types=("JobRequestInvalid",),
    ),
    ErrorRule(
        "job_failed",
        500,
        "The job did not finish",
        "The background job stopped with an error before it finished. Nothing it would have saved was saved.",
        f"Please start it again. If it fails again, please contact {ADMIN} with the reference.",
        retryable=True,
        types=("JobFailed",),
    ),
    ErrorRule(
        "job_cancelled",
        409,
        "The job was cancelled",
        "Someone cancelled this job before it finished. Nothing it would have saved was saved.",
        "Please start it again if the work is still needed.",
        types=("JobCancelled",),
    ),
    ErrorRule(
        "turn_failed",
        409,
        "The reply could not be made",
        "The agent's reply was queued but ended before it started: the conversation was deleted, or it is no longer "
        "yours, or the worker could not reach the conversations. Your question is kept in the conversation.",
        f"Please ask again. If it happens again, please contact {ADMIN} with the reference.",
        retryable=True,
        types=("ConversationGone", "ConversationStoreUnreachable"),
        categories=("turn_failed",),
    ),
    ErrorRule(
        "turn_slow",
        202,
        "The reply is still being made",
        "The agent is still working on this reply in the background. It goes on if you leave this page.",
        "Please open the conversation again later: the reply shows there when it is ready.",
        retryable=True,
        categories=("turn_slow",),
    ),
    ErrorRule(
        "job_timed_out",
        504,
        "The job took too long",
        "The background job ran longer than this kind of job may run, so it was stopped. Nothing it had not saved "
        "yet was saved.",
        f"Please start it again with less work at once. If it keeps happening, please contact {ADMIN} with the "
        "reference.",
        retryable=True,
        types=("JobTimedOut",),
    ),
    ErrorRule(
        "job_interrupted",
        500,
        "The job stopped its worker",
        "The worker running this job stopped twice while running it, so it was not run a third time. Nothing it had "
        "not saved yet was saved.",
        f"Please contact {ADMIN} with the reference before starting it again.",
        types=("JobInterrupted",),
    ),
    ErrorRule(
        "job_incomplete",
        500,
        "The job finished only in part",
        "The background job saved part of what it records and could not save the rest. What was saved is kept; it "
        "was not run again, so nothing is saved twice.",
        f"Please contact {ADMIN} with the reference: they can see which part is missing in the log and record it.",
        types=("JobIncomplete",),
    ),
    ErrorRule(
        "eval_no_verdict",
        500,
        "The evaluation ended without a verdict",
        "The evaluation stopped before it produced a verdict, so this run has no scores to review. Anything it had "
        "already recorded in MLflow stays there; it was not run again, so nothing is recorded twice.",
        f"Please start it again. If it fails again, please contact {ADMIN} with the reference.",
        types=("EvalRunFailed",),
    ),
    ErrorRule(
        "eval_traces_unavailable",
        503,
        "The run's traces could not be loaded",
        "The trace search did not answer, also when it was tried a second time. The run's scores and verdict are "
        "complete; only the per-case requests, responses and judge rationales are missing from this page.",
        f"Please choose Load again in a few minutes. If it keeps failing, please contact {ADMIN} with the reference.",
        types=("EvalTracesUnavailable",),
    ),
    ErrorRule(
        "model_upgrade_conflict",
        409,
        "This upgrade cannot change now",
        "Another upgrade of the model is open, a prompt is already in an open upgrade, or an evaluation of this prompt is "
        "still running, so nothing was started or changed.",
        "Please finish or cancel the other upgrade, or wait for the running evaluation, and try again.",
        types=("UpgradeConflict",),
    ),
    ErrorRule(
        "model_upgrade_no_room",
        409,
        "Not all of these prompts fit now",
        "Too many of your evaluations are waiting to queue two more for every prompt, so nothing was started.",
        "Please start fewer prompts, or wait for your evaluations to run, and try again.",
        retryable=True,
        types=("UpgradeNoRoom",),
    ),
    ErrorRule(
        "model_upgrade_closed",
        409,
        "This upgrade has ended",
        "The upgrade is done or cancelled, so its prompts cannot be evaluated again or cancelled.",
        "Please start a new upgrade of the model if you still want to replace it.",
        types=("UpgradeClosed",),
    ),
    ErrorRule(
        "model_upgrade_not_ready",
        409,
        "This cannot be done now",
        "The prompt is not in the state this step needs, so nothing was changed.",
        "Please read the reason shown, fix it (for example evaluate again) and try again.",
        types=("UpgradeNotReady",),
    ),
    ErrorRule(
        "model_upgrade_evidence_refused",
        422,
        "The evidence does not support this decision",
        "The evaluation of the replacement does not pass the checks of a release decision, so nothing was decided.",
        "Please evaluate again or ask a reviewer to look at the evaluation run.",
        types=("EvidenceRefused",),
    ),
    ErrorRule(
        "model_assessment_failed",
        500,
        "The model assessment stopped",
        "The assessment could not be completed, so its scorecard may be partly empty. Nothing was approved or changed in the "
        "register, and the model can no longer be called by this assessment.",
        f"Please start the assessment again. If it fails again, please contact {ADMIN} with the reference.",
        types=("AssessmentFailed",),
    ),
    ErrorRule(
        "eval_config_not_found",
        404,
        "Configuration not found",
        "This use case has no such evaluation configuration.",
        "Please reload the list and choose it again.",
        types=("EvalConfigNotFound",),
    ),
    ErrorRule(
        "use_case_has_scorers",
        409,
        "This use case cannot be moved",
        "It has prompt scorers, golden datasets or a prompt, which belong to the organization that made them and would be left behind. "
        "Nothing was changed.",
        "Please keep the use case in its organization, or create it again in the other one.",
        types=("UseCaseHasScorers",),
    ),
    ErrorRule(
        "studio_not_published",
        409,
        "The studio cannot draft yet",
        "The studio works only with a prompt version that a person has approved, and none is published in this "
        "environment. Nothing was changed.",
        "Please write it by hand or start from a simple example, or ask a reviewer to evaluate, approve and publish the "
        "studio's prompt in the Prompt Registry (studio_scorer_draft for prompt scorers, studio_dataset_draft for records).",
        types=("StudioNotPublished",),
    ),
    ErrorRule(
        "agent_unavailable",
        404,
        "This agent cannot be opened here",
        "The agent is not in the Agent Registry of this environment, or it is registered but not "
        "live or not runnable in this app. Nothing was sent to it.",
        f"Please open the Agents page and choose a live agent. If this agent should be available, "
        f"please ask {ADMIN} to check its registry entry (status and runtime).",
        categories=("agent_unavailable",),
    ),
    ErrorRule(
        "agent_stopped",
        409,
        "This agent is stopped",
        "An administrator stopped this agent, or it is paused, so it makes no model calls at the moment. Nothing was sent "
        "to it.",
        "Please ask an administrator of your organization to resume it (Agent Registry, the agent's Gateway access).",
        types=("AgentStopped",),
        categories=("agent_stopped",),
    ),
    ErrorRule(
        "model_unavailable",
        502,
        "The model service did not respond",
        "The AI model behind this feature could not be reached or returned an error, so no answer "
        "was produced. Nothing was saved from this attempt.",
        "Please try again, or choose another model if one is offered. If the problem continues, "
        f"please let {ADMIN} know that the model endpoint may be down.",
        retryable=True,
        patterns=(r"ENDPOINT_NOT_FOUND", r"endpoint .* (not ready|scaling|not found)", r"serving endpoint"),
        types=("ModelInvocationError",),
        categories=("not_found", "upstream", "empty_response", "client_init", "bad_request"),
    ),
    ErrorRule(
        "tool_unavailable",
        502,
        "A data tool did not respond",
        "One of the tools the assistant uses (claims lookup, knowledge search or Genie) did not "
        "answer, so the reply could not be completed.",
        f"Please try again in a moment. If it continues, please let {ADMIN} know.",
        retryable=True,
        types=("McpError", "KnowledgeError"),
        categories=("genie", "unknown_tool"),
    ),
    ErrorRule(
        "timed_out",
        504,
        "This is taking longer than expected",
        "The request did not finish in time. It may still complete in the background; nothing was lost.",
        "Please wait a moment and refresh. On a cold start the first request can take a minute.",
        retryable=True,
        patterns=(r"timed? ?out", r"deadline exceeded", r"ReadTimeout"),
        types=("TimeoutError",),
        categories=("timeout",),
    ),
    ErrorRule(
        "service_unreachable",
        503,
        "A service could not be reached",
        "The app could not connect to a service it depends on. Nothing was changed.",
        f"Please try again shortly. If it continues, please contact {ADMIN}.",
        retryable=True,
        patterns=(
            r"connection (refused|reset|aborted)",
            r"name or service not known",
            r"temporary failure in name resolution",
            r"max retries exceeded",
        ),
        types=("ConnectionError",),
        categories=("connection",),
    ),
    ErrorRule(
        "not_published",
        409,
        "No published version yet",
        "This prompt does not have a published (@champion) version, so there is nothing approved to "
        "run. This is expected until a version has been reviewed and published.",
        "Please review a version in the Prompt Registry and publish it, or try a version that is in "
        "development instead.",
        patterns=(r"alias not set", r"no @?champion", r"champion (alias )?(is )?(unset|not set)"),
    ),
    ErrorRule(
        "prompt_registry",
        502,
        "The prompt registry did not respond as expected",
        "The prompt registry (MLflow in Unity Catalog) could not complete this request. Nothing was changed.",
        f"Please try again in a moment. If it continues, please let {ADMIN} know.",
        retryable=True,
        types=("PromptRegistryError",),
    ),
    ErrorRule(
        "configuration",
        500,
        "The app is not fully configured",
        "A setting this feature needs is missing or invalid, so it cannot run in this environment.",
        f"Please contact {ADMIN} and mention the reference below.",
        types=("ConfigurationError",),
    ),
)

FALLBACK = ErrorRule(
    "unexpected",
    500,
    "Something went wrong on our side",
    "The app ran into an unexpected problem while handling your request. Nothing was changed.",
    "Please try again. If it happens again, please contact your workspace administrator and "
    "mention the reference below.",
    retryable=True,
)


def _chain(exc: BaseException) -> Iterable[BaseException]:
    seen: set[int] = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        yield exc
        exc = exc.__cause__ or exc.__context__


class ErrorCatalog:
    """Classifies failures into user-facing notices (ordered rules, first match wins)."""

    def __init__(self, rules: Iterable[ErrorRule] = RULES, fallback: ErrorRule = FALLBACK):
        self._rules = tuple(rules)
        self._fallback = fallback

    def rule_for(
        self,
        exc: BaseException | None = None,
        *,
        text: str = "",
        category: str | None = None,
        type_names: Iterable[str] = (),
    ) -> ErrorRule:
        """``type_names``: the class names of an error raised elsewhere (a worker, Q11), matched like ``exc``'s."""
        chain = list(_chain(exc)) if exc is not None else []
        haystack = " | ".join([text, *(f"{type(e).__name__}: {e}" for e in chain)])
        type_names = {cls.__name__ for e in chain for cls in type(e).__mro__} | set(type_names)
        categories = {c for c in [category, *(getattr(e, "category", None) for e in chain)] if c}
        for rule in self._rules:
            if rule.matches(haystack, type_names, categories):
                return rule
        return self._fallback

    def classify(
        self,
        exc: BaseException | None = None,
        *,
        text: str = "",
        category: str | None = None,
        reference: str | None = None,
        type_names: Iterable[str] = (),
    ) -> UserFacingError:
        rule = self.rule_for(exc, text=text, category=category, type_names=type_names)
        # an access refusal may say more to whoever may know it (PersonInOtherOrg names the org to superadmins)
        message = getattr(exc, "notice_message", None) if type(exc).__module__.startswith(EXPECTED_REFUSALS) else None
        return UserFacingError(
            rule.code,
            rule.status,
            rule.title,
            message or rule.message,
            rule.action,
            rule.retryable,
            reference or new_reference(),
        )


def new_reference() -> str:
    return uuid.uuid4().hex[:8]


CATALOG = ErrorCatalog()


def notice_for_code(code: str, reference: str = "") -> dict | None:
    """The catalogued notice of a code kept on a record (a job's ``notice_code``, Q5), as the UI's ``Notice``; None for
    a code the catalogue does not know. ``reference`` is what the log lines carry for it (the job ID)."""
    rule = next((r for r in RULES if r.code == code), None)
    if rule is None:
        return None
    return asdict(
        UserFacingError(rule.code, rule.status, rule.title, rule.message, rule.action, rule.retryable, reference)
    )


def feature_disabled_error(feature: str, reference: str = "") -> UserFacingError:
    """The notice for an API route whose feature is switched off (ADR-027): not a failure of the system."""
    return UserFacingError(
        code="feature_disabled",
        status=404,
        title="This feature is turned off",
        message=f"The '{feature}' feature is not enabled in this environment.",
        action="Ask the administrator to enable it (docs/feature-flags.md).",
        retryable=False,
        reference=reference,
    )


def install_error_handlers(
    app, logger: logging.Logger | logging.LoggerAdapter, catalog: ErrorCatalog = CATALOG
) -> None:
    """Every unhandled exception and every 5xx HTTPException answers with a catalogued notice.

    4xx HTTPExceptions raised on purpose (validation, not found) keep their own wording; a 5xx
    one is worded from its cause (the endpoint's status code is kept). The log line carries the reference, the
    code and the exception type (with traceback), never the request body."""
    from fastapi import HTTPException, Request
    from fastapi.responses import JSONResponse

    def keep_details(request: Request, exc: BaseException, err: UserFacingError, with_traceback: bool) -> None:
        """Admin error details by reference (AC7): kept in memory, opened only with error.details.view."""
        store = getattr(request.app.state, "error_details", None)
        if store is None:
            return
        ctx = getattr(request.state, "access", None)
        try:
            store.record(
                err.reference,
                exc,
                code=err.code,
                status=err.status,
                method=request.method,
                path=request.url.path,
                org_id=getattr(ctx, "org_id", None),
                principal_id=ctx.principal.principal_id if ctx else None,
                with_traceback=with_traceback,
            )
        except Exception:  # details are a help, never a second failure
            logger.warning("error_details_not_kept", extra={"reference": err.reference})

    def respond(request: Request, exc: BaseException, err: UserFacingError) -> JSONResponse:
        if err.status < 500 and type(exc).__module__.startswith(EXPECTED_REFUSALS):
            # an expected refusal (not signed in, role, separation of duties, an upgrade that cannot change): no
            # traceback, warning only
            logger.warning(
                "api_request_refused",
                extra={
                    "reference": err.reference,
                    "error_code": err.code,
                    "error_type": type(exc).__name__,
                    "path": request.url.path,
                },
            )
            keep_details(request, exc, err, with_traceback=False)
            return JSONResponse(err.body(), status_code=err.status)
        logger.error(
            "api_request_failed",
            exc_info=exc,
            extra={
                "reference": err.reference,
                "error_code": err.code,
                "error_type": type(exc).__name__,
                "path": request.url.path,
            },
        )
        keep_details(request, exc, err, with_traceback=True)
        return JSONResponse(err.body(), status_code=err.status)

    @app.exception_handler(HTTPException)
    async def _http(request: Request, exc: HTTPException):
        if exc.status_code < 500:
            return JSONResponse(
                {"detail": exc.detail}, status_code=exc.status_code, headers=getattr(exc, "headers", None)
            )
        cause = exc.__cause__ or exc.__context__
        err = catalog.classify(cause or exc, text=str(exc.detail))
        # the endpoint chose the status on purpose (e.g. 502 = upstream); the catalogue gives the words
        return respond(request, exc, replace(err, status=exc.status_code))

    @app.exception_handler(Exception)
    async def _any(request: Request, exc: Exception):
        return respond(request, exc, catalog.classify(exc))


def chat_error_event(
    catalog: ErrorCatalog,
    *,
    exc: BaseException | None = None,
    category: str | None = None,
    text: str = "",
    type_names: Iterable[str] = (),
) -> dict:
    """An SSE ``error`` event with the catalogued notice (raw text is not forwarded)."""
    err = catalog.classify(exc, text=text, category=category, type_names=type_names)
    return {"type": "error", "category": category or err.code, **{k: v for k, v in asdict(err).items()}}
