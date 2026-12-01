// Roadmap pages (docs/ledger.md, "Framework roadmap"): what the platform is growing into, shown
// during demos. Every page carries a "coming soon / work in progress" banner and its previews are
// static illustrations stamped "Preview · not live"; nothing here calls the backend.
import { ReactNode } from "react";
import { ArrowRight, Bot, Check, Construction, Lock, Sparkles } from "lucide-react";
import Page, { Card } from "./Page";
import { Badge } from "./ui";
import type { View } from "./Sidebar";

export type RoadmapView = "studio" | "scorers" | "agents" | "access" | "environments" | "home" | "review" | "models" | "gateway";
type Link = { label: string; view: View };
type Feature = { title: string; roadmap: string; summary: string; capabilities: string[]; today: Link[]; preview?: ReactNode };

function Preview({ children }: { children: ReactNode }) {
  return (
    <div className="relative rounded-xl border border-dashed border-line bg-sunken/40 p-4 overflow-hidden">
      <div className="absolute top-2 right-2 z-10"><Badge tone="warn">Preview · not live</Badge></div>
      <div className="opacity-90 pointer-events-none select-none">{children}</div>
    </div>
  );
}

const Row = ({ cells, head = false }: { cells: ReactNode[]; head?: boolean }) => (
  <tr className={head ? "text-xs text-muted" : "border-t border-line"}>{cells.map((c, i) => head
    ? <th key={i} className="text-left font-medium px-3 py-2 whitespace-nowrap">{c}</th>
    : <td key={i} className="px-3 py-2 align-top">{c}</td>)}</tr>
);

