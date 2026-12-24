import { ClipboardCheck, FlaskConical } from "lucide-react";
import { fmt } from "../../api";
import { Card } from "../Page";
import { Badge, btn, IconButton, OpenButton, usePagination, Verdict } from "../ui";

export function RunsTable({
  runs,
  onOpenRun,
  onReview,
  onRunEval,
}: {
  runs: any[];
  onOpenRun: (id: string) => void;
  onReview: (id: string) => void;
  onRunEval?: () => void;
}) {
  const page = usePagination(runs, [runs.length]);
  if (!runs.length)
    return (
      <Card className="p-6 text-center">
        <div className="text-sm text-muted mb-3">No evaluation of this version yet.</div>
        {onRunEval && (
          <button onClick={onRunEval} className={btn.primary}>
            <FlaskConical size={14} /> Run evaluation
          </button>
        )}
      </Card>
    );
  // Responsive: Judge/Dataset hide on narrower widths, the table scrolls if still too wide, and the
  // actions column stays pinned on the right so it is never clipped.
  const th = "text-left font-medium px-3 py-2 whitespace-nowrap";
  return (
    <Card className="overflow-hidden">
      <div className="overflow-x-auto scrollbar-thin">
        <table className="w-full text-sm">
          <thead className="text-xs text-muted">
            <tr>
              <th className={th}>Finished</th>
              <th className={th}>Model</th>
              <th className={`${th} hidden xl:table-cell`}>Judge</th>
              <th className={`${th} hidden 2xl:table-cell`}>Golden dataset</th>
              <th className={th}>Cases</th>
              <th className={th}>Combined</th>
              <th className={th}>Verdict</th>
              <th className={th}>Review</th>
              <th className={`${th} sticky right-0 bg-panel shadow-[-8px_0_8px_-8px_rgba(0,0,0,0.15)]`}>Actions</th>
            </tr>
          </thead>
          <tbody>
            {page.visible.map((r) => (
              <tr key={r.run_id} className="group border-t border-line hover:bg-sunken">
                <td className="px-3 py-2 text-muted whitespace-nowrap">{fmt.when(r.finished_at)}</td>
                <td className="px-3 py-2 whitespace-nowrap">{r.model_key}</td>
                <td className="px-3 py-2 text-muted whitespace-nowrap hidden xl:table-cell">{r.judge_model_key ?? "–"}</td>
                <td className="px-3 py-2 text-muted whitespace-nowrap hidden 2xl:table-cell">{r.dataset_version ?? "–"}</td>
                <td className="px-3 py-2">{r.cases}</td>
                <td className="px-3 py-2 whitespace-nowrap">{fmt.pct(r.combined_score)}</td>
                <td className="px-3 py-2">
                  <Verdict value={r.verdict} />
                </td>
                <td className="px-3 py-2">
                  {r.review ? (
                    <Badge tone={r.review.decision === "approved" ? "ok" : "bad"}>{r.review.decision}</Badge>
                  ) : (
                    <span className="text-xs text-muted">–</span>
                  )}
                </td>
                <td className="px-3 py-2 whitespace-nowrap text-xs sticky right-0 bg-panel group-hover:bg-sunken shadow-[-8px_0_8px_-8px_rgba(0,0,0,0.15)]">
                  <span className="inline-flex gap-1">
                    <OpenButton name={`the run of ${fmt.when(r.finished_at)}`} tip="Open run" onClick={() => onOpenRun(r.run_id)} />
                    <IconButton
                      icon={ClipboardCheck}
                      label={`Review the run of ${fmt.when(r.finished_at)}`}
                      tip="Review the evidence and decide"
                      onClick={() => onReview(r.run_id)}
                    />
                  </span>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {page.control}
    </Card>
  );
}
