// Developer guide: the `lighthouse` CLI (ADR-006) next to what the app does, with commands
// filled from this app's profile so they can be copied as they are.
import { ReactNode, useEffect, useMemo, useState } from "react";
import { api } from "../api";
import Page, { Card } from "./Page";
import { CodeBlock } from "./ui";

type Cmd = { cmd: string; what: string; ui?: string };
type Section = { id: string; title: string; intro: ReactNode; commands: Cmd[] };

export default function CliGuide() {
  const [ctx, setCtx] = useState<Record<string, string | null>>({});
  const [query, setQuery] = useState("");
  useEffect(() => {
    api
      .cliContext()
      .then(setCtx)
      .catch(() => setCtx({}));
  }, []);
  const p = ctx.profile ?? "databricks";
  const L = `lighthouse --profile ${p}`;
  const prefix = ctx.platform_prefix ?? "dev_<you>_";
  const model = ctx.default_model ?? "medium";

  const sections: Section[] = useMemo(
    () => [
      {
        id: "prompts",
        title: "1 · Prompts: inspect, draft, register",
        intro: (
          <>
            References everywhere: <code>3</code> (version), <code>@champion</code> (published), <code>latest</code>, or{" "}
            <code>file:draft.txt</code> (an unregistered draft, labelled <code>draft-&lt;sha&gt;</code>; drafts are never approved).
          </>
        ),
        commands: [
          { cmd: `${L} prompt list`, what: "Versions with created date, aliases, review decision and change note.", ui: "Prompt Registry" },
          {
            cmd: `${L} prompt show @champion`,
            what: "Metadata and template of one reference (here: the published version).",
            ui: "Version → Template / Details",
          },
          {
            cmd: `${L} prompt show 4 --template-only > draft.txt`,
            what: "Start a draft from a version (edit the file afterwards).",
            ui: "New version (editor)",
          },
          { cmd: `${L} prompt diff 3 4`, what: "Sentence diff between two references (--by line for line diff).", ui: "Version → Compare" },
          {
            cmd: `python scripts/register_prompt.py --profile ${p} --template draft.txt --change-note "What changed"`,
            what: "Register the draft as the next version (immutable; starts as pending review).",
            ui: "New version → Register version",
          },
        ],
      },
      {
        id: "try",
        title: "2 · Try a prompt on one case",
        intro: <>Quick manual check on a single case before running the whole golden set. Tracked like every other call.</>,
        commands: [
          { cmd: `${L} cases`, what: "Cases of the golden set (IDs to use with try)." },
          {
            cmd: `${L} try --prompt file:draft.txt --case CSET-STD-001 --model alt-qwen-next`,
            what: "Run a draft (or any reference) on one case and show the contract checks.",
            ui: "Playground (published prompts only)",
          },
          {
            cmd: `${L} try --case CSET-LTD-002`,
            what: "Without --prompt: the published version (@champion); fails closed when nothing is published.",
          },
        ],
      },
      {
        id: "eval",
        title: "3 · Evaluate on the golden set",
        intro: (
          <>
            Hard gates (any failure blocks) + weighted rubric + LLM judges → one review score and a verdict: READY FOR HUMAN REVIEW, NEEDS
            WORK or BLOCKED. The verdict is evidence, never an approval. Each run is recorded in MLflow and Unity Catalog.
          </>
        ),
        commands: [
          {
            cmd: `${L} eval --prompt 4`,
            what: `Full evidence run of version 4 with the profile's model (${model}) and judge.`,
            ui: "Run evaluation → Full evidence",
          },
          {
            cmd: `${L} eval --prompt 4 --model alt-qwen-next`,
            what: "Same golden set, another governed model (model switching / decommissioning checks).",
            ui: "Run evaluation → Model under test",
          },
          {
            cmd: `${L} eval --prompt file:draft.txt --no-judges`,
            what: "Fast deterministic check of a draft while iterating (no judges; draft runs cannot be approved).",
            ui: "Run evaluation → Quick check (registered versions)",
          },
          {
            cmd: `${L} eval --prompt 4 --baseline @champion --baseline-optional`,
            what: "Evaluate a candidate and the published version and print per-case deltas.",
            ui: "Evaluations → Compare",
          },
          {
            cmd: `${L} eval --config <config_id>`,
            what: "Run a saved configuration: exactly its golden dataset version, prompt scorers, prompt versions and models.",
            ui: "Use cases → Configurations → Run evaluation",
          },
          { cmd: `${L} eval --prompt 4 --limit 2 --json`, what: "First 2 cases only, machine-readable output (CI, scripts)." },
        ],
      },
      {
        id: "review",
        title: "4 · Review, approve, publish",
        intro: (
          <>
            The review gate binds a decision to one evaluation run: same version, finished, READY FOR HUMAN REVIEW, every hard gate passing,
            scored with the current spec. The record goes to the MLflow run, the prompt version tags and Unity Catalog; only then does{" "}
            <code>@champion</code> move.
          </>
        ),
        commands: [
          {
            cmd: `${L} promote --prompt 4 --run <run_id> --reviewer "Name, role" --rationale "What you checked" --dry-run`,
            what: "Show the evidence checks without writing anything.",
            ui: "Review & publish → Evidence checks",
          },
          {
            cmd: `${L} promote --prompt 4 --run <run_id> --reviewer "Name, role" --rationale "What you checked"`,
            what: "Approve and publish (moves @champion; the previous version is kept for rollback).",
            ui: "Approve and publish",
          },
          {
            cmd: `${L} promote --prompt 4 --run <run_id> --reviewer "Name, role" --rationale "Why not" --reject`,
            what: "Record a rejection (needs only a matching run).",
            ui: "Review & publish → Reject",
          },
        ],
      },
      {
        id: "platform",
        title: "5 · Platform (Unity Catalog, models, usage)",
        intro: (
          <>
            Schema changes only through Alembic revisions; a new environment gets its models and prices from{" "}
            <code>config/model_catalog.yaml</code> and <code>config/model_pricing.yaml</code>; later changes are made in Model Management.
          </>
        ),
        commands: [
          {
            cmd: `${L} platform verify --prefix ${prefix}`,
            what: "End-to-end check: migrations, catalog, gateway, knowledge, vectors, views.",
          },
          { cmd: `${L} platform db current --prefix ${prefix}`, what: "Applied schema revision (history / sql / upgrade for the rest)." },
          {
            cmd: `${L} platform models sync --prefix ${prefix}`,
            what: "Merge the model list and rate card into the catalog tables.",
            ui: "Observability → Rate card",
          },
          {
            cmd: `${L} platform usage sync --prefix ${prefix}`,
            what: "Copy new gateway usage rows for the dashboard (also an hourly job).",
            ui: "Observability",
          },
          {
            cmd: `${L} platform genie ensure --prefix ${prefix}`,
            what: "Find or create the claims Genie space (portfolio questions in the copilot).",
          },
        ],
      },
    ],
    [L, p, prefix, model],
  );

  const q = query.trim().toLowerCase();
  const shown = sections
    .map((s) => ({ ...s, commands: s.commands.filter((c) => !q || `${c.cmd} ${c.what} ${c.ui ?? ""}`.toLowerCase().includes(q)) }))
    .filter((s) => s.commands.length);

  return (
    <Page title="Developer guide" subtitle="Do the same from the command line">
      <div className="grid lg:grid-cols-[minmax(0,1fr)_20rem] gap-4">
        <div className="space-y-4 min-w-0">
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search commands (e.g. eval, diff, promote)"
            aria-label="Search commands (e.g. eval, diff, promote)"
            className="w-full rounded-lg border border-line bg-bg px-3 py-2 text-sm outline-none focus:border-accent/60"
          />
          {shown.map((s) => (
            <Card key={s.id} className="p-4">
              <div className="font-medium mb-1" id={s.id}>
                {s.title}
              </div>
              <div className="text-sm text-muted mb-3">{s.intro}</div>
              <div className="space-y-3">
                {s.commands.map((c) => (
                  <div key={c.cmd}>
                    <div className="flex items-baseline justify-between gap-3 mb-1">
                      <div className="text-sm">{c.what}</div>
                      {c.ui && <div className="text-xs text-accent whitespace-nowrap">In the app: {c.ui}</div>}
                    </div>
                    <CodeBlock code={c.cmd} />
                  </div>
                ))}
              </div>
            </Card>
          ))}
          {shown.length === 0 && <div className="text-sm text-muted">No command matches “{query}”.</div>}
        </div>
        <div className="space-y-4">
          <Card className="p-4 text-sm space-y-2">
            <div className="font-medium">Set up once</div>
            <CodeBlock
              code={`python3.12 -m venv .venv && source .venv/bin/activate
pip install -e ".[platform,app]"
databricks auth login --profile lighthouse
export DATABRICKS_CONFIG_PROFILE=lighthouse`}
            />
            <div className="text-xs text-muted">
              Profile values used here: profile <b>{p}</b>, prompt <b>{ctx.prompt_short ?? "–"}</b> in schema <b>{ctx.schema ?? "–"}</b>,
              platform prefix <b>{prefix}</b>. Set the same environment as <code>apps/lighthouse_demo/run_local.sh</code>{" "}
              (LIGHTHOUSE_SCHEMA, LIGHTHOUSE_PLATFORM_PREFIX) or pass <code>--env KEY=VALUE</code>.
            </div>
          </Card>
          <Card className="p-4 text-sm">
            <div className="font-medium mb-2">The release flow</div>
            <ol className="list-decimal pl-5 space-y-1 text-muted">
              <li>
                <span className="text-ink">Draft</span>: edit a file, <code>try</code> / <code>eval --no-judges</code> on <code>file:</code>
              </li>
              <li>
                <span className="text-ink">Register</span>: new immutable version (pending review)
              </li>
              <li>
                <span className="text-ink">Evaluate</span>: full run on the golden set
              </li>
              <li>
                <span className="text-ink">Review</span>: evidence checks on a READY run
              </li>
              <li>
                <span className="text-ink">Approve + publish</span>: <code>@champion</code> moves; copilot, try and Playground use it
              </li>
              <li>
                <span className="text-ink">Observe</span>: Dashboard (calls, cost, latency per model)
              </li>
            </ol>
          </Card>
          <Card className="p-4 text-sm">
            <div className="font-medium mb-2">Good to know</div>
            <ul className="list-disc pl-5 space-y-1 text-muted">
              <li>
                Add <code>-v</code> for structured JSON logs (with tracebacks).
              </li>
              <li>
                <code>eval</code> exits 1 when the verdict is BLOCKED (fails a CI job).
              </li>
              <li>Logs never hold claim narratives or secrets.</li>
              <li>Live run scores come from MLflow; this app shows the same runs.</li>
            </ul>
          </Card>
        </div>
      </div>
    </Page>
  );
}
