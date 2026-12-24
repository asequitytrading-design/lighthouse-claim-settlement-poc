# Implementation plan: model management (MM1 to MM24)

**Status:** agreed for planning 2026-12-23. What is built, and *Done when*, is in `docs/spec-model-management.md`; this file
says in which order, by whom, and what can go wrong. The Work board has the status.

## Waves

| Wave | TL | SDE3 | At the end, people can |
|---|---|---|---|
| 1 | **MM1** notices | **MM2** who depends on a model | record that a model ends and see what is affected |
| 2 | **MM8** register | **MM13** shared CSV reading while MM8 is built, then **MM9** CSV import | keep the list of allowed models, by hand or by file, in `warn` |
| 3 | **MM10** assessment | **MM11** council page, then **MM14** its scorecards | assess a model and decide on one page; then `enforce` |
| 4 | **MM3** side-by-side evaluation | **MM4** evidence view | compare a replacement on their own prompts |
| 5 | **MM5** decision, switch, rollback | **MM6** finish the page (after MM5) | replace a model from notice to retirement |
| Later | MM7 gradual traffic (DevOps, after AG13) | | |

**Part C** (compare and recommend, planned 2026-12-25):

| Wave | TL | SDE3 | FSD | At the end, people can |
|---|---|---|---|---|
| 6 | **MM16** model that answered | **MM15** models that are ending (after X-124) | | publish nothing on a model about to end |
| 7 | **MM17** comparison: core and API | (MM11, MM4, MM14, MM6 come first) | **MM18** dialog and table (after MM4) | compare models on their prompts and agents on demand |
| 8 | **MM22** a model ends (after MM20) | **MM20** recommended model | | get a suggestion at once when a provider ends a model |
| 9 | **MM19** regular comparisons | | | choose a frequency by its cost |
| Later | MM21 other suggestions | | | |

MM22 comes before MM19 because an end date cannot wait; a frequency can. PF8 (P0) goes before all of the TL's items. If nobody
has the FSD role when MM17 is merged, the Lead gives MM18 to the SDE3. MM24 (contract prices) is the Lead's.

The Lead does the interviews during waves 1 to 3 and enters the result as MM12.

**Needed from the Lead's items:** X-87 before MM10 and MM3; X-80, X-89 and X-91 before MM5. If they are late, waves 1 and 2
are not affected; MM10 can start with its screening and add golden sets last.

## Steps inside an item

1. Contract first: request and answer models, routes in `permissions.py`, `openapi.json`, a fixture. Push the draft pull
   request, so the other developer builds on it.
2. Revision with offline-SQL and Postgres tests, then the core service with its rules, then routes and notices, then the UI.
3. Run the flow twice on the local stack, once with its failure path; then `scripts/check_before_pr.py`.

One item is one pull request. If MM8 or MM10 grows beyond what a teammate can review in one sitting, ask the Lead for
a second row on the board.

## Who works where

| Area | TL | SDE3 |
|---|---|---|
| Core | `platform/model_register/` (register, policy, assessment), `platform/model_upgrades/` | `csv_file.py`, `ModelDependents`, comparison of cases |
| API | `model_register.py`, `model_assessments.py`, `model_upgrades.py` | import, export and decision routes in files of their own |
| Web | `ModelNotice.tsx`, `ModelRegister.tsx`, parameters | `ModelUpgrade.tsx`, `ModelImport.tsx`, `ModelCouncil.tsx` |

Part C: the TL has `platform/model_comparisons/` and `api/model_comparisons.py`; the recommendation (MM20) is a file of its own in that
package, by the SDE3; the FSD has `ModelComparison.tsx`. MM15 changes `release.py` and `model_dependents.py`, which MM5 and X-124
change too, so it starts after X-124 and merges `dev` when MM5 is in. Revisions merge in the order 0049, 0050, 0051.

The tabs in `PlatformPages.tsx` are the one shared place: MM8 adds *Register* and the empty *Council* entry, so MM11 does not
touch it. Revisions merge in the order 0038, 0039, 0040, 0041; whoever merges out of order renumbers.

## Bringing it into an environment

1. Deploy with the register in `off`; apply the revisions with or before the code.
2. The model council gets its role in Platform Team; the environment's own list is imported by CSV.
3. Add the catalog models the environment will use, each with register entry, version and platform, and choose the default,
   judge (another family than the default) and embeddings model from the list. Another embeddings model needs a new index.
4. Switch to `warn`, look at what would be refused, and correct it. The doctor must be green.
5. Switch to `enforce`. Way back: `warn` or `off` in the configuration; no data changes.
6. Part C: enter the contract prices (MM24) and set the cost limit before the first comparison; the frequency stays off until an
   admin picks one. Way back: frequency off and cost limit 0, then nothing starts without a person.

## Risks

| Risk | What we do |
|---|---|
| `enforce` stops an agent nobody thought of | `warn` first; *Who depends on it* (MM2); doctor check |
| The council role opens other organizations' work | Role counts in Platform Team only (MG-D5), with a test for it |
| A few test cases are taken for a certification | Said on the page; no overall score (MG-D10, MG-D11) |
| Assessments cost more than expected | Number of calls and estimated cost before the start; job limits |
| The council needs other parameters than ours | Parameters are data; interviews run in parallel (MM12) |
| No allowed judge of another family in an environment | Quality shows as *missing*; found in step 3 above |
| Comparisons cost more than expected | Estimate with the judge's calls before each start; cost limit for everything without a person; unchanged results are not run again |
| A comparison takes hours on a small worker | One of its evaluations per organization at a time, so people's own still run; progress is shown |
| A small golden set decides between two good models | Number of cases shown, *too few cases* below 10; it is advice (MC-D10) |
| No judge of another family than every model | Those models are left out with the reason (MC-D11) |
| TL has the larger share (MM8, MM10, MM3, MM5) | The Lead looks at it after wave 2; MM10's screening suite can move to the SDE3 |

## Interview guide (model council and enterprise architecture)

1. Which facts or results stop a model at once? Which are only for information?
2. What limits do you use today for quality, speed, cost and errors?
3. Who proposes, who assesses, who signs? How many signatures? Who stands in?
4. Is a model approved once for all, or per use case, kind of data, region or platform?
5. How often is an approval reviewed, and what happens when the date passes?
6. Does a new version of an approved family need a new approval?
7. Which tools, forms and documents do you use now? Which should this replace, and which must it feed?
8. What must a record of a decision hold for an audit, and how long is it kept?
9. Which security tests are done elsewhere, by whom, and can their result be attached?
10. What would make you trust the scorecard, and what would make you ignore it?

## KPIs (defined in `docs/metrics.md` by the items)

Time from proposal to decision; models allowed, waiting and overdue for review; calls refused, or that would be in `warn`;
rows imported and faulty; model upgrade lead time. Part C: published prompts with a current comparison (percent); time from
a notice to a suggestion; cost of comparisons per month against the estimate; recommendations followed.
