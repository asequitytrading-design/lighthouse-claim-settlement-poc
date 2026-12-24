# Module: web (`apps/lighthouse_demo/web`)

The React user interface. It talks to the API only over HTTP, through `src/api.ts`.

The project rules in the rules file at the repository root apply here in full. Particular to this module:

- **Nothing outside this folder is imported**; the API is reached only over HTTP (`tests/test_module_boundaries.py`
  checks both, and that every path the client calls exists in `openapi.json`).
- **One view per file.** A large page is a folder (`components/registry/`, `usecases/`, `accessPages/`): a file per
  view or dialog, data loading in hooks, shared types in `shared.ts`; the old `<Page>.tsx` only chooses the view or re-exports.
  Add to the folder, not to the entry file.
- **Logic without React** goes into `src/lib/<name>.ts` with `<name>.test.ts` beside it. Loads that a page may leave
  are cancelled through `lib/abortScope.ts`, many loads at once are queued with `lib/loadQueue.ts`, and a new page is
  loaded with `components/LazyPage.tsx`.
- **No `setInterval`:** a page follows work through the job feed (`lib/jobFeed.ts`) or `usePolling`.
- **Type what the server answers** in `src/api.ts` as it really is (a value that can be missing or empty says so); no
  `any` for an answer.
- **Request bodies use the API's types**: `send<"ModelName">(...)` and `RequestBody<"ModelName">` in `src/api.ts`, from
  `src/generated/openapi.ts`. That file is generated from `openapi.json` by `npm run api:types` (also the first step
  of `npm run build`): never edit it by hand, commit it as built.
- **Shared parts** from `src/components/ui.tsx` (`btn`, `Pagination`, `ErrorNotice`, `Badge`, `IconButton`) and
  `src/components/a11y.tsx`; colours only from the tokens in `src/index.css`; WCAG 2.1 AA; verb-first sentence-case
  labels; every list paginated; whatever retires, deletes or revokes asks first with `ConfirmDialog`.
- People read the product name from `src/brand.tsx`; visible text never names the project's internal name.

Checks for a change here: `npx tsc --noEmit -p .`, `npm run lint` (no errors), `npm test`, `npm run build`, and `npm run a11y`
against the local app for visible changes.
