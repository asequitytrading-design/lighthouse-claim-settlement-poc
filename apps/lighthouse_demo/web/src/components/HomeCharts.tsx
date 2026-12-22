// Home's charts for administrators (X-32): what changed and why it matters, cost and evaluation results day by day,
// tokens and response time by model and organization. Loaded only when an administrator's Home shows them (PF6), so
// the chart library is not part of anybody's first load. The rest of Home's platform parts are in HomePulse.tsx.
import { ReactNode } from "react";
import { ArrowRight, CircleCheck, TriangleAlert } from "lucide-react";
import { fmt, Org } from "../api";
import { Bars, ChartCard, ChartTable, HighlightBars } from "./Dashboard";
import { DAYS, failing, type ByModel, type Signal } from "./HomePulse";
import { Card } from "./Page";
import { Badge, btn } from "./ui";
import type { View } from "./Sidebar";

const LEVEL = {
  attention: { name: "Attention", tone: "text-warn" },
  watch: { name: "Watch", tone: "text-accent" },
  healthy: { name: "Healthy", tone: "text-ok" },
};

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

/** The whole block, as Home shows it to an administrator: the default export ``lazy()`` loads. */
export default function AdminCharts({
  data,
  runs,
  orgs,
  signals,
  go,
}: {
  data: any;
  runs: any[];
  orgs: Org[] | null;
  signals: Signal[];
  go: Go;
}) {
  return (
    <>
      <Pulse data={data} signals={signals} go={go}>
        <Daily data={data} runs={runs} go={go} />
      </Pulse>
      <Usage data={data} orgs={orgs} go={go} />
    </>
  );
}
