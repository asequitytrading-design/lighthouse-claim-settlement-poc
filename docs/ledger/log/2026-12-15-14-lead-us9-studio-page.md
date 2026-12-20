# 2026-12-15 (Lead: US9 studio page)

- Scorers: **Draft with the studio** (chat beside an editable draft) and **Change with the studio**. Datasets: the studio
  proposes records in the sample review and for a saved dataset. Nothing is saved or picked by the studio.
- `POST /api/scorers/validate` also returns the file as fields, so the page can edit it part by part.
- Checked in Chrome with access enforced and `claims-medium`: scorers with the published prompt; records with version 1 on
  a separate test server, because `studio_dataset_draft` still waits for a person's approval. Not run on Databricks.
