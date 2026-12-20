# 2026-12-18 (Lead: X-49 sideways bars)

- `Bars` (Dashboard.tsx) takes `sideways`: every chart whose bars are names (Calls by model and status, tokens, latency and cost by model, cost by purpose, calls by use case on Observability; tokens, response time and organizations on Home) lies on its side, names on their own line, long ones cut with the full name on hover and in *Show as table*. Charts by day stay upright. **After pulling:** `python3 scripts/setup_local.py`, restart the app.
