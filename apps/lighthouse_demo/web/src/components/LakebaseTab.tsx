import { useEffect, useState } from "react";
import { Loader2 } from "lucide-react";
import { api } from "../api";
import { Card } from "./Page";
import { Badge, ErrorNotice } from "./ui";

// PostgreSQL status (ADR-027): the live Postgres store the app uses for its own state: Lakebase on Databricks today,
// RDS PostgreSQL on AWS (dev, acceptance, production). Names and
// counts only (GET /api/health/deep -> lakebase); never message text or credentials.
export default function LakebaseTab() {
  const [status, setStatus] = useState<any>(null);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => {
    api
      .healthDeep()
      .then((h) => setStatus(h.lakebase ?? { connected: false, detail: "The PostgreSQL store is switched off." }))
      .catch(setError);
  }, []);
  if (error) return <ErrorNotice error={error} className="mb-4" />;
  if (!status) return <Loader2 size={18} className="animate-spin text-muted" />;
  const tables = Object.entries((status.tables ?? {}) as Record<string, number | null>);
  return (
    <div className="grid md:grid-cols-2 gap-4">
      <Card className="p-4 text-sm space-y-2">
        <div className="font-medium">Connection</div>
        <div className="grid grid-cols-2 gap-y-1.5">
          <span className="text-muted">Status</span>
          <span>
            {status.connected ? (
              <Badge tone="ok">connected</Badge>
            ) : (
              <Badge tone="bad">{status.fallback ? "fell back to sqlite" : "not connected"}</Badge>
            )}
          </span>
          <span className="text-muted">Backend</span>
          <span className="truncate" title={status.backend}>
            {status.backend ?? "–"}
          </span>
          <span className="text-muted">Database</span>
          <span>{status.database ?? "–"}</span>
          <span className="text-muted">Schema</span>
          <span>{status.schema ?? "–"}</span>
          <span className="text-muted">Connected as</span>
          <span className="truncate">{status.user ?? "–"}</span>
          <span className="text-muted">pgvector extension</span>
          <span>{status.pgvector == null ? "–" : status.pgvector ? "installed" : "missing"}</span>
        </div>
        {status.detail && <div className="text-xs text-muted">{status.detail}</div>}
        {status.error && <div className="text-xs text-bad">Probe failed ({status.error}). Check the app log.</div>}
      </Card>
      <Card className="p-4 text-sm">
        <div className="font-medium mb-2">Tables</div>
        {tables.length === 0 ? (
          <div className="text-xs text-muted">No table information available.</div>
        ) : (
          <table className="w-full">
            <tbody>
              {tables.map(([name, rows]) => (
                <tr key={name} className="border-t border-line first:border-0">
                  <td className="py-1.5">{name}</td>
                  <td className="py-1.5 text-right text-muted">{rows == null ? "not created" : `${rows} row${rows === 1 ? "" : "s"}`}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </div>
  );
}
