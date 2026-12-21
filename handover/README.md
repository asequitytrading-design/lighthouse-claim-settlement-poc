# Hand-over material

- `copilot/`: the agent kit for the client's repository (X-52). `scripts/build_handover.py` puts these files at the
  root of the hand-over zip. Keep it in step with `CLAUDE.md` and `.claude/skills/` (`docs/rules/team-workflow.md`, *Copilot kit*).
- `releases/`: hand-over zips as given to the client, built by `scripts/build_handover.py` (scanned: no people,
  workspace identifiers or internal material). Each is built from the commit named in its `RELEASE_NOTES.md`.
