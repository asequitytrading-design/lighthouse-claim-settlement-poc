# 2026-11-30 (night: merges #14-#15, dev deploy, hand-over zip v2)

- #14 merged and deployed to dev (`demo_env.py up --deploy`, warm-up all ok); the user validated the
  copilot and the setup; app and Lakebase stopped afterwards.
- Hand-over zip v2: built by `scripts/build_handover.py --version v2 --deny ...`. Leaves out LICENSE,
  .gitignore, .github, ledger, assistant files, meeting-summariser scripts/tests and the builder;
  rules as `docs/engineering-guide.md`; person fields in `seed/demo` -> `lighthouse-seed` (reviewer
  names were typed as plain names, which the e-mail rule missed); `RELEASE_NOTES.md`; scan clean;
  unzipped tests 395 passed. User decision: never remove anything from the repository, clean only
  in the zip (CLAUDE.md rule, #15).
- Architecture page committed (#15): solution architecture with animated flows and the Unity AI
  Gateway / Kong toggle, data flow diagram, Delta Lake ER diagram.
