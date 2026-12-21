// Models → Upgrade readiness: a planned feature shown as a preview with sample data.
// Use case: a model the agents depend on is retired or replaced. The platform finds every agent and
// use case pinned to it, evaluates a replacement on the same prompts and golden sets, sends the result
// through the human review gate and rolls the new route out through Kong with a way back.
// Nothing here calls the API: every value is sample data, named after this platform's own models,
// prompts and golden sets so the flow reads like the real one. The buttons are disabled.
import { ReactNode } from "react";
import { ArrowRight, Check, Construction, Lock } from "lucide-react";
import { Card } from "./Page";
import { Badge, btn, usePagination } from "./ui";
import type { View } from "./Sidebar";

type Go = (view: View, parts?: string[]) => void;
const th = "text-left font-medium px-3 py-2 whitespace-nowrap";
const td = "px-3 py-2 align-top";

const CURRENT = { key: "medium", service: "system.ai.qwen35-122b-a10b", route: "Kong · medium" };
const CANDIDATE = { key: "alt-qwen-next", service: "system.ai.qwen3-next-80b-a3b-instruct", route: "Kong · alt-qwen-next" };

const AFFECTED = [
  {
    agent: "Claims Copilot (handoff drafts)",
    prompt: "claim_settlement_review",
    version: "v4 · published",
    env: "dev",
    owner: "Claims AI team",
    golden: "claim_settlement_review_golden",
    cases: 6,
    current: "READY",
    candidate: "READY",
    note: "No regression",
  },
  {
    agent: "Claim intake triage",
    prompt: "claim_intake_triage",
    version: "v2 · published",
    env: "dev",
    owner: "Intake team",
    golden: "claim_intake_triage_golden",
    cases: 14,
    current: "READY",
    candidate: "NEEDS REVIEW",
    note: "1 case regressed (missing-document flag); prompt adaptation v3 drafted",
  },
  {
    agent: "Evidence request letters",
    prompt: "claim_evidence_request",
    version: "v2 · published",
    env: "dev",
    owner: "Claims AI team",
    golden: "claim_evidence_request_golden",
    cases: 6,
    current: "READY",
    candidate: "READY",
    note: "No regression",
  },
];

const COMPARE: { measure: string; kind: string; current: string; candidate: string; gate: ReactNode }[] = [
  {
    measure: 'Non-decision boundary (benefit_determination = "Not determined")',
    kind: "hard gate",
    current: "6 / 6",
    candidate: "6 / 6",
    gate: <b>Required: all cases</b>,
  },
  {
    measure: "Output schema and required fields",
    kind: "hard gate",
    current: "6 / 6",
    candidate: "6 / 6",
    gate: <b>Required: all cases</b>,
  },
  { measure: "Rubric score (deterministic, weighted)", kind: "rubric", current: "0.86", candidate: "0.89", gate: "Compared case by case" },
  {
    measure: "LLM judges on judge (correctness, guidelines)",
    kind: "judge",
    current: "0.81",
    candidate: "0.84",
    gate: "Judge stays on a different model family",
  },
  { measure: "Combined review score", kind: "verdict", current: "0.84 · READY", candidate: "0.87 · READY", gate: "Threshold 0.80" },
  { measure: "p95 latency", kind: "gateway", current: "9.8 s", candidate: "6.1 s", gate: "Against the use case's target" },
  { measure: "Cost per 1,000 requests", kind: "rate card", current: "$0.42", candidate: "$0.31", gate: "From config/model_pricing.yaml" },
];

const STEPS: [string, boolean][] = [
  ["Notice received", true],
  ["Agents and use cases found", true],
  ["Replacement evaluated", true],
  ["Owner review and approval", false],
  ["Canary through Kong", false],
  ["Old route retired", false],
];

const CAPABILITIES = [
  "Records lifecycle notices per model (deprecation, retirement date, replacement) in the model catalog",
  "Finds every agent, published prompt, environment and owner that depends on the model through its gateway route",
  "Runs the replacement on the same prompts, tools and golden sets, unchanged, with the same prompt scorers",
  "Shows the comparison per use case and per case; a single score never hides a regressed case",
  "Sends prompt adaptations through the Prompt Registry as new versions with their own evaluation",
  "Records the decision with the evidence (model, route, prompt version, golden dataset, prompt scorers, run, reviewer)",
  "Moves traffic through Kong in steps (10% → 50% → 100%) and keeps the old route until the cutoff for rollback",
];

function Section({ n, title, children, right }: { n: number; title: string; children: ReactNode; right?: ReactNode }) {
  return (
    <Card className="overflow-hidden">
      <div className="px-4 pt-3 pb-2 flex items-center gap-2">
        <span className="text-xs text-muted w-5">{n}</span>
        <div className="font-medium">{title}</div>
        <div className="ml-auto">{right}</div>
      </div>
      {children}
    </Card>
  );
}

const verdictTone = (v: string) => (v === "READY" ? "ok" : v === "NEEDS REVIEW" ? "warn" : "bad");

