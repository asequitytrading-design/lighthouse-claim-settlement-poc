// The parts of Home that show the platform itself (X-32): what changed and why it matters, the charts behind it
// (administrators), and the way a change reaches production (everybody). Every number is measured; what the
// platform does not measure yet (budgets, model retirement dates) is not shown.
import { ReactNode } from "react";
import { ArrowRight, CircleCheck, CornerUpLeft, TriangleAlert } from "lucide-react";
import { fmt, Org } from "../api";
import { Bars, ChartCard, ChartTable, HighlightBars } from "./Dashboard";
import { Card } from "./Page";
import { Badge, btn } from "./ui";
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
const LEVEL = {
  attention: { name: "Attention", tone: "text-warn" },
  watch: { name: "Watch", tone: "text-accent" },
  healthy: { name: "Healthy", tone: "text-ok" },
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

type ByModel = { model_key: string; calls: number; errors: number; input_tokens: number; output_tokens: number; avg_latency_ms: number };
/** A model on which at least one call in ten failed. One slip among few calls is no pattern. */
export const failing = (models: ByModel[] = []) =>
  [...models].filter((m) => m.errors >= 3 && m.errors / m.calls >= 0.1).sort((a, b) => b.errors / b.calls - a.errors / a.calls)[0];
const short = (n: string) => (n.length > 16 ? `${n.slice(0, 15)}…` : n);
const compact = (n: number) => Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 }).format(n);

export function Pulse({
  data,
  signals,
  go,
  children,
}: {
  data: any;
  signals: Signal[];
  go: (v: View, parts?: string[]) => void;
  children?: ReactNode;
}) {
  const models: ByModel[] = data?.by_model ?? [];
  const bad = failing(models);
  const top = [...models].sort((a, b) => b.input_tokens + b.output_tokens - a.input_tokens - a.output_tokens)[0];
  const rows = models
    .map((m) => ({ model: m.model_key, calls: m.calls, tokens: m.input_tokens + m.output_tokens }))
    .sort((a, b) => a.calls - b.calls)
    .slice(-6);
  const measure = bad ? "calls" : "tokens";
  const lead = bad ?? top;
  return (
    <div className="grid xl:grid-cols-[4fr_3fr] gap-6 items-start">
      <div className="min-w-0 space-y-4">
        <Card className="p-6">
          {!lead ? (
            <p className="text-sm text-muted">No model was called in the last {DAYS} days.</p>
          ) : (
            <div className="grid md:grid-cols-2 gap-6">
              <div className="min-w-0">
                {bad ? (
                  <Badge tone="warn">
                    <TriangleAlert size={12} aria-hidden /> High priority
                  </Badge>
                ) : (
                  <Badge tone="accent">Most used</Badge>
                )}
                <h3 className="text-xl font-light mt-3 break-words">
                  {bad ? "Failed calls on" : "Tokens used by"} {lead.model_key}
                </h3>
                <p className={`text-3xl font-semibold mt-1 ${bad ? "text-warn" : "text-accent"}`}>
                  {bad ? `${bad.errors} of ${bad.calls}` : compact(top.input_tokens + top.output_tokens)}
                </p>
                <p className="text-sm text-muted mt-3">
                  {bad
                    ? "More than one call in ten failed here. Evaluations that use this model may be incomplete."
                    : "The model that does most of the work. It drives most of the cost."}
                </p>
                <button onClick={() => go("observability")} className={`${btn.primary} mt-4`}>
                  Investigate <ArrowRight size={14} />
                </button>
              </div>
              <div className="min-w-0">
                <div className="h-52">
                  <HighlightBars
                    rows={rows}
                    x="model"
                    measure={measure}
                    highlight={lead.model_key}
                    format={compact}
                    label={`Chart: ${measure} by model. The numbers are in the table below.`}
                  />
                </div>
                <p className="text-xs text-muted mt-1">
                  {bad ? "Calls" : "Tokens"} by model, last {DAYS} days. {short(lead.model_key)} is highlighted.
                </p>
                <ChartTable title={`${measure} by model`} rows={rows} x="model" measure={measure} />
              </div>
            </div>
          )}
        </Card>
        {children}
      </div>
      <Card className="px-5 py-2">
        <ul className="divide-y divide-line">
          {signals.map((s) => (
            <li key={s.key} className="py-3">
              <p className={`text-xs font-semibold uppercase tracking-widest ${LEVEL[s.level].tone}`}>{LEVEL[s.level].name}</p>
              <h3 className="text-base mt-1">
                {s.title} <span className={`font-semibold ml-1 ${s.level === "attention" ? "text-warn" : "text-muted"}`}>{s.value}</span>
              </h3>
              <p className="text-sm text-muted">{s.text}</p>
              <p className="text-sm mt-1">
                {s.level === "healthy" ? (
                  <span className="inline-flex items-center gap-1 text-ok">
                    <CircleCheck size={14} aria-hidden /> No action needed
                  </span>
                ) : (
                  s.open && (
                    <button
                      onClick={s.open}
                      aria-label={`${s.action}: ${s.title}`}
                      className={`${btn.link} inline-flex items-center gap-1`}
                    >
                      {s.action} <ArrowRight size={14} />
                    </button>
                  )
                )}
              </p>
            </li>
          ))}
        </ul>
      </Card>
    </div>
  );
}

