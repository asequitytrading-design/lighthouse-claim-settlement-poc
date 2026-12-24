import { RowButton } from "./a11y";
import { head } from "./a11y";
import { ReactNode, useEffect, useRef, useState } from "react";
import { ExternalLink, Loader2, RefreshCw } from "lucide-react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  LabelList,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { api, ChartRow, DashboardCall, DashboardData, DashWindow, Filters, fmt } from "../api";
import Page, { Card } from "./Page";
import LakebaseTab from "./LakebaseTab";
import TracesTab from "./TracesTab";
import { ErrorNotice, Chip, Empty, MultiSelect, Pagination, Tabs, usePageState, usePagination } from "./ui";

// The Lakeview observability dashboard (platform/dashboard.py) in the app: same call-grain
// dataset, same filters, click a bar or legend entry to filter every chart on the page.
const PRESETS = [
  { days: 1, label: "24 h" },
  { days: 7, label: "7 d" },
  { days: 30, label: "30 d" },
  { days: 90, label: "90 d" },
];
const COLORS = Array.from({ length: 8 }, (_, i) => `rgb(var(--chart-${i + 1}))`);
const STATUS_COLORS: Record<string, string> = { ok: "rgb(var(--ok))", error: "rgb(var(--bad))" };
const DIMS: { key: string; label: string }[] = [
  { key: "model_key", label: "Model" },
  { key: "use_case_id", label: "Use case" },
  { key: "activity", label: "Activity" },
  { key: "purpose", label: "Purpose" },
  { key: "status", label: "Status" },
];
const EMPTY: Filters = { model_key: [], use_case_id: [], activity: [], purpose: [], status: [] };
const tooltip = { contentStyle: { background: "rgb(var(--panel))", border: "1px solid rgb(var(--line))", fontSize: 12 } };
const axis = { tick: { fontSize: 11 }, stroke: "rgb(var(--muted))" };

