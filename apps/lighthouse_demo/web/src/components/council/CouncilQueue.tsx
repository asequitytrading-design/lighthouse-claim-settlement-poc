// Model Management, Council: what the model council has to look at (MM11). Score cards first; the queue is the register
// filtered on the server (waiting, review overdue, ending soon) and paged there. Approvals imported from a file can be
// confirmed many at a time; everything else opens one model's page, where the decision is made.
import { useEffect, useState } from "react";
import { CalendarClock, CheckCheck, Download, FileCheck2, ListChecks, Timer } from "lucide-react";
import { api, RegisterList } from "../../api";
import { announce } from "../a11y";
import { day } from "../ModelNotice";
import { statusLabel, TONE, USE_LABEL } from "../ModelRegister";
import { Card } from "../Page";
import { Badge, btn, Empty, ErrorNotice, OpenButton, Pagination, Stat, usePageState } from "../ui";
import { ConfirmApprovals } from "./ConfirmApprovals";

type View = "waiting" | "to_confirm" | "review_overdue" | "ending_soon";
const VIEWS: { id: View; label: string }[] = [
  { id: "waiting", label: "Waiting for a decision" },
  { id: "to_confirm", label: "Approvals to confirm" },
  { id: "review_overdue", label: "Review overdue" },
  { id: "ending_soon", label: "Ending soon" },
];

