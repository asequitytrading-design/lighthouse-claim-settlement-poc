// The parts of Home that show the platform itself (X-32): what changed and why it matters, and the way a change reaches
// production (everybody). Every number is measured; what the platform does not measure yet (budgets, model retirement
// dates) is not shown. The administrators' charts are in HomeCharts.tsx, loaded only when shown (PF6: the chart
// library stays out of everybody's first load).
import { ArrowRight, CornerUpLeft } from "lucide-react";
import { Card } from "./Page";
import type { View } from "./Sidebar";

export type Signal = {
  key: string;
  level: "attention" | "watch" | "healthy";
  title: string;
  value: string;
  text: string;
  action?: string;
  open?: () => void;
};
export const DAYS = 7;

export function Heading({ eyebrow, title }: { eyebrow: string; title: string }) {
  return (
    <div className="mt-8 mb-3">
      <p className="text-xs font-semibold uppercase tracking-widest text-accent">{eyebrow}</p>
      <h2 className="text-xl font-light mt-0.5">{title}</h2>
    </div>
  );
}

export type ByModel = {
  model_key: string;
  calls: number;
  errors: number;
  input_tokens: number;
  output_tokens: number;
  avg_latency_ms: number;
};
/** A model on which at least one call in ten failed. One slip among few calls is no pattern. */
export const failing = (models: ByModel[] = []) =>
  [...models].filter((m) => m.errors >= 3 && m.errors / m.calls >= 0.1).sort((a, b) => b.errors / b.calls - a.errors / a.calls)[0];
// ------------------------------------------------------------ how a change reaches production
export type Stage = { view: View; title: string; text: string; count?: string | null; show: boolean };
export function ReleaseLoop({ stages, go }: { stages: Stage[]; go: (v: View) => void }) {
  const shown = stages.filter((s) => s.show);
  return (
    <Card className="p-5">
      <ol className="grid gap-x-7 gap-y-3 sm:grid-cols-2 xl:flex">
        {shown.map((s, i) => (
          <li key={s.view} className="relative min-w-0 xl:flex-1">
            <button
              onClick={() => go(s.view)}
              className={`flex flex-col h-full w-full text-left rounded-xl border p-4 hover:border-accent ${s.view === "review" ? "border-accent bg-selected" : "border-line"}`}
            >
              <span className="block text-xs text-muted">{String(i + 1).padStart(2, "0")}</span>
              <span className="block font-medium">{s.title}</span>
              <span className="block text-xs text-muted mt-0.5">{s.text}</span>
              {s.count && <span className="block text-sm font-semibold text-accent mt-2">{s.count}</span>}
            </button>
            {i < shown.length - 1 && (
              <ArrowRight size={16} aria-hidden className="absolute -right-[22px] top-1/2 -mt-2 text-muted max-xl:hidden" />
            )}
          </li>
        ))}
      </ol>
      <p className="mt-4 flex items-center gap-2 text-sm text-muted">
        <CornerUpLeft size={14} aria-hidden className="text-warn" />
        Weak results go back to the prompt; nothing is published without a person's approval.
      </p>
    </Card>
  );
}
