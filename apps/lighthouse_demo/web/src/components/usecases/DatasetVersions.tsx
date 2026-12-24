import { head } from "../a11y";
import { useState } from "react";
import { GitCompare, Loader2 } from "lucide-react";
import { api, fmt } from "../../api";
import { Card } from "../Page";
import { Badge, btn, Empty, ErrorNotice, JsonView, usePagination } from "../ui";
import { useDatasetVersions } from "./useData";

export function DatasetVersions({ name }: { name: string }) {
  const { versions, error, setError, picked, setPicked } = useDatasetVersions(name);
  const [diff, setDiff] = useState<any>(null);
  const [loadingDiff, setLoadingDiff] = useState(false);
  const byRef = (ref: string) => versions?.find((x) => x.ref === ref);
  const label = (ref: string | number) => {
    const v = byRef(String(ref)) ?? versions?.find((x) => x.delta_version === ref);
    return v?.version ? `v${v.version}` : `Delta ${String(ref).replace(/^d/, "")}`;
  };
  const position = (ref: string) => (versions ? versions.length - versions.findIndex((x) => x.ref === ref) : 0); // older = smaller
  async function compare() {
    const [a, b] = [...picked].sort((x, y) => position(x) - position(y));
    setLoadingDiff(true);
    setDiff(null);
    try {
      setDiff(await api.datasetDiff(name, a, b));
    } catch (e) {
      setError(e);
    } finally {
      setLoadingDiff(false);
    }
  }
  const toggle = (ref: string) => setPicked((p) => (p.includes(ref) ? p.filter((x) => x !== ref) : [...p.slice(-1), ref]));
  const page = usePagination(versions ?? [], [name]);
  if (error) return <ErrorNotice error={error} />;
  if (!versions)
    return (
      <div className="text-sm text-muted">
        <Loader2 size={14} className="inline animate-spin mr-2" />
        Loading versions…
      </div>
    );
  return (
    <div className="space-y-3">
      <Card className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="text-xs text-muted">
            <tr>
              {["", "Version", "Change note", "By", "When", "Changes", "Records", "Digest"].map((h) => (
                <th key={h} className="text-left font-medium px-3 py-2 whitespace-nowrap">
                  {head(h)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {page.visible.map((v) => (
              <tr key={v.ref ?? `${v.version}-${v.delta_version}`} className="border-t border-line">
                <td className="px-3 py-2">
                  {v.ref ? (
                    <input
                      type="checkbox"
                      aria-label={`Compare version ${v.version ?? v.delta_version}`}
                      checked={picked.includes(v.ref)}
                      onChange={() => toggle(v.ref as string)}
                    />
                  ) : (
                    <span title="No snapshot and no time travel on this platform" className="text-muted">
                      –
                    </span>
                  )}
                </td>
                <td className="px-3 py-2 whitespace-nowrap">
                  {v.version ? <span className="font-medium">v{v.version}</span> : <Badge tone="warn">outside the app</Badge>}
                  <div className="text-xs text-muted">
                    {v.snapshot ? "own snapshot" : v.delta_version != null ? `Delta ${v.delta_version}` : "no snapshot"}
                  </div>
                </td>
                <td className="px-3 py-2">{v.note}</td>
                <td className="px-3 py-2 text-muted text-xs">{v.by ?? "–"}</td>
                <td className="px-3 py-2 text-muted text-xs whitespace-nowrap">{fmt.when(v.at)}</td>
                <td className="px-3 py-2 whitespace-nowrap">
                  {v.source === "app" ? (
                    <span className="text-xs">
                      <span className="text-ok">+{v.added ?? 0}</span> <span className="text-accent">~{v.updated ?? 0}</span>{" "}
                      <span className="text-bad">−{v.removed ?? 0}</span>
                    </span>
                  ) : (
                    "–"
                  )}
                </td>
                <td className="px-3 py-2">{v.records ?? "–"}</td>
                <td className="px-3 py-2 font-mono text-xs text-muted">{v.digest ?? "–"}</td>
              </tr>
            ))}
            {versions.length === 0 && (
              <tr>
                <td colSpan={8}>
                  <Empty>No versions yet.</Empty>
                </td>
              </tr>
            )}
          </tbody>
        </table>
        {page.control}
      </Card>
      <div className="flex items-center gap-2 text-sm">
        <button onClick={compare} disabled={picked.length !== 2 || loadingDiff} className={btn.secondary}>
          {loadingDiff ? <Loader2 size={14} className="animate-spin" /> : <GitCompare size={14} />} Compare{" "}
          {picked.length === 2
            ? [...picked]
                .sort((x, y) => position(x) - position(y))
                .map(label)
                .join(" → ")
            : "(pick two)"}
        </button>
      </div>
      {diff && (
        <div className="space-y-3">
          <div className="text-sm">
            {label(diff.from_ref ?? diff.from)} → {label(diff.to_ref ?? diff.to)}:{" "}
            <span className="text-ok">+{diff.added.length} added</span> ·{" "}
            <span className="text-accent">~{diff.changed.length} changed</span> ·{" "}
            <span className="text-bad">−{diff.removed.length} removed</span> · {diff.unchanged} unchanged
          </div>
          {diff.changed.map((c: any) => (
            <Card key={c.key} className="overflow-hidden">
              <div className="px-3 py-2 text-sm font-medium border-b border-line">~ {c.key}</div>
              <div className="grid grid-cols-2 divide-x divide-line">
                <div className="p-3 bg-bad/5">
                  <div className="text-xs text-muted mb-1">{label(diff.from_ref ?? diff.from)}</div>
                  <JsonView value={c.before} className="max-h-72" />
                </div>
                <div className="p-3 bg-ok/5">
                  <div className="text-xs text-muted mb-1">{label(diff.to_ref ?? diff.to)}</div>
                  <JsonView value={c.after} className="max-h-72" />
                </div>
              </div>
            </Card>
          ))}
          {diff.added.map((r: any) => (
            <Card key={`a-${r.key}`} className="p-3 border-ok/40 bg-ok/5">
              <div className="text-sm font-medium mb-1 text-ok">+ {r.key}</div>
              <JsonView value={{ inputs: r.inputs, expectations: r.expectations }} className="max-h-60" />
            </Card>
          ))}
          {diff.removed.map((r: any) => (
            <Card key={`r-${r.key}`} className="p-3 border-bad/40 bg-bad/5">
              <div className="text-sm font-medium mb-1 text-bad">− {r.key}</div>
              <JsonView value={{ inputs: r.inputs, expectations: r.expectations }} className="max-h-60" />
            </Card>
          ))}
          {!diff.added.length && !diff.removed.length && !diff.changed.length && <Empty>No differences.</Empty>}
        </div>
      )}
    </div>
  );
}
