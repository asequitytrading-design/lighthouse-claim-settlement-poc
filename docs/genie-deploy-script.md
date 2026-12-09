# Script for Genie Code: deploy Lighthouse as a Databricks App

Give Genie this whole file. Rules for Genie: run steps in order, stop at the first failure,
print the output of each step, never invent a value, never print secrets, and ask the human
only where a step says **HUMAN**. Synthetic data only.

## Values (already decided)

| Name | Value |
|---|---|
| Host | <workspace host> |
| Catalog | <catalog> |
| Schema prefix | <schema prefix> |
| Prompt schema | <prompt schema> |
| Warehouse id | <warehouse id> |
| App name | lighthouse-demo-dev (bundle target `dev`) |
| Experiment | <experiment path> |
| Lakebase | project <lakebase project>, branch production, database <lakebase database> |
| Profile | databricks-serving (direct serving endpoints, no Kong, no gateway) |
| Serving endpoints | claims-small, claims-medium and claims-judge all use `databricks-claude-haiku-4-5` (use a different judge family later) |

## Things a human must do first (Genie cannot)

1. **HUMAN** Make sure `databricks-claude-haiku-4-5` exists on the Serving page and you can query it (Use > Query).
2. Folder `<shared folder>`: created.
3. Catalog `<catalog>`: schema creation allowed.
4. **HUMAN** Provide the built UI. `apps/lighthouse_demo/web/dist/` is gitignored and stays ignored, so a
   git clone or Repos checkout never contains it. Build it where Node exists (`cd apps/lighthouse_demo/web &&
   npm install && npm run build`), then bring the repo into the workspace by folder upload or by the hand-over
   zip (it contains `dist/`), not by git. Do not upload `node_modules/`; the deploy does not need it.
5. Done by the human: serving endpoint (`databricks-claude-haiku-4-5`), the Shared folder, and schema rights in the catalog.
   The pgvector extension is **skipped**: the demo scope does not use it, and notebook 08 has `CREATE_EXTENSION = False`.
   Genie must not try to create it. The Lakebase tab may report the extension as missing; that is expected.

## Steps for Genie

**Step 0: find the serving endpoint to use (do this before anything else).** Do not assume a name.
Run in a notebook cell:

```python
from databricks.sdk import WorkspaceClient
w = WorkspaceClient()
for e in w.serving_endpoints.list():
    print(e.name, "|", e.task, "|", e.state.ready if e.state else "")
```

Rules:
- Keep only endpoints whose task is chat/completions (`llm/v1/chat`) and that are `READY`. Drop embedding models.
- Test each candidate with one tiny call: `w.serving_endpoints.get_open_ai_client().chat.completions.create(model=<name>, messages=[{"role":"user","content":"Say OK"}], max_tokens=5)`.
- If `databricks-claude-haiku-4-5` is in the list and answers, use it. Otherwise use the first candidate that answers.
- Use the chosen name for **all three** roles (claims-small, claims-medium, claims-judge) unless the human names others.
- If the list is empty or every call fails, **stop**. Tell the human: Foundation Model endpoints are not visible
  (not enabled, or no CAN QUERY). Do not use a Unity Gateway service (`catalog.schema.service`): this profile
  calls `<host>/serving-endpoints`, which cannot reach a gateway service.
- Write the chosen name in these places (same value in all): `notebooks/08_client_setup_standalone.py`
  `CONFIG` (`endpoint_small`, `endpoint_medium`, `endpoint_judge`); `config/workspace.yaml` `model_routes`
  (`claims-small`, `claims-medium`, `claims-judge`); `databricks.yml` variables `small_serving_endpoint`,
  `medium_serving_endpoint`, `judge_serving_endpoint`; `config/profiles/databricks-serving.yaml` defaults of
  `SERVING_SMALL_ENDPOINT`, `SERVING_MEDIUM_ENDPOINT`, `SERVING_JUDGE_ENDPOINT`.
- Report the name chosen and the probe answer.

**Step 1: place the repo.** Put the repo in a Workspace folder, e.g. `<shared folder>/lighthouse`.
Confirm `databricks.yml` and `apps/lighthouse_demo/web/dist/index.html` exist there. If `dist/index.html`
is missing (it never comes from git), stop and ask the human (step 4 above). If a Node is available
(`node --version`), Genie may instead run `npm install && npm run build` in `apps/lighthouse_demo/web`.

**Step 2: check the endpoints.** In `notebooks/08_client_setup_standalone.py`, `CONFIG` already has
`endpoint_small`, `endpoint_medium` and `endpoint_judge` set to `databricks-claude-haiku-4-5`, and
`config/workspace.yaml` `model_routes` match. Change all of them together only if the human names other endpoints.

**Step 3: run notebook 08, first pass.** Keep `AFTER_DEPLOY = False`. Run all cells on serverless compute.
Expected: pre-flight lines are OK; schemas, migrations 0001-0009, model catalog and the experiment are
created; the file `.databricks/bundle/dev/variable-overrides.json` is written. If a pre-flight line says
MISSING, copy its request text to the human and stop.

**Step 4: validate the bundle.** In the web terminal (or `%sh` in a notebook), from the repo root:

```
databricks bundle validate -t dev
```

The workspace terminal is already authenticated; do not pass tokens. **HUMAN** picks the profile if one is
requested. Expected: `Validation OK`.

**Step 5: deploy.**

```
databricks bundle deploy -t dev
```

**Step 6: start the app.**

```
databricks bundle run lighthouse_demo -t dev
```

Expected: app `lighthouse-demo-dev` reaches `RUNNING`. Print the app URL.

**Step 7: notebook 08, second pass.** Set `AFTER_DEPLOY = True` and run the cells again. Expected: the app's
service principal receives its grants, demo data is imported, and the smoke checks print OK for the
prompt registry, evaluations, observability, scorers and Lakebase.

**Step 8: verify.** Open `<app url>/api/health`. Expected JSON: `features` shows registry, evals, datasets,
usecases, review, playground, scorers, observability, lakebase, home as true; `lakebase` reports connected.
Then open the app and check: Home, Prompt registry (a prompt with versions), Evaluations (a run with scores),
Observability (including the Lakebase tab).

**Step 9: report.** Reply with a table: step, result, anything skipped and why. Do not claim success for a
step you did not see succeed.

## Known manual items (summary)

| Item | Why Genie cannot do it |
|---|---|
| `<shared folder>` folder | MLflow does not create parent folders |
| Catalog and its CREATE SCHEMA right | Admin grant |
| `dist/` (UI build) | Gitignored; needs Node, which the workspace usually lacks. Upload it or use the zip |

## If a step fails

- Pre-flight MISSING: send the printed request to the workspace admin.
- `bundle validate` errors: usually a missing variable; re-run notebook 08 step 3 to rewrite the overrides file.
- App starts but `/api/health` shows migrations behind: re-run notebook 08 first pass, then restart the app.
- Model call fails: the endpoint name is wrong or the app's service principal lacks CAN_QUERY; check the app resources.

Not yet proven on the client workspace; this script has not been run end to end.
