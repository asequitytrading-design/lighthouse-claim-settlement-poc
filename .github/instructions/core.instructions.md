---
applyTo: "src/lighthouse_poc/**/*.py"
---
These files belong to the **core** module (the API folder also follows the API instructions). Follow
`src/lighthouse_poc/AGENTS.md` and the rules file at the repository root. Above all: nothing in core imports
`lighthouse_poc.api` (checked by `lint-imports`); a new package goes into the contract's `source_modules` in
`pyproject.toml`; vendor services only through their ports; typed exceptions and structured logs without prompt text.