export function CouncilQueue({ onOpen }: { onOpen: (id: string) => void }) {
  const [view, setView] = useState<View>("waiting");
  const [list, setList] = useState<RegisterList | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [chosen, setChosen] = useState<string[]>([]);
  const [confirming, setConfirming] = useState(false);
  const [done, setDone] = useState(0); // counts confirmations, so the queue is read again after one
  const { page, size, setPage, setSize, offset } = usePageState([view]);
  useEffect(() => {
    let current = true;
    api
      .modelRegister(size, offset, { status: view })
      .then((l) => {
        if (!current) return;
        setList(l);
        setError(null);
        setChosen((c) => c.filter((id) => l.entries.some((e) => e.register_id === id && e.status === "to_confirm")));
      })
      .catch((e) => current && setError(e));
    return () => {
      current = false;
    };
  }, [view, size, offset, done]);

  const counts = list?.counts;
  const canDecide = !!list?.can_decide;
  const confirmable = (list?.entries ?? []).filter((e) => e.status === "to_confirm");
  const toggle = (id: string) => setChosen((c) => (c.includes(id) ? c.filter((x) => x !== id) : [...c, id]));
  const card = (id: View) => () => setView(id);
  return (
    <>
      <ErrorNotice error={error} />
      <div className="grid grid-cols-2 md:grid-cols-4 gap-3 mb-3">
        <Stat
          icon={ListChecks}
          label="Waiting for a decision"
          value={counts ? counts.proposed + counts.to_confirm : "–"}
          tone={counts?.proposed || counts?.to_confirm ? "accent" : undefined}
          note="Proposed and approvals to confirm"
          onClick={card("waiting")}
        />
        <Stat
          icon={FileCheck2}
          label="Approvals to confirm"
          value={counts?.to_confirm ?? "–"}
          tone={counts?.to_confirm ? "warn" : undefined}
          note="Approved before, from a file"
          onClick={card("to_confirm")}
        />
        <Stat
          icon={Timer}
          label="Review overdue"
          value={counts?.review_overdue ?? "–"}
          tone={counts?.review_overdue ? "warn" : undefined}
          note="Still allowed until decided"
          onClick={card("review_overdue")}
        />
        <Stat
          icon={CalendarClock}
          label="Ending soon"
          value={counts?.ending_soon ?? "–"}
          tone={counts?.ending_soon ? "warn" : undefined}
          note="Retired by the provider within 90 days"
          onClick={card("ending_soon")}
        />
      </div>
      {list == null && error == null && <Card className="p-4 text-sm text-muted">Loading the queue…</Card>}
      {list && (
        <Card className="overflow-hidden">
          <div className="px-4 pt-3 pb-2 flex flex-wrap items-center gap-3 text-sm">
            <div role="group" aria-label="Queue" className="inline-flex rounded-lg border border-line overflow-hidden">
              {VIEWS.map((v) => (
                <button
                  key={v.id}
                  onClick={() => setView(v.id)}
                  aria-pressed={view === v.id}
                  className={`px-3 py-1.5 whitespace-nowrap ${view === v.id ? "bg-sunken font-medium" : "hover:bg-sunken/60"}`}
                >
                  {v.label}
                </button>
              ))}
            </div>
            <span className="ml-auto flex flex-wrap gap-2">
              <a
                href="/api/platform/model-register/decisions/export"
                download="model-council-decisions.csv"
                className={`${btn.secondary} !inline-flex`}
              >
                <Download size={14} /> Export decisions
              </a>
              {canDecide && confirmable.length > 0 && (
                <button onClick={() => setConfirming(true)} disabled={chosen.length === 0} className={btn.primary}>
                  <CheckCheck size={14} /> Confirm {chosen.length || ""} {chosen.length === 1 ? "approval" : "approvals"}
                </button>
              )}
            </span>
          </div>
          {list.entries.length === 0 ? (
            <Empty>Nothing here for the council.</Empty>
          ) : (
            <div className="overflow-x-auto scrollbar-thin">
              <table className="w-full text-sm">
                <thead className="text-xs text-muted">
                  <tr>
                    {canDecide && confirmable.length > 0 && (
                      <th className="px-3 py-2 text-left font-medium">
                        <span className="sr-only">Choose to confirm</span>
                      </th>
                    )}
                    {["Model", "Versions", "Used for", "Status", "Reference", "Review", "Retires", "Proposed by"].map((h) => (
                      <th key={h} className="px-3 py-2 text-left font-medium">
                        {h}
                      </th>
                    ))}
                    <th className="px-3 py-2 text-left font-medium">Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {list.entries.map((e) => {
                    const name = `${e.model} ${e.versions}`.trim();
                    return (
                      <tr key={e.register_id} className="border-t border-line align-top">
                        {canDecide && confirmable.length > 0 && (
                          <td className="px-3 py-2">
                            {e.status === "to_confirm" && (
                              <input
                                type="checkbox"
                                checked={chosen.includes(e.register_id)}
                                onChange={() => toggle(e.register_id)}
                                aria-label={`Choose ${name} to confirm`}
                              />
                            )}
                          </td>
                        )}
                        <td className="px-3 py-2">
                          <div className="font-medium">{e.model}</div>
                          <div className="text-xs text-muted">
                            {e.provider} · {e.type}
                          </div>
                        </td>
                        <td className="px-3 py-2 whitespace-nowrap">{e.versions || <span className="text-muted">no version</span>}</td>
                        <td className="px-3 py-2">
                          {e.uses.length ? e.uses.map((u) => USE_LABEL[u] ?? u).join(", ") : <span className="text-muted">none</span>}
                        </td>
                        <td className="px-3 py-2 whitespace-nowrap">
                          <Badge tone={TONE[e.status]}>{statusLabel(e.status)}</Badge>
                        </td>
                        <td className="px-3 py-2">{e.reference ?? <span className="text-muted">–</span>}</td>
                        <td className="px-3 py-2 whitespace-nowrap">
                          {e.review_on ? day(e.review_on) : <span className="text-muted">–</span>}
                          {e.review_overdue && (
                            <div>
                              <Badge tone="warn">Review overdue</Badge>
                            </div>
                          )}
                        </td>
                        <td className="px-3 py-2 whitespace-nowrap">
                          {e.retires_on ? day(e.retires_on) : <span className="text-muted">–</span>}
                        </td>
                        <td className="px-3 py-2">{e.proposed_by ?? <span className="text-muted">–</span>}</td>
                        <td className="px-3 py-2 whitespace-nowrap">
                          <OpenButton name={name} onClick={() => onOpen(e.register_id)} />
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
          <Pagination total={list.total} page={page} size={size} onPage={setPage} onSize={setSize} />
        </Card>
      )}
      {confirming && (
        <ConfirmApprovals
          entries={confirmable.filter((e) => chosen.includes(e.register_id))}
          onClose={() => setConfirming(false)}
          onDone={(text) => {
            setConfirming(false);
            setChosen([]);
            setDone((n) => n + 1);
            announce(text);
          }}
        />
      )}
    </>
  );
}