type DashPage = "overview" | "drilldown" | "traces" | "lakebase";
export default function Dashboard({
  route = [],
  onRoute,
  lakebase = true,
}: {
  route?: string[];
  onRoute?: (parts: string[]) => void;
  lakebase?: boolean;
}) {
  const page: DashPage = route[0] === "drilldown" || route[0] === "traces" || (route[0] === "lakebase" && lakebase) ? route[0] : "overview";
  const setPage = (p: DashPage) => onRoute?.(p === "overview" ? [] : [p]);
  const [window, setWindow] = useState<DashWindow>({ days: 7 });
  const [custom, setCustom] = useState(false);
  const [filters, setFilters] = useState<Filters>(EMPTY);
  const [data, setData] = useState<DashboardData | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<unknown>(null);

  const latest = useRef(0);
  function load() {
    if (page === "traces") return; // the Traces tab loads its own data
    const request = ++latest.current; // a slower, older response never overwrites a newer one
    setLoading(true);
    setError(null);
    api
      .dashboard(page, window, filters)
      .then((d) => {
        if (request === latest.current) setData(d);
      })
      .catch((e) => {
        if (request === latest.current) setError(e);
      })
      .finally(() => {
        if (request === latest.current) setLoading(false);
      });
  }
  useEffect(load, [page, JSON.stringify(window), JSON.stringify(filters)]);
  useEffect(() => {
    // drill-down shows one model: default to the busiest
    if (page === "drilldown" && filters.model_key.length !== 1 && data?.facets?.model_key?.length) {
      const busiest = data.by_model?.[0]?.model_key ?? data.facets.model_key[0];
      setFilters((f) => ({ ...f, model_key: [busiest] }));
    }
  }, [page, data?.facets?.model_key?.length]);

  const add = (dim: string, value: unknown) => {
    if (value == null || value === "") return;
    const v = String(value);
    setFilters((f) => ({
      ...f,
      [dim]: f[dim].includes(v) ? f[dim].filter((x) => x !== v) : dim === "model_key" && page === "drilldown" ? [v] : [...f[dim], v],
    }));
  };
  const active = Object.entries(filters).flatMap(([k, vs]) => vs.map((v) => [k, v] as const));
  // Overview and Model drill-down return different shapes: draw a tab only with data loaded for it,
  // never with the previous tab's data while the new request runs (that crashed the page).
  const shown = data?.page === page ? data : null;
  const k = shown?.kpis ?? ({} as DashboardData["kpis"]);

  return (
    <Page
      title="Observability"
      subtitle="Model usage, speed and cost"
      info={
        <>
          <span className="block">
            Click a bar or a legend entry to filter. Costs are illustrative. New calls can take a while to appear.
          </span>
          <span className="block">Prompt and answer texts are never stored here.</span>
        </>
      }
      actions={
        <div className="flex items-center gap-2">
          {loading && data && <span className="text-xs text-muted">updating…</span>}
          <button onClick={load} className="p-2 rounded-lg border border-line hover:bg-sunken" title="Refresh" aria-label="Refresh">
            {loading ? <Loader2 size={15} className="animate-spin" /> : <RefreshCw size={15} />}
          </button>
          {data?.dashboard_url && (
            <a
              href={data.dashboard_url}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1 text-sm text-accent underline underline-offset-2 hover:no-underline"
            >
              Lakeview <ExternalLink size={13} />
            </a>
          )}
        </div>
      }
    >
      <Tabs
        value={page}
        onChange={(p) => {
          if (p === "drilldown" && filters.model_key.length !== 1 && data?.by_model?.length)
            setFilters({ ...filters, model_key: [data.by_model[0].model_key] });
          setPage(p as DashPage);
        }}
        tabs={[
          { id: "overview", label: "Overview" },
          { id: "drilldown", label: "Model drill-down" },
          { id: "traces", label: "Traces" },
          ...(lakebase ? [{ id: "lakebase", label: "PostgreSQL" }] : []),
        ]}
      />
      {page === "traces" ? (
        <TracesTab />
      ) : page === "lakebase" ? (
        <LakebaseTab />
      ) : (
        <>
          <ErrorNotice error={error} className="mb-4" />
          <div className="grid grid-cols-2 md:grid-cols-6 gap-3 mb-4">
            {[
              ["Calls", fmt.int(k.calls)],
              ["Errors", `${fmt.int(k.errors)}${k.calls ? ` (${((k.errors / k.calls) * 100).toFixed(1)}%)` : ""}`],
              ["Input tokens", fmt.int(k.input_tokens)],
              ["Output tokens", fmt.int(k.output_tokens)],
              ["Cost (USD)", fmt.usd(k.cost_usd)],
              ["Avg latency", fmt.ms(k.avg_latency_ms)],
            ].map(([l, v]) => (
              <Card key={l} className="p-3">
                <div className="text-xs text-muted">{l}</div>
                <div className="text-xl font-semibold mt-1">{shown ? v : error ? "–" : "…"}</div>
              </Card>
            ))}
          </div>
          <Card className="p-3 mb-4">
            <div className="flex flex-wrap items-center gap-2">
              <div className="flex rounded-lg border border-line overflow-hidden">
                {PRESETS.map((p) => (
                  <button
                    key={p.days}
                    aria-pressed={!custom && window.days === p.days}
                    onClick={() => {
                      setCustom(false);
                      setWindow({ days: p.days });
                    }}
                    className={`px-3 py-1.5 text-sm ${!custom && window.days === p.days ? "bg-sunken font-medium" : "text-muted hover:bg-sunken"}`}
                  >
                    {p.label}
                  </button>
                ))}
                <button
                  aria-pressed={custom}
                  onClick={() => setCustom(true)}
                  className={`px-3 py-1.5 text-sm ${custom ? "bg-sunken font-medium" : "text-muted hover:bg-sunken"}`}
                >
                  Range
                </button>
              </div>
              {custom && (
                <div className="flex items-center gap-1 text-sm">
                  <input
                    type="date"
                    aria-label="From"
                    value={window.start ?? ""}
                    onChange={(e) => setWindow({ ...window, days: null, start: e.target.value || null })}
                    className="rounded-lg border border-line bg-bg px-2 py-1"
                  />
                  <span className="text-muted">to</span>
                  <input
                    type="date"
                    aria-label="To"
                    value={window.end ?? ""}
                    onChange={(e) => setWindow({ ...window, days: null, end: e.target.value || null })}
                    className="rounded-lg border border-line bg-bg px-2 py-1"
                  />
                </div>
              )}
              {DIMS.map((d) => (
                <MultiSelect
                  key={d.key}
                  label={d.label}
                  options={data?.facets?.[d.key] ?? []}
                  value={filters[d.key]}
                  single={d.key === "model_key" && page === "drilldown"}
                  onChange={(v) => setFilters({ ...filters, [d.key]: v })}
                />
              ))}
            </div>
            {active.length > 0 && (
              <div className="flex flex-wrap items-center gap-1.5 mt-2">
                {active.map(([dim, v]) => (
                  <Chip key={`${dim}:${v}`} onRemove={() => add(dim, v)}>
                    {DIMS.find((d) => d.key === dim)?.label}: {v}
                  </Chip>
                ))}
                <button
                  onClick={() => setFilters(EMPTY)}
                  className="text-xs text-accent underline underline-offset-2 hover:no-underline ml-1"
                >
                  Clear all
                </button>
              </div>
            )}
            {data && (
              <div className="text-xs text-muted mt-2">
                {fmt.int(data.rows_filtered)} of {fmt.int(data.rows_in_window)} calls
                {data.truncated ? " (only the latest 50,000 are counted)" : ""}
              </div>
            )}
          </Card>
          {shown && page === "overview" && <Overview data={shown} add={add} />}
          {shown && page === "drilldown" && <Drilldown data={shown} add={add} window={window} filters={filters} />}
        </>
      )}
    </Page>
  );
}

