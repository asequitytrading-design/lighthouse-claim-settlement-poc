---
applyTo: "apps/lighthouse_demo/web/**"
---
These files belong to the **web** module. Follow `apps/lighthouse_demo/web/AGENTS.md` and the rules file at the
repository root. Above all: the API only over HTTP through `apps/lighthouse_demo/web/src/api.ts`, request bodies typed with
`send<"ModelName">(...)`; never edit `apps/lighthouse_demo/web/src/generated/` by hand (`npm run api:types` regenerates it); shared parts from
`apps/lighthouse_demo/web/src/components/ui.tsx`; colours only from the tokens in `apps/lighthouse_demo/web/src/index.css`; WCAG 2.1 AA.
