# 2026-12-17 (Lead: X-44 shared prompts)

- **Who sees a prompt** (ADR-043, revision 0033): its owner and the people it is shared with; organization admins, reviewers and platform roles see all. *Share*: inside as Can view or Can edit (a person or everyone), outside as Can view only. *Clone*: a use case and prompt of one's own, with the golden dataset only inside the organization.
- New: `access/sharing.py`, `api/prompt_sharing.py`, `PromptSharing.tsx`, permissions `prompt.view.all`, `prompt.share`, `prompt.owner.assign`, command `lighthouse platform prompts assign-owner`. A list or route that names a prompt filters with `scope.sees_prompt`, never `scope.owns("prompt", ...)`.
- Fixed on the way: editing a prompt made of chat messages saved them as plain text.
- **After pulling:** `python3 scripts/setup_local.py` (revision 0033; prompts without an owner go to the `ap-developer` persona), then restart the app.
- Checked on a copy of the local data as five people. Not checked: Databricks, a screen reader.