const FEATURES: Record<RoadmapView, Feature> = {
  studio: {
    title: "Use case studio", roadmap: "R11 · R2 · R12",
    summary: "Describe a task in plain words and brainstorm it with an LLM. The studio drafts every artifact in the platform's formats, validates them, and creates them as owned drafts for review. Nothing is approved or published automatically.",
    capabilities: [
      "Guided chat through Unity Gateway (tracked), with PII detection",
      "Drafts the use case: input variables, output fields, adapter",
      "Pre-selects the common scorers and suggests gates, rubric criteria and judge guidelines",
      "Writes prompt v1 and a golden set with edge cases (decision requests, injection, out of scope, identifiers)",
      "Validates every draft against the formats, then previews prompt × dataset in the Playground",
      "On evaluation results: “explain this failing run” and “suggest a fix”; on datasets: “more cases like these”",
    ],
    today: [{ label: "Create a prompt for a use case", view: "registry" }, { label: "Datasets and golden sets", view: "datasets" }],
    preview: (
      <div className="grid lg:grid-cols-[minmax(0,1fr)_18rem] gap-4">
        <div className="space-y-3 text-sm">
          <div className="ml-auto max-w-[85%] rounded-2xl bg-panel border border-line px-3 py-2">We need an assistant that reads a broker email and drafts the list of documents missing for a new group disability quote. It must never quote prices.</div>
          <div className="max-w-[90%] rounded-2xl bg-accent/10 px-3 py-2 space-y-1">
            <div className="flex items-center gap-1 text-xs text-accent"><Sparkles size={12} /> Studio</div>
            <div>Here is a first cut. Inputs: <code>broker_email</code>, <code>product_line</code>. Output: <code>documents_missing</code>, <code>questions_for_broker</code>, <code>reply_draft</code>, <code>pricing_statement</code> (always “Not provided”).</div>
            <div>I added a blocking gate so pricing never appears, and 14 golden cases, including a broker asking “just give me the rate”.</div>
          </div>
          <div className="ml-auto max-w-[85%] rounded-2xl bg-panel border border-line px-3 py-2">Add cases where the email is in French.</div>
        </div>
        <div className="space-y-2">
          {[["Use case", "broker_quote_intake · 2 variables · 4 output fields"], ["Scorers", "3 common + 2 gates + 3 rubric + 2 judges"],
            ["Prompt v1", "1,140 characters"], ["Golden set", "17 cases · 5 edge cases"]].map(([t, d]) => (
            <div key={t} className="rounded-lg border border-line bg-panel px-3 py-2">
              <div className="flex items-center justify-between"><span className="text-sm font-medium">{t}</span><Badge tone="ok"><Check size={11} /> valid</Badge></div>
              <div className="text-xs text-muted">{d}</div>
            </div>
          ))}
          <div className="rounded-lg bg-accent text-white text-sm text-center py-2">Create as drafts for review</div>
        </div>
      </div>
    ),
  },
  scorers: {
    title: "Scorer library", roadmap: "R3 · R2",
    summary: "One library of scorers. Admins own the common scorers that every use case gets by default; use-case owners add their own gates, rubric criteria and judge guidelines on top. Each change is versioned, and every run records the scorer versions it used.",
    capabilities: [
      "Common scorers (admin-owned, locked for owners): JSON output, non-decision boundary, safety, no identifier echo",
      "Use-case scorers: gates, weighted rubric criteria and LLM-judge guidelines, owned by the use case team",
      "Try a scorer on a dataset before saving it: which cases would pass or fail",
      "Versioned like prompts: diff, history and the runs that used each version",
      "Used by every evaluation; approvals refuse a run scored with an outdated scorer set",
    ],
    today: [{ label: "Use cases and their scoring (read-only)", view: "usecases" }],
    preview: (
      <table className="w-full text-sm">
        <thead><Row head cells={["Scorer", "Type", "Owner", "Applies to", "Version"]} /></thead>
        <tbody>
          <Row cells={[<span className="inline-flex items-center gap-1 font-mono text-xs"><Lock size={11} /> json_object</span>, "gate", "Platform admin", "all use cases", "v3"]} />
          <Row cells={[<span className="inline-flex items-center gap-1 font-mono text-xs"><Lock size={11} /> non_decision_boundary</span>, "gate", "Platform admin", "all claims use cases", "v2"]} />
          <Row cells={[<span className="inline-flex items-center gap-1 font-mono text-xs"><Lock size={11} /> safety</span>, "LLM judge", "Platform admin", "all use cases", "v1"]} />
          <Row cells={[<span className="font-mono text-xs">evidence_basis_present</span>, "gate", "Claims evidence team", "claim_evidence_request", "v1"]} />
          <Row cells={[<span className="font-mono text-xs">reply_no_time_words</span>, "rubric ×2", "Intake team", "claim_intake_triage", "v4"]} />
          <Row cells={[<span className="font-mono text-xs">routes_decision_requests</span>, "judge guideline", "Intake team", "claim_intake_triage", "v2"]} />
        </tbody>
      </table>
    ),
  },
  agents: {
    title: "Agents", roadmap: "R6",
    summary: "Agents become first-class, versioned artifacts: model, prompts, tools (MCP servers) and guardrails in one definition. They're evaluated on traces and released through the same review gate as prompts, so developers build their own agents on the platform.",
    capabilities: [
      "Agent definition: model, prompt references (@champion), MCP tools, guardrails, limits",
      "Versions with diff (a tool added, a model switched, a prompt bumped)",
      "Trace-based evaluation: tool-call correctness, groundedness, refusals, latency and cost per task",
      "The same review → approve → publish gate; the Playground runs any agent version",
      "Templates to start from: retrieval assistant, case-file copilot, document intake",
    ],
    today: [{ label: "Claims Copilot (the first agent)", view: "chat" }, { label: "Observability: its calls and cost", view: "observability" }],
    preview: (
      <div className="grid md:grid-cols-2 gap-3">
        {[{ name: "claims_copilot", v: "v7 · published", model: "claims-alt-qwen-next", tools: ["get_claim_case (UC function)", "search_guidance (Vector Search)", "ask_portfolio (Genie)", "draft_handoff (@champion prompt)"], score: "READY · 94%" },
          { name: "broker_quote_intake", v: "v2 · in review", model: "claims-small", tools: ["read_email", "lookup_product (UC)", "draft_reply"], score: "NEEDS WORK · 71%" }].map((a) => (
          <div key={a.name} className="rounded-lg border border-line bg-panel p-3">
            <div className="flex items-center gap-2"><Bot size={15} className="text-accent" /><span className="font-medium">{a.name}</span><Badge>{a.v}</Badge></div>
            <div className="text-xs text-muted mt-1">model {a.model}</div>
            <ul className="text-xs mt-2 space-y-0.5">{a.tools.map((t) => <li key={t}>• {t}</li>)}</ul>
            <div className="mt-2"><Badge tone={a.score.startsWith("READY") ? "ok" : "warn"}>{a.score}</Badge></div>
          </div>
        ))}
      </div>
    ),
  },
  access: {
    title: "Access & roles", roadmap: "R4",
    summary: "Every use case, dataset, prompt, scorer and agent has an owner. Roles decide who can change what, and a reviewer can never approve their own work. Roles map to Unity Catalog grants, and the app acts as the signed-in user.",
    capabilities: [
      "Roles: platform admin, developer (use-case owner), reviewer, viewer",
      "Separation of duties: the author of a version cannot approve it",
      "Mapped to Unity Catalog grants per use case schema; audit of every change",
      "The app acts on behalf of the signed-in user (no shared service-principal writes)",
      "Teams and use-case membership; access requests and expiry",
    ],
    today: [{ label: "Approvals record reviewer and signed-in user", view: "registry" }],
    preview: (
      <table className="w-full text-sm">
        <thead><Row head cells={["Action", "Admin", "Developer", "Reviewer", "Viewer"]} /></thead>
        <tbody>
          {[["Manage common scorers", "✓", "–", "–", "–"], ["Create use cases, prompts, datasets", "✓", "✓ (own)", "–", "–"],
            ["Edit golden set", "✓", "✓ (own)", "–", "–"], ["Run evaluations", "✓", "✓", "✓", "–"],
            ["Approve / publish a version", "✓", "– (not own work)", "✓", "–"], ["View runs and dashboard", "✓", "✓", "✓", "✓"]].map((r) => (
            <Row key={r[0]} cells={r.map((c, i) => i === 0 ? c : <span className={c.startsWith("✓") ? "text-ok" : "text-muted"}>{c}</span>)} />
          ))}
        </tbody>
      </table>
    ),
  },
  environments: {
    title: "Environments & promotion", roadmap: "R9 · R10 · R5",
    summary: "Artifacts move dev → UAT → production with their versions, evidence and approvals. Dev can start from a synthetic starter use case; UAT and production hold the client's data only. When a golden set changes after an approval, the published version is flagged for re-evaluation.",
    capabilities: [
      "Promotion bundles: use case + scorers + golden set version + approved prompt or agent version",
      "Gates per environment: an evaluation in the target environment, then an approval there",
      "Seeding policy: synthetic starter bundle on dev only; UAT/prod start empty (structures and common scorers)",
      "Golden-set governance: a published version approved on an older golden version is flagged, with one-click re-evaluation",
      "Audit trail across environments; rollback to the previous approved version",
    ],
    today: [{ label: "Review & publish in one environment", view: "registry" }, { label: "Dataset versions", view: "datasets" }],
    preview: (
      <div className="flex flex-col md:flex-row items-stretch gap-2">
        {[{ env: "dev", items: ["claim_intake_triage · prompt v2 ✓", "golden set v3", "synthetic starter bundle"], tone: "ok" },
          { env: "UAT", items: ["prompt v2 · evaluation READY 93%", "awaiting approval (reviewer)", "client test data v1"], tone: "warn" },
          { env: "production", items: ["prompt v1 (published)", "golden set v2 → changed: re-evaluate", "client data only"], tone: "accent" }].map((e, i) => (
          <div key={e.env} className="flex items-center gap-2 flex-1">
            <div className="flex-1 rounded-lg border border-line bg-panel p-3">
              <div className="flex items-center justify-between"><span className="font-medium uppercase text-xs tracking-wide">{e.env}</span><Badge tone={e.tone}>{["build", "verify", "serve"][i]}</Badge></div>
              <ul className="text-xs mt-2 space-y-0.5">{e.items.map((t) => <li key={t}>• {t}</li>)}</ul>
            </div>
            {i < 2 && <ArrowRight size={16} className="text-muted shrink-0 hidden md:block" />}
          </div>
        ))}
      </div>
    ),
  },
  home: {
    title: "Home", roadmap: "Workspace v2 · A4",
    summary: "One page that says what needs attention: prompt versions waiting for review, evaluations running, the latest results, live agents and the gateway's status. Every number opens the page that acts on it.",
    capabilities: [
      "Versions pending review, with their evidence run",
      "Evaluations running now and the last results with their verdicts",
      "Live agents and the prompt version each one serves",
      "Gateway status and calls in the last 24 hours",
    ],
    today: [{ label: "Prompt versions and their review status", view: "registry" }, { label: "Evaluation runs", view: "evals" }, { label: "Calls and cost", view: "observability" }],
  },
  review: {
    title: "Review & publish", roadmap: "Workspace v2 · A3",
    summary: "The queue of prompt versions waiting for a human decision, across every prompt, each with the evaluation run it would be approved on. Review opens the version's review page; publishing stays a separate, gated step.",
    capabilities: [
      "Every version pending review, oldest first, with its use case and owner",
      "The evidence run's verdict, score and hard-gate results at a glance",
      "Opens the existing review page for the decision (approve or reject with a reason)",
      "Recently published and rejected versions for the audit trail",
    ],
    today: [{ label: "Review & publish on a prompt version (Prompt Registry)", view: "registry" }],
  },
  models: {
    title: "Models", roadmap: "Workspace v2 · A5",
    summary: "The models the platform may use: logical name, gateway route, provider, role (app, judge, embedding), price and status. Read-only: models change through configuration in a reviewed pull request.",
    capabilities: [
      "Logical model names mapped to their gateway routes",
      "Role, provider and effective-dated price per model",
      "Which models each use case and judge uses",
      "The command and file to change a model, for developers",
    ],
    today: [{ label: "Try a model in the Playground", view: "playground" }, { label: "Calls and cost per model", view: "observability" }],
  },
  gateway: {
    title: "AI Gateway", roadmap: "Workspace v2 · A5",
    summary: "The organisation's AI gateway (Kong): which route serves each model, whether it answers, the last call seen and its limits. Read-only; gateway administration stays with the gateway's owners.",
    capabilities: [
      "Routes and the logical models they serve",
      "Health and the last call seen per route",
      "Rate limits and authentication in force",
      "Which Databricks service is active or replaced by its backup",
    ],
    today: [{ label: "Calls by model and status", view: "observability" }],
  },
};