const RESULTS = { Ready: "rgb(var(--ok))", "Needs work": "rgb(var(--chart-3))", Blocked: "rgb(var(--bad))" };
const result = (v?: string | null) => (v?.startsWith("READY") ? "Ready" : v === "BLOCKED" ? "Blocked" : "Needs work");
const dayOf = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;

type Go = (v: View, parts?: string[]) => void;
/** Cost and evaluation results, day by day. */
export function Daily({ data, runs, go }: { data: any; runs: any[]; go: Go }) {
  const days = Array.from({ length: DAYS }, (_, i) => dayOf(new Date(Date.now() - (DAYS - 1 - i) * 86_400_000)));
  const models: string[] = data?.models ?? [];
  const cost = days.map((day) => {
    const row = data?.cost_daily?.find((r: any) => r.day === day);
    return { day: day.slice(5), cost: models.reduce((n, m) => n + Number(row?.[m] ?? 0), 0) };
  });
  const tests = days.map((day) => {
    const of = runs.filter((r) => r.finished_at && dayOf(new Date(r.finished_at)) === day).map((r) => result(r.verdict));
    return { day: day.slice(5), ...Object.fromEntries(Object.keys(RESULTS).map((k) => [k, of.filter((v) => v === k).length])) };
  });
  return (
    <div className="grid md:grid-cols-2 gap-4">
      {data && (
        <ChartCard title={`Model cost per day, last ${DAYS} days`}>
          <Bars rows={cost} x="day" measure="cost" format={(v) => `$${v.toFixed(2)}`} onX={() => go("observability")} />
        </ChartCard>
      )}
      <ChartCard title={`Evaluation results, last ${DAYS} days`}>
        <Bars rows={tests} x="day" series={Object.keys(RESULTS)} colors={RESULTS} onX={() => go("evals")} />
      </ChartCard>
    </div>
  );
}

/** Use per model and, for platform administrators (``orgs``), per organization. */
export function Usage({ data, orgs, go }: { data: any; orgs: Org[] | null; go: Go }) {
  if (!data) return null;
  const byModel = ((data.by_model ?? []) as ByModel[]).map((m) => ({
    model: m.model_key,
    tokens: m.input_tokens + m.output_tokens,
    time: m.avg_latency_ms,
  }));
  const month = new Date().toISOString().slice(0, 7);
  const used = (id: string) =>
    (data.chargeback ?? [])
      .filter((c: any) => c.org_id === id && String(c.month).startsWith(month))
      .reduce((n: number, c: any) => n + c.total_tokens, 0);
  const open = () => go("observability");
  return (
    <div className="grid gap-4 mt-4 grid-cols-[repeat(auto-fit,minmax(min(100%,20rem),1fr))]">
      {/* the pulse shows tokens itself unless a failing model took its place */}
      {failing(data.by_model) && (
        <ChartCard title={`Tokens by model, last ${DAYS} days`}>
          <Bars rows={byModel} sideways x="model" measure="tokens" format={compact} onX={open} />
        </ChartCard>
      )}
      <ChartCard title={`Average response time, last ${DAYS} days`}>
        <Bars rows={byModel} sideways x="model" measure="time" format={(v) => fmt.ms(v)} onX={open} />
      </ChartCard>
      {orgs && (
        <ChartCard title="Tokens by organization, this month">
          <Bars
            rows={orgs.map((o) => ({ organization: o.name, tokens: used(o.org_id) }))}
            sideways
            x="organization"
            measure="tokens"
            format={compact}
            onX={open}
          />
        </ChartCard>
      )}
    </div>
  );
}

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
