// Observability → Traces (docs/spec-workspace-v2.md, A6): the latest MLflow traces (evaluation
// cases, `lighthouse try`, handoff drafts), summaries only. The detail is in the MLflow UI (link per
// trace) and on the evaluation run page (link per run); there is no second trace viewer.
import { useEffect, useMemo, useState } from "react";
import { ExternalLink, Loader2, RefreshCw } from "lucide-react";
import { api, fmt, RecentTraces } from "../api";
import { Card } from "./Page";
import { Badge, btn, Empty, ErrorNotice, MultiSelect, usePagination } from "./ui";

const th = "text-left font-medium px-3 py-2 whitespace-nowrap";
const td = "px-3 py-2 align-top whitespace-nowrap";
const stateTone = (s: string) => (s === "OK" ? "ok" : s === "ERROR" ? "bad" : "warn");

export default function TracesTab() {
  const [data, setData] = useState<RecentTraces | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [loading, setLoading] = useState(false);
  const [names, setNames] = useState<string[]>([]);
  const [states, setStates] = useState<string[]>([]);
  const load = (refresh = false) => {
    setLoading(true); setError(null);
    api.recentTraces(refresh).then(setData).catch(setError).finally(() => setLoading(false));
  };
  useEffect(() => load(), []);
  const traces = data?.traces ?? [];
  const facets = useMemo(() => ({
    name: [...new Set(traces.map((t) => t.name ?? "unnamed"))].sort(),
    state: [...new Set(traces.map((t) => t.state || "unknown"))].sort(),
  }), [traces]);
  const shown = traces.filter((t) => (!names.length || names.includes(t.name ?? "unnamed")) && (!states.length || states.includes(t.state || "unknown")));
  const { visible, control } = usePagination(shown, [names, states]);
  const openRun = (id: string) => { window.location.hash = `#evals/${id}`; };

  return (
    <div className="space-y-3">
      <Card className="p-3 flex flex-wrap items-center gap-2">
        <MultiSelect label="Trace" options={facets.name} value={names} onChange={setNames} />
        <MultiSelect label="State" options={facets.state} value={states} onChange={setStates} />
        <span className="text-xs text-muted">{data ? `${shown.length} of the latest ${traces.length} traces (window: ${data.window})` : ""}</span>
        <button onClick={() => load(true)} className={`${btn.secondary} ml-auto`} title="Reload from MLflow">
          {loading ? <Loader2 size={14} className="animate-spin" /> : <RefreshCw size={14} />} Refresh</button>
      </Card>
      <ErrorNotice error={error} onRetry={() => load(true)} />
      {data?.status === "skipped" && <Card className="p-3 text-sm border-warn/40 bg-warn/5 text-warn">{data.detail}</Card>}
      <Card className="overflow-hidden">
        {data == null && error == null ? <div className="p-4 text-sm text-muted">Loading traces…</div>
          : shown.length === 0 ? <Empty>{traces.length ? "No traces match the filters." : "No traces yet. Evaluation runs, lighthouse try and handoff drafts record one trace per case."}</Empty> : (
          <div className="overflow-x-auto scrollbar-thin"><table className="w-full text-sm">
            <thead className="text-xs text-muted"><tr><th className={th}>Time</th><th className={th}>Trace</th><th className={th}>Case</th><th className={th}>Prompt · model</th><th className={th}>State</th>
              <th className={th}>Latency</th><th className={th}>Assessments</th><th className={th}>Evaluation run</th><th className={th}></th></tr></thead>
            <tbody>{visible.map((t) => (
              <tr key={t.trace_id} className="border-t border-line">
                <td className={`${td} text-muted`}>{fmt.when(t.time_ms)}</td>
                <td className={td}><div className="font-medium">{t.name ?? "unnamed"}</div><code className="text-[11px] text-muted">{t.trace_id.slice(0, 18)}</code></td>
                <td className={td}>{t.case_id ?? "–"}</td>
                <td className={`${td} text-muted`}>{[t.prompt_version, t.model].filter(Boolean).join(" · ") || "–"}</td>
                <td className={td}><Badge tone={stateTone(t.state)}>{t.state || "unknown"}</Badge></td>
                <td className={td}>{fmt.ms(t.latency_ms)}</td>
                <td className={td}>{t.assessments ? <>{t.assessments}{t.assessments_failed > 0 && <span className="text-bad"> · {t.assessments_failed} failed</span>}</> : "–"}</td>
                <td className={td}>{t.run_id ? <button onClick={() => openRun(t.run_id!)} className={btn.link}>{t.run_id.slice(0, 8)}</button> : "–"}</td>
                <td className={`${td} text-right`}>{t.mlflow_url && <a href={t.mlflow_url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-accent text-sm hover:underline">MLflow <ExternalLink size={12} /></a>}</td>
              </tr>
            ))}</tbody>
          </table></div>
        )}
        {shown.length > 0 && <div className="px-3 pb-2">{control}</div>}
      </Card>
      <div className="text-xs text-muted">Summaries only: requests and responses stay in MLflow. Copilot conversations are not traced yet; their calls are in Overview.</div>
    </div>
  );
}
