// Observability → Traces (docs/spec-workspace-v2.md, A6): the latest MLflow traces (evaluation
// cases, `lighthouse try`, handoff drafts), summaries only. The detail is in the MLflow UI (link per
// trace) and on the evaluation run page (link per run); there is no second trace viewer.
import { useEffect, useMemo, useState } from "react";
import { Loader2, RefreshCw } from "lucide-react";
import { api, fmt, RecentTraces } from "../api";
import { Card } from "./Page";
import { Badge, btn, Empty, ErrorNotice, MlflowLink, MultiSelect, usePagination } from "./ui";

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
    setLoading(true);
    setError(null);
    api
      .recentTraces(refresh)
      .then(setData)
      .catch(setError)
      .finally(() => setLoading(false));
  };
  useEffect(() => load(), []);
  const traces = data?.traces ?? [];
  const facets = useMemo(
    () => ({
      name: [...new Set(traces.map((t) => t.name ?? "unnamed"))].sort(),
      state: [...new Set(traces.map((t) => t.state || "unknown"))].sort(),
    }),
    [traces],
  );
  const shown = traces.filter(
    (t) => (!names.length || names.includes(t.name ?? "unnamed")) && (!states.length || states.includes(t.state || "unknown")),
  );
  const { visible, control } = usePagination(shown, [names, states]);
  const openRun = (id: string) => {
    window.location.hash = `#evals/${id}`;
  };

  return (
    <div className="space-y-3">
      <Card className="p-3 flex flex-wrap items-center gap-2">
        <MultiSelect label="Trace" options={facets.name} value={names} onChange={setNames} />
        <MultiSelect label="State" options={facets.state} value={states} onChange={setStates} />
        <span className="text-xs text-muted">
          {data ? `${shown.length} of the latest ${traces.length} traces (window: ${data.window})` : ""}
          {data?.status === "ok" && data.detail ? ` · ${data.detail}` : ""}
        </span>
        <button onClick={() => load(true)} className={`${btn.secondary} ml-auto`} title="Reload from MLflow">
          {loading ? <Loader2 size={14} className="animate-spin" /> : <RefreshCw size={14} />} Refresh
        </button>
      </Card>
      <ErrorNotice error={error} onRetry={() => load(true)} />
      {data?.status === "skipped" && <Card className="p-3 text-sm border-warn/40 bg-warn/5 text-warn">{data.detail}</Card>}
      <Card className="overflow-hidden">
        {data == null && error == null ? (
          <div className="p-4 text-sm text-muted">Loading traces…</div>
        ) : shown.length === 0 ? (
          <Empty>
            {traces.length
              ? "No traces match the filters."
              : data?.status === "ok" && data.detail
                ? "No traces of evaluation runs you can see among the latest ones."
                : "No traces yet. Evaluation runs, lighthouse try and handoff drafts record one trace per case."}
          </Empty>
        ) : (
          <div className="overflow-x-auto scrollbar-thin">
            <table className="w-full text-sm">
              <thead className="text-xs text-muted">
                <tr>
                  <th className={th}>Time</th>
                  <th className={th}>Trace</th>
                  <th className={th}>Case</th>
                  <th className={th}>Prompt · model</th>
                  <th className={th}>State</th>
                  <th className={th}>Latency</th>
                  <th className={th}>Assessments</th>
                  <th className={th}>Evaluation run</th>
                  <th className={th}>
                    <span className="sr-only">Link</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {visible.map((t) => (
                  <tr key={t.trace_id} className="border-t border-line">
                    <td className={`${td} text-muted`}>{fmt.when(t.time_ms)}</td>
                    <td className={td}>
                      <div className="font-medium">{t.name ?? "unnamed"}</div>
                      <code className="text-xs text-muted">{t.trace_id.slice(0, 18)}</code>
                    </td>
                    <td className={td}>{t.case_id ?? "–"}</td>
                    <td className={`${td} text-muted`}>{[t.prompt_version, t.model].filter(Boolean).join(" · ") || "–"}</td>
                    <td className={td}>
                      <Badge tone={stateTone(t.state)}>{t.state || "unknown"}</Badge>
                    </td>
                    <td className={td}>{fmt.ms(t.latency_ms)}</td>
                    <td className={td}>
                      {t.assessments ? (
                        <>
                          {t.assessments}
                          {t.assessments_failed > 0 && <span className="text-bad"> · {t.assessments_failed} failed</span>}
                        </>
                      ) : (
                        "–"
                      )}
                    </td>
                    <td className={td}>
                      {t.run_id ? (
                        <button onClick={() => openRun(t.run_id!)} className={btn.link}>
                          {t.run_id.slice(0, 8)}
                        </button>
                      ) : (
                        "–"
                      )}
                    </td>
                    <td className={`${td} text-right`}>
                      <MlflowLink url={t.mlflow_url} name="this trace" />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {shown.length > 0 && <div className="px-3 pb-2">{control}</div>}
      </Card>
      <div className="text-xs text-muted">Open a trace in MLflow to read the request and the answer.</div>
    </div>
  );
}
