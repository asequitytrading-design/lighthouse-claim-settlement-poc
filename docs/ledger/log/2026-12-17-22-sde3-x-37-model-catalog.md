# 2026-12-17 (SDE3: X-37 model catalog)

- **Model catalog** (Operate, below Model Management): every model with its role, status, gateway route, price and calls, and an **alias**, display name and description that org admins edit (*Edit*, *History*). Developers and the superadmin read; reviewers and viewers do not see the page. Switch: feature `model_catalog`.
- The table `model_alias` (SCD2) holds every version with who and when; the newest is shown. `config/model_aliases.yaml` follows the table: a save writes both, an edit of the file is applied by `lighthouse platform models sync`, `models aliases export` writes the file from the table. `Profile.model` resolves an alias at run time, so agents, the Playground, evaluations, chat and `lighthouse eval --model <alias>` accept it.
- Who acted is the person's e-mail in `created_by`, `updated_by` and `retired_by` (models, agents, prompts, use cases, prompt releases); ownership checks keep the principal ID. The e-mail is not written to the YAML file unless `rules.write_changed_by` is true (the repository holds no e-mails).
- **After pulling:** `python3 scripts/setup_local.py` (revision 0027).
- Checked on the local stack and Postgres. Not checked: Databricks (migrations 0019-0021 and 0027, the primary-key changes), the page in a browser by a second person.