export function ChartCard({ title, children, span = 1 }: { title: string; children: ReactNode; span?: number }) {
  return (
    <Card className={`p-4 ${span === 2 ? "md:col-span-2" : span === 3 ? "md:col-span-3" : ""}`}>
      <div className="text-sm font-medium mb-3">{title}</div>
      <div className="h-60" role="img" aria-label={`Chart: ${title}. The numbers are in the table below.`}>
        <ResponsiveContainer>{children as any}</ResponsiveContainer>
      </div>
      <ChartTable {...(children as any).props} title={title} />
    </Card>
  );
}

// The same numbers as a table: for screen readers, for the keyboard and for whoever cannot tell the colours apart.
export function ChartTable({
  title,
  rows = [],
  x,
  series,
  measure,
  format,
}: {
  title: string;
  rows?: ChartRow[];
  x: string;
  series?: string[];
  measure?: string;
  format?: (v: number) => string;
}) {
  const columns = series ?? (measure ? [measure] : []);
  const show = (v: unknown) => (v == null ? "–" : format ? format(Number(v)) : typeof v === "number" ? fmt.int(v) : (v as ReactNode));
  return (
    <details className="mt-2 text-xs">
      <summary className="cursor-pointer text-accent underline underline-offset-2 w-fit">Show as table</summary>
      <div className="mt-2 max-h-48 overflow-auto scrollbar-thin">
        <table className="w-full">
          <caption className="sr-only">{title}</caption>
          <thead>
            <tr className="text-left text-muted">
              <th className="py-1 pr-3 font-medium">{x === "model_key" ? "model" : x}</th>
              {columns.map((c) => (
                <th key={c} className="py-1 pr-3 font-medium">
                  {measure ? "value" : c}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={i} className="border-t border-line">
                <th className="py-1 pr-3 font-normal text-left whitespace-nowrap">{String(r[x]).slice(0, 40)}</th>
                {columns.map((c) => (
                  <td key={c} className="py-1 pr-3 tabular-nums">
                    {show(r[c])}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}

// ResponsiveContainer passes width/height to its direct child: forward them to the chart.
type Sized = { width?: number; height?: number };

function Lines({
  rows,
  x,
  series,
  onSeries,
  format,
  width,
  height,
}: Sized & { rows: ChartRow[]; x: string; series: string[]; onSeries: (s: string) => void; format?: (v: number) => string }) {
  return (
    <LineChart data={rows} width={width} height={height}>
      <CartesianGrid strokeDasharray="3 3" stroke="rgb(var(--line))" />
      <XAxis dataKey={x} {...axis} tickFormatter={(v) => String(v).slice(5, 16).replace("T", " ")} />
      <YAxis {...axis} tickFormatter={format} />
      <Tooltip {...tooltip} formatter={(v: unknown) => (format ? format(Number(v)) : (v as string))} />
      <Legend wrapperStyle={{ fontSize: 12, cursor: "pointer" }} onClick={(e: { dataKey?: unknown }) => onSeries(e.dataKey as string)} />
      {series.map((s, i) => (
        <Line
          key={s}
          type="monotone"
          dataKey={s}
          stroke={COLORS[i % COLORS.length]}
          strokeWidth={2}
          dot={rows.length < 30}
          isAnimationActive={false}
        />
      ))}
    </LineChart>
  );
}

/** Bars of one measure or stacked series. ``sideways``: the bars lie, each name on its own line (models, use cases,
 * organizations: names can be long); upright for days. */
export function Bars({
  rows,
  x,
  measure,
  onX,
  format,
  series,
  onSeries,
  colors,
  width,
  height,
  sideways = false,
}: Sized & {
  rows: ChartRow[];
  x: string;
  measure?: string;
  onX: (v: string) => void;
  format?: (v: number) => string;
  series?: string[];
  onSeries?: (s: string) => void;
  colors?: Record<string, string>;
  sideways?: boolean;
}) {
  return (
    <BarChart
      data={rows}
      width={width}
      height={height}
      layout={sideways ? "vertical" : "horizontal"}
      barCategoryGap={sideways ? "20%" : undefined}
    >
      <CartesianGrid strokeDasharray="3 3" stroke="rgb(var(--line))" horizontal={!sideways} vertical={sideways} />
      {sideways ? (
        <>
          <XAxis type="number" {...axis} tickFormatter={format} />
          <YAxis type="category" dataKey={x} width={140} tick={<NameTick />} tickLine={false} interval={0} />
        </>
      ) : (
        <>
          <XAxis dataKey={x} {...axis} interval={rows.length < 5 ? 0 : "preserveEnd"} />
          <YAxis {...axis} tickFormatter={format} />
        </>
      )}
      <Tooltip
        {...tooltip}
        formatter={(v: unknown) => (format ? format(Number(v)) : (v as string))}
        cursor={{ fill: "rgb(var(--sunken))" }}
      />
      {series ? (
        <>
          <Legend
            wrapperStyle={{ fontSize: 12, cursor: "pointer" }}
            onClick={(e: { dataKey?: unknown }) => onSeries?.(e.dataKey as string)}
          />
          {series.map((s, i) => (
            <Bar
              key={s}
              dataKey={s}
              stackId="a"
              fill={colors?.[s] ?? COLORS[i % COLORS.length]}
              isAnimationActive={false}
              cursor="pointer"
              onClick={(d: { payload?: ChartRow; [key: string]: unknown }) => onX((d?.payload?.[x] ?? d?.[x]) as string)}
            />
          ))}
        </>
      ) : (
        <Bar
          dataKey={measure!}
          fill="rgb(var(--chart-1))"
          radius={sideways ? [0, 6, 6, 0] : [6, 6, 0, 0]}
          maxBarSize={sideways ? 28 : undefined}
          isAnimationActive={false}
          cursor="pointer"
          onClick={(d: { payload?: ChartRow; [key: string]: unknown }) => onX((d?.payload?.[x] ?? d?.[x]) as string)}
        />
      )}
    </BarChart>
  );
}

/** One measure with its values on the bars and one bar that stands out (Home). */
/** A long name on the axis of a bar chart: cut at ``max`` characters, the full name on hover. */
function NameTick({ x = 0, y = 0, payload, max = 20 }: { x?: number; y?: number; payload?: { value: string }; max?: number }) {
  const name = String(payload?.value ?? "");
  return (
    <text x={x} y={y} dy={4} textAnchor="end" fontSize={12} fill="rgb(var(--muted))">
      <title>{name}</title>
      {name.length > max ? `${name.slice(0, max - 1)}…` : name}
    </text>
  );
}

/** Bars side by side, largest on top, one highlighted. Lying bars give model names, which can be long, their own line. */
export function HighlightBars({
  rows,
  x,
  measure,
  highlight,
  format,
  label,
}: {
  rows: ChartRow[];
  x: string;
  measure: string;
  highlight?: string;
  format: (v: number) => string;
  label: string;
}) {
  const sorted = [...rows].sort((a, b) => Number(b[measure]) - Number(a[measure]));
  return (
    <div className="h-full" role="img" aria-label={label}>
      <ResponsiveContainer>
        <BarChart data={sorted} layout="vertical" margin={{ top: 0, right: 44, left: 0, bottom: 0 }} barCategoryGap="22%">
          <XAxis type="number" hide domain={[0, "dataMax"]} />
          <YAxis type="category" dataKey={x} width={140} tick={<NameTick />} tickLine={false} axisLine={false} interval={0} />
          <Bar dataKey={measure} radius={[0, 5, 5, 0]} maxBarSize={26} isAnimationActive={false}>
            {sorted.map((r) => (
              <Cell key={r[x] as string} fill={r[x] === highlight ? "rgb(var(--warn))" : "rgb(var(--chart-1))"} />
            ))}
            <LabelList
              dataKey={measure}
              position="right"
              formatter={(v: unknown) => format(Number(v))}
              style={{ fontSize: 12, fontWeight: 600, fill: "rgb(var(--ink))" }}
            />
          </Bar>
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}

function Overview({ data, add }: { data: DashboardData; add: (dim: string, v: unknown) => void }) {
  const model = (v: string) => add("model_key", v);
  if (!data.rows_filtered)
    return (
      <Card className="mt-4">
        <Empty>No calls match the filters in this window.</Empty>
      </Card>
    );
  return (
    <>
      <div className="grid md:grid-cols-2 gap-4 mt-4">
        <ChartCard title="Calls per day by model">
          <Lines rows={data.calls_daily} x="day" series={data.models} onSeries={model} />
        </ChartCard>
        <ChartCard title="Calls by model and status">
          <Bars
            rows={data.by_status}
            sideways
            x="model_key"
            series={data.statuses}
            colors={STATUS_COLORS}
            onX={model}
            onSeries={(s) => add("status", s)}
          />
        </ChartCard>
      </div>
      <div className="grid md:grid-cols-3 gap-4 mt-4">
        <ChartCard title="Input tokens by model">
          <Bars rows={data.by_model} sideways x="model_key" measure="input_tokens" onX={model} />
        </ChartCard>
        <ChartCard title="Output tokens by model">
          <Bars rows={data.by_model} sideways x="model_key" measure="output_tokens" onX={model} />
        </ChartCard>
        <ChartCard title="Average latency by model (ms)">
          <Bars rows={data.by_model} sideways x="model_key" measure="avg_latency_ms" onX={model} />
        </ChartCard>
        <ChartCard title="Input token cost by model (USD)">
          <Bars rows={data.by_model} sideways x="model_key" measure="input_cost_usd" onX={model} format={(v) => fmt.usd(v)} />
        </ChartCard>
        <ChartCard title="Output token cost by model (USD)">
          <Bars rows={data.by_model} sideways x="model_key" measure="output_cost_usd" onX={model} format={(v) => fmt.usd(v)} />
        </ChartCard>
        <ChartCard title="Cost per day by model (USD)">
          <Lines rows={data.cost_daily} x="day" series={data.models} onSeries={model} format={(v) => fmt.usd(v)} />
        </ChartCard>
      </div>
      <div className="grid md:grid-cols-2 gap-4 mt-4">
        <Table
          title="Latency percentiles (ms, filtered window)"
          rows={data.latency}
          onRow={(r) => model(r.model_key as string)}
          paged
          cols={[
            ["model_key", "Model"],
            ["use_case_id", "Use case"],
            ["activity", "Activity"],
            ["purpose", "Purpose"],
            ["calls", "Calls", fmt.int],
            ["latency_p50_ms", "p50", fmt.ms],
            ["latency_p95_ms", "p95", fmt.ms],
            ["latency_p99_ms", "p99", fmt.ms],
            ["latency_max_ms", "max", fmt.ms],
          ]}
        />
        <Table
          title="Rate card (USD per 1M tokens, illustrative)"
          rows={data.rate_card ?? []}
          paged
          cols={[
            ["model_key", "Model"],
            ["effective_from", "From", fmt.when],
            ["effective_to", "To", fmt.when],
            ["input_usd_per_1m_tokens", "Input"],
            ["output_usd_per_1m_tokens", "Output"],
            ["price_source", "Source"],
          ]}
        />
      </div>
    </>
  );
}

function Drilldown({
  data,
  add,
  window,
  filters,
}: {
  data: DashboardData;
  add: (dim: string, v: unknown) => void;
  window: DashWindow;
  filters: Filters;
}) {
  if (!data.calls_total)
    return (
      <Card className="mt-4">
        <Empty>No calls for this model and filters in the window.</Empty>
      </Card>
    );
  return (
    <>
      <div className="grid md:grid-cols-3 gap-4 mt-4">
        <ChartCard title="Cost by purpose (USD)">
          <Bars
            rows={data.cost_by_purpose}
            sideways
            x="purpose"
            series={data.purpose_models}
            onX={(v) => add("purpose", v)}
            onSeries={(s) => add("model_key", s)}
            format={(v) => fmt.usd(v)}
          />
        </ChartCard>
        <ChartCard title="Calls by use case and activity">
          <Bars
            rows={data.calls_by_use_case}
            sideways
            x="use_case_id"
            series={data.activities}
            onX={(v) => add("use_case_id", v)}
            onSeries={(s) => add("activity", s)}
          />
        </ChartCard>
        <ChartCard title="Calls by status code">
          <Bars
            rows={data.calls_by_status_code}
            x="status_code"
            series={data.code_models}
            onX={() => {}}
            onSeries={(s) => add("model_key", s)}
          />
        </ChartCard>
      </div>
      <div className="grid md:grid-cols-2 gap-4 mt-4">
        <ChartCard title="Input tokens per hour">
          <Lines rows={data.tokens_hourly} x="hour" series={data.hour_models} onSeries={(s) => add("model_key", s)} />
        </ChartCard>
        <ChartCard title="Max latency per hour (ms)">
          <Lines rows={data.latency_hourly} x="hour" series={data.hour_models} onSeries={(s) => add("model_key", s)} />
        </ChartCard>
      </div>
      <div className="mt-4">
        <CallsTable
          window={window}
          filters={filters}
          total={data.calls_total}
          cols={[
            ["event_time", "Time", fmt.when],
            ["model_key", "Model"],
            ["use_case_id", "Use case"],
            ["activity", "Activity"],
            ["purpose", "Purpose"],
            ["status", "Status"],
            ["status_code", "Code"],
            ["error_category", "Error"],
            ["latency_ms", "Latency", fmt.ms],
            ["input_tokens", "In", fmt.int],
            ["output_tokens", "Out", fmt.int],
            ["total_cost_usd", "Cost", fmt.usd],
            ["prompt_version", "Prompt v"],
            ["case_id", "Case"],
            ["gateway_confirmed", "Gateway", (v: unknown) => (v ? "✓" : "–")],
          ]}
        />
      </div>
    </>
  );
}

// Each column's formatter takes the type of its own field, so the cell's value is cast where it is passed.
type Cols = [string, string, ((v: never) => ReactNode)?][];

// The drill-down's individual calls, paged on the server (R14): filters apply before paging.
function CallsTable({ window, filters, total, cols }: { window: DashWindow; filters: Filters; total: number; cols: Cols }) {
  const paging = usePageState([window, filters]);
  const [page, setPage] = useState<{ calls: DashboardCall[]; total: number } | null>(null);
  useEffect(() => {
    let live = true;
    api
      .dashboardCalls(window, filters, paging.size, paging.offset)
      .then((r) => {
        if (live) setPage(r);
      })
      .catch(() => {
        if (live) setPage({ calls: [], total: 0 });
      });
    return () => {
      live = false;
    };
  }, [JSON.stringify(window), JSON.stringify(filters), paging.page, paging.size]);
  return (
    <Table
      title="Calls (newest first; no prompt or response text)"
      rows={page?.calls ?? []}
      small
      cols={cols}
      footer={
        <Pagination total={page?.total ?? total} page={paging.page} size={paging.size} onPage={paging.setPage} onSize={paging.setSize} />
      }
    />
  );
}

function Table({
  title,
  rows,
  cols,
  onRow,
  small,
  footer,
  paged = false,
}: {
  title: string;
  rows: ChartRow[];
  cols: Cols;
  onRow?: (r: ChartRow) => void;
  small?: boolean;
  footer?: ReactNode;
  paged?: boolean;
}) {
  const local = usePagination(rows, [rows.length]); // short lists page in the browser
  const shown = paged ? local.visible : rows;
  return (
    <Card className="overflow-hidden">
      <div className="px-4 py-3 text-sm font-medium border-b border-line">{title}</div>
      <div className="overflow-x-auto max-h-[28rem] overflow-y-auto scrollbar-thin">
        <table className={`w-full ${small ? "text-xs" : "text-sm"}`}>
          <thead className="text-xs text-muted sticky top-0 bg-panel">
            <tr>
              {cols.map(([, h]) => (
                <th key={h} className="text-left font-medium px-3 py-2 whitespace-nowrap">
                  {head(h)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {shown.map((r, i) => (
              <tr key={i} onClick={() => onRow?.(r)} className={`border-t border-line ${onRow ? "cursor-pointer hover:bg-sunken" : ""}`}>
                {cols.map(([c, , f], j) => (
                  <td key={c} className={`px-3 py-1.5 whitespace-nowrap ${c === "status" ? (r[c] === "ok" ? "text-ok" : "text-bad") : ""}`}>
                    {onRow && j === 0 ? (
                      <RowButton>{f ? f(r[c] as never) : ((r[c] ?? "–") as ReactNode)}</RowButton>
                    ) : f ? (
                      f(r[c] as never)
                    ) : (
                      ((r[c] ?? "–") as ReactNode)
                    )}
                  </td>
                ))}
              </tr>
            ))}
            {rows.length === 0 && (
              <tr>
                <td colSpan={cols.length}>
                  <Empty>No rows.</Empty>
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      {footer ?? (paged ? local.control : null)}
    </Card>
  );
}
