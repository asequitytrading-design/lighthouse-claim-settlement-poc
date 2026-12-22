# Prompt for Genie: deploy the Lighthouse app on the client workspace

Copy everything below the line into Genie (Databricks Assistant) on the client's Azure Virtual Desktop,
after downloading the branch `env-config` from GitHub as a ZIP and unzipping it to a new folder
(delete the previous folder first). Fill in the three `<...>` values in the first block yourself.

---

You are deploying an existing, already-working app (the Lighthouse claims copilot) to a Databricks App in this
workspace. The project folder is `<path to the unzipped folder>`. Follow the steps in order, run each command
yourself, show me the output, and stop and report at the first failure instead of working around it.

**Values for this environment (do not store them anywhere except where a step says so)**
- Workspace URL: `<https://...cloud.databricks.com, no trailing slash>`
- Databricks CLI profile for this workspace: `<profile name>`
- Environment name: `dev` (the file `config/environments/dev.yaml`; it is already filled in except the host)

**Rules**
- Change only what a step tells you to change. In particular: do not edit anything under `src/`, `resources/`,
  `databricks.yml`, `notebooks/` or `config/profiles/` by hand, and do not edit files that start with
  `# GENERATED`. All per-environment values live in `config/environments/dev.yaml`; the generated files
  (`config/workspace.yaml`, `.databricks/bundle/dev/variable-overrides.json`, `resources/generated/lakebase.yml`,
  the settings block of `notebooks/08_client_setup_standalone.py`) are produced from it by
  `scripts/lh_env.py`, with the catalog, warehouse ID and Lakebase project from `config/environments/dev.local.yaml`
  (on the VM it comes with the release zip). If a value is wrong, fix `dev.yaml` or `dev.local.yaml`, never the generated file.
- Never print or store a token or secret. Use the CLI profile for authentication.
- No Docker, no Kong, no gateway here. The app calls Databricks serving endpoints directly.
- Do not run `databricks bundle destroy`, delete the app, or drop schemas or tables.

**Step 1. Check the tools.** Run `python --version` (3.10 or newer), `databricks --version` (1.24 or newer)
and `databricks auth profiles`. Confirm the profile above is valid with
`databricks current-user me --profile <profile>`. Run `pip install pyyaml` if `import yaml` fails.
Check whether Node.js exists: `node --version` and `npm --version`.

**Step 2. Set the workspace host (the only edit).** Open `config/environments/dev.yaml` and replace
`host: <workspace-host>` with the workspace URL above (keep the comment out of the value, no trailing slash).
Nothing else in that file changes unless a later step proves a value wrong.

**Step 3. Validate and render.**
```
python scripts/lh_env.py --env dev check
python scripts/lh_env.py --env dev render
```
`check` must print `OK`. `render` writes the generated files; report which files it wrote. Then open
`config/workspace.yaml` and confirm `host:` is the real URL.

**Step 4. Build the UI (required: the app has no UI without it).** The folder
`apps/lighthouse_demo/web/dist` must exist and contain `index.html` and an `assets` folder with a `.js` and a
`.css` file. If it does not:
```
cd apps/lighthouse_demo/web
npm ci
npm run build
cd ../../..
```
If Node.js or npm is not available, or the build fails, stop and tell me the exact error. Do not continue
without `dist/assets`.

**Step 5. Deploy the bundle.**
```
python scripts/lh_env.py --env dev deploy --profile <profile>
```
This renders again, then runs `databricks bundle validate -t dev` and `databricks bundle deploy -t dev`.
If validate fails, show the full message and the line it points to; the usual causes are a variable that is
empty in `variable-overrides.json`, a catalog or warehouse the identity cannot use, or a serving endpoint
name that does not exist (check Serving > endpoints). Do not edit `databricks.yml` or `resources/`.

**Step 6. Apply the database migrations (before the new code serves traffic).** Import
`notebooks/08_client_setup_standalone.py` into the workspace as a notebook and run it on serverless compute
(or `databricks bundle run` is not needed for this). Its settings cell is generated from `dev.yaml` and must
show the real host (not `<FILL>`). Report the final results table. Steps for embeddings (platform verify
steps 5 and 6) are expected to be accepted as WARN; every other step must be OK or SKIPPED.

**Step 7. Start the app and verify.**
```
databricks bundle summary -t dev --profile <profile>
databricks apps start lighthouse-demo-dev --profile <profile>
databricks apps get lighthouse-demo-dev --profile <profile>
databricks apps logs lighthouse-demo-dev --profile <profile>
```
The app must reach `RUNNING`. Open the app URL: the Lighthouse page must load (not a blank page and not 404).
Open `<app url>/api/health/deep` (signed in): expect JSON with `"profile":"databricks-serving"` and `"workspace_auth":"ok"`.
Grant the app's service principal what the platform needs if the health or prompts page reports missing
access: `PYTHONPATH=src python -m lighthouse_poc.cli --profile databricks-serving platform app grants --help` shows the
options (the notebook's last cells do this when `AFTER_DEPLOY` is true).

**Step 8. Report.** Reply with: the output of `lh_env.py check`, the files `render` wrote, whether `dist/assets`
existed or was built, the `bundle deploy` result, the notebook 08 results table, the app status, and the
`/api/health/deep` JSON. If anything failed, give the full error text, the step number, and what you already tried.
Do not summarise errors: paste them, so they can be fixed in the repository.
