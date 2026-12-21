// Roadmap pages (docs/ledger.md, "Framework roadmap"): what the platform is growing into, shown
// during demos. Every page carries a "coming soon / work in progress" banner and its previews are
// static illustrations stamped "Preview · not live"; nothing here calls the backend.
import { ReactNode } from "react";
import { ArrowRight, Check, Construction } from "lucide-react";
import Page, { Card } from "./Page";
import { Badge } from "./ui";
import type { View } from "./Sidebar";

export type RoadmapView = "environments";
type Link = { label: string; view: View };
type Feature = { title: string; roadmap: string; summary: string; capabilities: string[]; today: Link[]; preview?: ReactNode };

function Preview({ children }: { children: ReactNode }) {
  return (
    <div className="relative rounded-xl border border-dashed border-line bg-sunken/40 p-4 overflow-hidden">
      <div className="absolute top-2 right-2 z-10">
        <Badge tone="warn">Preview · not live</Badge>
      </div>
      <div className="opacity-90 pointer-events-none select-none">{children}</div>
    </div>
  );
}

const FEATURES: Record<RoadmapView, Feature> = {
  environments: {
    title: "Environments & promotion",
    roadmap: "R9 · R10 · R5",
    summary:
      "Artifacts move dev → UAT → production with their versions, evidence and approvals. Dev can start from a synthetic starter use case; UAT and production hold the client's data only. When a golden set changes after an approval, the published version is flagged for re-evaluation.",
    capabilities: [
      "Promotion bundles: use case + prompt scorers + golden set version + approved prompt or agent version",
      "Gates per environment: an evaluation in the target environment, then an approval there",
      "Seeding policy: synthetic starter bundle on dev only; UAT/prod start empty (structures and common prompt scorers)",
      "Golden-set governance: a published version approved on an older golden version is flagged, with one-click re-evaluation",
      "Audit trail across environments; rollback to the previous approved version",
    ],
    today: [
      { label: "Review & publish in one environment", view: "registry" },
      { label: "Golden dataset versions", view: "datasets" },
    ],
    preview: (
      <div className="flex flex-col md:flex-row items-stretch gap-2">
        {[
          { env: "dev", items: ["claim_intake_triage · prompt v2 ✓", "golden set v3", "synthetic starter bundle"], tone: "ok" },
          { env: "UAT", items: ["prompt v2 · evaluation READY 93%", "awaiting approval (reviewer)", "client test data v1"], tone: "warn" },
          {
            env: "production",
            items: ["prompt v1 (published)", "golden set v2 → changed: re-evaluate", "client data only"],
            tone: "accent",
          },
        ].map((e, i) => (
          <div key={e.env} className="flex items-center gap-2 flex-1">
            <div className="flex-1 rounded-lg border border-line bg-panel p-3">
              <div className="flex items-center justify-between">
                <span className="font-medium uppercase text-xs tracking-wide">{e.env}</span>
                <Badge tone={e.tone}>{["build", "verify", "serve"][i]}</Badge>
              </div>
              <ul className="text-xs mt-2 space-y-0.5">
                {e.items.map((t) => (
                  <li key={t}>• {t}</li>
                ))}
              </ul>
            </div>
            {i < 2 && <ArrowRight size={16} className="text-muted shrink-0 hidden md:block" />}
          </div>
        ))}
      </div>
    ),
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
        {f.preview && (
          <div className="space-y-4 min-w-0">
            <Preview>{f.preview}</Preview>
          </div>
        )}
        <div className={f.preview ? "space-y-4" : "contents"}>
          <Card className="p-4">
            <div className="text-sm font-medium mb-2">What it will do</div>
            <ul className="space-y-1.5 text-sm">
              {f.capabilities.map((c) => (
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
              {f.today.map((l) => (
                <button
                  key={l.label}
                  onClick={() => onView(l.view)}
                  className="w-full text-left text-sm text-accent underline underline-offset-2 hover:no-underline flex items-center gap-1"
                >
                  {l.label} <ArrowRight size={12} />
                </button>
              ))}
            </div>
          </Card>
        </div>
      </div>
    </Page>
  );
}
