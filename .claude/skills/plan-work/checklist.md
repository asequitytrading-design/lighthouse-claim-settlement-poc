# What planners miss (used by /plan-work)

Raise what applies; for the rest, say nothing. The rules themselves are in `docs/rules/engineering.md`.

## Purpose
- [ ] Who uses it, how often, and what they do today without it.
- [ ] The smallest version that helps; what is left out on purpose, and where it is written down.
- [ ] Platform first: works for more than claims, in life and medical insurance; no use case in shared names or texts.
- [ ] It prepares and informs; no part of it decides a claim or replaces a person's approval.

## Access
- [ ] Who may see, start, change, approve and undo it; which permission; which existing role gets it.
- [ ] A new role or platform permission: what else does it open? Platform roles reach every organization.
- [ ] What another organization sees (nothing: 404), and whether a platform-wide thing belongs in Platform Team.
- [ ] May the author approve their own work?

## Data
- [ ] New tables or columns, history, who changed it; the revision number and the order in which revisions merge.
- [ ] What happens to existing rows, to the seed pack and to a running installation while old and new code meet.
- [ ] Two people changing the same thing at once; half of a change failing.
- [ ] A decision about one thing stored on another thing: does it block or change that other thing?

## Behaviour
- [ ] What is slow becomes a job: its limits, cancel, failure, and what a person sees meanwhile.
- [ ] Every way to do the same thing follows the rule: page, API, CLI, job, agent.
- [ ] Failure of the store, the gateway or a model: what still works, and what the person is told.
- [ ] Rules that can stop something in use: start by warning, then enforce; and a way back.
- [ ] Retire, delete, withdraw: what relies on it (`/impact`).
- [ ] An import: template, preview, faulty rows explained, the same file twice.

## Outside
- [ ] Works on Postgres and Databricks; no new vendor-only capability; differences only in configuration.
- [ ] Answers we wait for (client, licence, another team): which items really need them?
- [ ] What must not be public in this repository.

## Work split
- [ ] Every item is useful or testable by itself and has one owner; the first item of each owner can start now.
- [ ] Two owners do not edit the same file at the same time; the API between them is written in the spec.
- [ ] Open board items (bugs, design debt) that must come first are named as prerequisites, or that they need not.
- [ ] The load is fair; who takes over when an item grows.
- [ ] Measures of success (KPI), demo script, and what has to be shown on a real environment.
