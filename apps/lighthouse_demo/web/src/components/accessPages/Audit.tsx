import { Loader2 } from "lucide-react";

import { Org } from "../../api";
import { Card } from "../Page";
import { Badge, Empty, ErrorNotice, Pagination, usePageState } from "../ui";
import { th, td } from "./shared";
import { useAuditEvents } from "./useAccessData";

export function Audit({ org }: { org: Org }) {
  const pager = usePageState([org.org_id]);
  const { rows, total, error } = useAuditEvents(org, pager);
  const tone = (o: string) => (o === "allow" ? "ok" : o === "would_deny" ? "warn" : "bad");
  return (
    <Card>
      <div className="px-3 py-2 border-b border-line text-sm text-muted">
        Sign-ins, role changes and refused actions in {org.name}, newest first. No prompt or response text is kept here.
      </div>
      <ErrorNotice error={error} className="m-3" compact />
      {rows === null ? (
        <div className="p-6 grid place-items-center text-muted">
          <Loader2 size={16} className="animate-spin" />
        </div>
      ) : rows.length === 0 ? (
        <Empty>No access events yet.</Empty>
      ) : (
        <table className="w-full text-sm">
          <thead className="text-xs text-muted border-b border-line">
            <tr>
              <th className={th}>When</th>
              <th className={th}>Action</th>
              <th className={th}>Outcome</th>
              <th className={th}>Reason</th>
              <th className={th}>Target</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((e) => (
              <tr key={e.event_id} className="border-b border-line last:border-0">
                <td className={`${td} text-xs text-muted whitespace-nowrap`}>{e.occurred_at?.replace("T", " ").slice(0, 19)}</td>
                <td className={`${td} font-mono text-xs`}>{e.action}</td>
                <td className={td}>
                  <Badge tone={tone(e.outcome)}>{e.outcome.replace("_", " ")}</Badge>
                </td>
                <td className={`${td} text-xs`}>{e.reason ?? ""}</td>
                <td className={`${td} text-xs text-muted`}>
                  {e.target_type ? `${e.target_type}${e.target_id ? ` ${e.target_id}` : ""}` : ""}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <Pagination total={total} page={pager.page} size={pager.size} onPage={pager.setPage} onSize={pager.setSize} />
    </Card>
  );
}
