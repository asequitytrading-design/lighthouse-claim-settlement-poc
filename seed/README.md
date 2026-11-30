# Seed packs

`seed/demo` is the demo state of our development workspace, carried into a new workspace by the
setup (notebook 00 step 4, or `lighthouse platform seed import`; ADR-024, runbook step 6).

| File | Content |
|---|---|
| `manifest.json` | format, export time, counts |
| `prompts.json` | every prompt version (template, commit message, tags with the review evidence) and aliases (`@champion`) |
| `datasets.json` | evaluation datasets (current records) |
| `runs.json` | evaluation runs (MLflow params, metrics, tags); traces stay in the source workspace |
| `tables/*.jsonl` | platform rows: evaluation runs and case results, release decisions, dataset change log and version snapshots, app settings; usage history (imported only with `--include-usage`) |

Rules:
- Generated, not hand-edited: `lighthouse --profile databricks platform seed export --prefix <source prefix> --include-usage`, then commit.
- Names are placeholders (`@@CATALOG@@.@@PREFIX@@lighthouse`, `@@APP@@`, `@@EXPERIMENT@@`) resolved on import.
- No people and no workspace identifiers: e-mails become `@@SOURCE_USER@@` (imported as `lighthouse-seed`); the export refuses to write a pack that still holds one.
- Synthetic data only, like everything in this POC.
