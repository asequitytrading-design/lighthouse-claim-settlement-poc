# 2026-12-17 (Lead: X-45 dataset templates)

- *Upload sample* offers a template per format (CSV, JSON, JSONL) with two example records made for the chosen use case: its inputs, output fields, guidelines, facts and case ID (`dataset_template.py`). Records that still hold the example text are not picked in the review.
- A clone made outside the organization no longer takes the field descriptions along; names of inputs and output fields still come, because the prompt is tested by them (ADR-043). Prompt scorers are not copied, inside or outside.
- **After pulling:** `python3 scripts/setup_local.py` (UI build), then restart the app. No revision.