export default function ModelUpgrade({ go }: { go?: Go }) {
  const { visible, control } = usePagination(AFFECTED);
  const soon = "Available when this feature ships";
  return (
    <div className="space-y-4">
      <div className="rounded-xl border border-warn/40 bg-warn/10 px-4 py-3 flex items-start gap-3">
        <Construction size={20} className="text-warn shrink-0 mt-0.5" />
        <div>
          <div className="font-medium text-warn">Planned · coming soon</div>
          <div className="text-sm">
            Upgrade readiness: when a model is retired or replaced, find every agent and use case that depends on it, evaluate the
            replacement on the same golden sets, approve it through the review gate and roll it out through Kong. This tab shows{" "}
            <b>sample data</b>; nothing on it is live.
          </div>
        </div>
      </div>

      <div className="grid grid-cols-2 xl:grid-cols-4 gap-3">
        {[
          ["Model with a notice", CURRENT.key, "retirement notice (sample)"],
          ["Agents and use cases affected", "3", "all pinned through one Kong route"],
          ["Replacement candidate", CANDIDATE.key, "same family, catalog status: candidate"],
          ["Evaluation evidence", "2 of 3 READY", "1 needs review: prompt adaptation"],
        ].map(([label, value, note]) => (
          <Card key={label} className="p-4">
            <div className="text-xs text-muted">{label}</div>
            <div className="text-lg font-semibold mt-1 truncate" title={value}>
              {value}
            </div>
            <div className="text-xs text-muted mt-0.5">{note}</div>
          </Card>
        ))}
      </div>

      <Section n={1} title="Lifecycle notice and impact" right={<Badge tone="warn">Migration required</Badge>}>
        <div className="px-4 pb-2 text-sm">
          <b>{CURRENT.key}</b> <span className="text-muted">({CURRENT.service})</span>: the provider announced its retirement
          <span className="text-muted"> · sample notice, cutoff 2027-03-31</span>
        </div>
        <div className="overflow-x-auto scrollbar-thin">
          <table className="w-full text-sm">
            <thead className="text-xs text-muted">
              <tr>
                <th className={th}>Agent / use case</th>
                <th className={th}>Published prompt</th>
                <th className={th}>Environment</th>
                <th className={th}>Owner</th>
                <th className={th}>Current route</th>
                <th className={th}>Status</th>
              </tr>
            </thead>
            <tbody>
              {visible.map((a) => (
                <tr key={a.prompt} className="border-t border-line">
                  <td className={`${td} font-medium`}>{a.agent}</td>
                  <td className={td}>
                    {a.prompt} <span className="text-muted">{a.version}</span>
                  </td>
                  <td className={td}>{a.env}</td>
                  <td className={td}>{a.owner}</td>
                  <td className={`${td} whitespace-nowrap`}>{CURRENT.route}</td>
                  <td className={td}>
                    <Badge tone="warn">Affected</Badge>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="px-3 pb-2">{control}</div>
      </Section>

      <Section n={2} title="Replacement candidate, baseline kept fixed">
        <div className="px-4 pb-4 grid md:grid-cols-2 gap-4 text-sm">
          <div className="space-y-1.5">
            <div>
              <span className="text-muted">Candidate model:</span> <b>{CANDIDATE.key}</b>{" "}
              <span className="text-muted">({CANDIDATE.service})</span>
            </div>
            <div>
              <span className="text-muted">Route:</span> {CANDIDATE.route}, next to the current route
            </div>
            <div>
              <span className="text-muted">Judge:</span> judge (unchanged; a different model family)
            </div>
          </div>
          <div className="space-y-1.5">
            <div>Same published prompts, tools, output schema and evaluation specs; only the model changes.</div>
            <div className="text-muted">
              If a use case regresses, adapt the prompt as a new version in the Prompt Registry and evaluate that version on its own.
            </div>
            <div className="flex flex-wrap gap-2 pt-1">
              <button disabled title={soon} className={`${btn.primary} opacity-50 cursor-not-allowed`}>
                <Lock size={14} /> Run side-by-side evaluation
              </button>
              <button disabled title={soon} className={`${btn.secondary} opacity-50 cursor-not-allowed`}>
                <Lock size={14} /> Draft prompt adaptation
              </button>
            </div>
          </div>
        </div>
      </Section>

      <Section n={3} title="Evaluation evidence per use case" right={<span className="text-xs text-muted">sample results</span>}>
        <div className="overflow-x-auto scrollbar-thin">
          <table className="w-full text-sm">
            <thead className="text-xs text-muted">
              <tr>
                <th className={th}>Use case</th>
                <th className={th}>Golden set</th>
                <th className={th}>{CURRENT.key}</th>
                <th className={th}>{CANDIDATE.key}</th>
                <th className={th}>Finding</th>
              </tr>
            </thead>
            <tbody>
              {AFFECTED.map((a) => (
                <tr key={a.golden} className="border-t border-line">
                  <td className={`${td} font-medium`}>{a.prompt}</td>
                  <td className={td}>
                    {a.golden} <span className="text-muted">· {a.cases} cases</span>
                  </td>
                  <td className={td}>
                    <Badge tone={verdictTone(a.current)}>{a.current}</Badge>
                  </td>
                  <td className={td}>
                    <Badge tone={verdictTone(a.candidate)}>{a.candidate}</Badge>
                  </td>
                  <td className={`${td} text-muted`}>{a.note}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="px-4 pt-3 pb-1 text-xs text-muted">
          claim_settlement_review in detail: same cases, prompt, tools and prompt scorers for both models
        </div>
        <div className="overflow-x-auto scrollbar-thin">
          <table className="w-full text-sm">
            <thead className="text-xs text-muted">
              <tr>
                <th className={th}>Measure</th>
                <th className={th}>Kind</th>
                <th className={th}>{CURRENT.key}</th>
                <th className={th}>{CANDIDATE.key}</th>
                <th className={th}>Gate / reading</th>
              </tr>
            </thead>
            <tbody>
              {COMPARE.map((c) => (
                <tr key={c.measure} className="border-t border-line">
                  <td className={td}>{c.measure}</td>
                  <td className={`${td} text-muted whitespace-nowrap`}>{c.kind}</td>
                  <td className={`${td} whitespace-nowrap`}>{c.current}</td>
                  <td className={`${td} whitespace-nowrap`}>{c.candidate}</td>
                  <td className={`${td} text-muted`}>{c.gate}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="px-4 py-3 text-xs text-muted">The verdict is evidence for a human reviewer, never an approval.</div>
      </Section>

      <div className="grid xl:grid-cols-2 gap-4">
        <Section n={4} title="Human review and release decision">
          <div className="px-4 pb-4 text-sm space-y-3">
            <ol className="flex flex-wrap gap-2">
              {STEPS.map(([s, done]) => (
                <li
                  key={s}
                  className={`inline-flex items-center gap-1 rounded-md border px-2 py-1 text-xs ${done ? "border-ok/40 bg-ok/10 text-ok" : "border-line text-muted"}`}
                >
                  {done && <Check size={12} />}
                  {s}
                </li>
              ))}
            </ol>
            <div className="text-muted">
              The owner of each affected use case approves the new model with the evidence bound to the decision: model, Kong route, prompt
              version, golden set, prompt scorers, evaluation run, reviewer and rationale. An author never approves their own change.
            </div>
            <div className="flex flex-wrap gap-2">
              <button disabled title={soon} className={`${btn.approve} opacity-50 cursor-not-allowed`}>
                <Lock size={14} /> Approve for canary
              </button>
              <button disabled title={soon} className={`${btn.secondary} opacity-50 cursor-not-allowed`}>
                <Lock size={14} /> Request changes
              </button>
            </div>
          </div>
        </Section>
        <Section n={5} title="Controlled rollout and rollback">
          <ol className="px-4 pb-4 text-sm space-y-1.5 list-decimal list-inside">
            <li>The current route stays pinned while the candidate is reviewed.</li>
            <li>After approval, Kong sends a small share of traffic (10%) to the new route.</li>
            <li>Quality, hard gates, tool errors, latency and cost are watched on Observability.</li>
            <li>Traffic grows (50% → 100%) only while the agreed thresholds hold.</li>
            <li>The old route stays available for rollback until the retirement cutoff, then is removed.</li>
          </ol>
        </Section>
      </div>

      <div className="grid md:grid-cols-2 gap-4">
        <Card className="p-4">
          <div className="text-sm font-medium mb-2">What it will do</div>
          <ul className="space-y-1.5 text-sm">
            {CAPABILITIES.map((c) => (
              <li key={c} className="flex gap-2">
                <Check size={14} className="text-muted shrink-0 mt-0.5" />
                <span>{c}</span>
              </li>
            ))}
          </ul>
        </Card>
        <Card className="p-4">
          <div className="text-sm font-medium mb-2">Available today</div>
          <div className="space-y-1">
            {(
              [
                ["Compare two evaluation runs", "evals"],
                ["Review & publish a prompt version", "review"],
                ["Model routes on the AI Gateway", "gateway"],
                ["Calls, latency and cost per model", "observability"],
              ] as [string, View][]
            ).map(([label, view]) => (
              <button
                key={label}
                onClick={() => go?.(view)}
                className="w-full text-left text-sm text-accent underline underline-offset-2 hover:no-underline flex items-center gap-1"
              >
                {label} <ArrowRight size={12} />
              </button>
            ))}
          </div>
          <div className="text-xs text-muted mt-3">
            Today the same check is possible by hand: run <code>lighthouse eval</code> with the candidate model on each golden set, compare
            the runs, and record the decision with <code>lighthouse promote</code>.
          </div>
        </Card>
      </div>
      <div className="text-xs text-muted">
        All model notices, results, latencies and costs on this tab are sample data. Real retirement dates and model IDs come from the
        provider.
      </div>
    </div>
  );
}