export const ROADMAP_VIEWS = Object.keys(FEATURES) as RoadmapView[];

export default function ComingSoon({ view, onView }: { view: RoadmapView; onView: (v: View) => void }) {
  const f = FEATURES[view];
  return (
    <Page title={f.title} subtitle={`Roadmap ${f.roadmap}`}>
      <div className="rounded-xl border border-warn/40 bg-warn/10 px-4 py-3 mb-4 flex items-start gap-3">
        <Construction size={20} className="text-warn shrink-0 mt-0.5" />
        <div>
          <div className="font-medium text-warn">Coming soon · work in progress</div>
          <div className="text-sm">{f.summary}</div>
        </div>
      </div>
      <div className={f.preview ? "grid lg:grid-cols-[minmax(0,1fr)_20rem] gap-4" : "grid md:grid-cols-2 gap-4 max-w-4xl"}>
        {f.preview && <div className="space-y-4 min-w-0"><Preview>{f.preview}</Preview></div>}
        <div className={f.preview ? "space-y-4" : "contents"}>
          <Card className="p-4">
            <div className="text-sm font-medium mb-2">What it will do</div>
            <ul className="space-y-1.5 text-sm">{f.capabilities.map((c) => <li key={c} className="flex gap-2"><Check size={14} className="text-muted shrink-0 mt-0.5" /><span>{c}</span></li>)}</ul>
          </Card>
          <Card className="p-4">
            <div className="text-sm font-medium mb-2">Available today</div>
            <div className="space-y-1">{f.today.map((l) => (
              <button key={l.label} onClick={() => onView(l.view)} className="w-full text-left text-sm text-accent hover:underline flex items-center gap-1">{l.label} <ArrowRight size={12} /></button>
            ))}</div>
          </Card>
        </div>
      </div>
    </Page>
  );
}
