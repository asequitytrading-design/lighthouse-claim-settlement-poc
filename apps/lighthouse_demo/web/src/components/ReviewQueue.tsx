// Review & publish (docs/spec-workspace-v2.md, A3): the queue of prompt versions waiting for a human
// decision across every prompt, each with the evaluation run it would be decided on. Deciding and
// publishing happen on the version's existing review page; this page only finds the work.
import { useAccess } from "./Access";
import { ReactNode, useEffect, useState } from "react";
import { ClipboardCheck, ExternalLink, FlaskConical, RefreshCw } from "lucide-react";
import { api, fmt, forMe, QueueEntry, ReviewQueue as Queue } from "../api";
import Page, { Card } from "./Page";
import { Badge, btn, Empty, ErrorNotice, usePagination, verdictTone } from "./ui";
import { useJobs } from "./EvalJobs";

type Open = (name: string, version: string, runId?: string) => void;
const th = "text-left font-medium px-3 py-2 whitespace-nowrap";
const td = "px-3 py-2 align-top";
const ver = (v: string) => (/^\d+$/.test(v) ? `v${v}` : v);

export default function ReviewQueue({ onOpen }: { onOpen: Open }) {
  const [queue, setQueue] = useState<Queue | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [tick, setTick] = useState(0);
  const { can } = useAccess();
  const decides = can("prompt.version.approve") || can("prompt.version.publish");
  useEffect(() => {
    let live = true;
    setError(null);
    api.reviewQueue().then((q) => { if (live) setQueue(q); }).catch((e) => { if (live) { setQueue(null); setError(e); } });
    return () => { live = false; };
  }, [tick]);
  const refresh = <button onClick={() => setTick((t) => t + 1)} className={btn.secondary} title="Reload the queue"><RefreshCw size={14} /> Refresh</button>;

  return (
    <Page title="Review & Publish" actions={refresh}
          subtitle="Prompt versions waiting for a human decision, across every prompt, with the evaluation run each would be decided on. A verdict is evidence for the reviewer, never an approval; publishing is a separate step.">
      <ErrorNotice error={error} onRetry={() => setTick((t) => t + 1)} />
      {queue == null && error == null && <Card className="p-4 text-sm text-muted">Loading the review queue…</Card>}
      {queue && (
        <div className="space-y-4">
          <div className="flex flex-wrap gap-2 text-sm">
            <Badge tone={queue.pending.length ? "warn" : "muted"}>{queue.pending.length} waiting for review</Badge>
            <Badge tone={queue.approved.length ? "accent" : "muted"}>{queue.approved.length} approved, not published</Badge>
            {decides && <Badge tone={forMe(queue.pending).length + forMe(queue.approved).length ? "accent" : "muted"}>
              {forMe(queue.pending).length + forMe(queue.approved).length} for you to decide</Badge>}
          </div>
          {queue.unavailable.length > 0 && (
            <Card className="p-3 text-sm border-warn/40 bg-warn/5">
              <div className="font-medium text-warn mb-1">Some prompts could not be read, so their versions are not listed</div>
              <ul className="list-disc pl-5 text-muted">{queue.unavailable.map((u) => <li key={u.name}>{u.short_name}: {u.detail}</li>)}</ul>
            </Card>
          )}
          <Pending entries={queue.pending} onOpen={onOpen} />
          <Approved entries={queue.approved} onOpen={onOpen} />
          <Decided entries={queue.decided} onOpen={onOpen} />
        </div>
      )}
    </Page>
  );
}

// The short name, plus the full registry name when it says more (two locations can hold the same short name).
function PromptName({ e }: { e: QueueEntry }) {
  return <div><div className="font-medium">{e.short_name}</div>{e.name !== e.short_name && <div className="text-[11px] text-muted">{e.name}</div>}</div>;
}

function Evidence({ e }: { e: QueueEntry }) {
  if (e.evidence_error) return <span className="text-warn text-xs">{e.evidence_error}</span>;
  const r = e.evidence;
  if (!r) return <span className="text-muted text-xs whitespace-nowrap">No evaluation yet</span>;
  return (
    <div className="space-y-0.5">
      <div className="flex items-center gap-1.5">
        <Badge tone={verdictTone(r.verdict)}>{r.verdict ?? "no verdict"}</Badge>
        <span className="text-xs">{r.combined_score == null ? "–" : Number(r.combined_score).toFixed(2)}</span>
        {(e.runs ?? 0) > 1 && <span className="text-[11px] text-muted">latest of {e.runs} runs</span>}
      </div>
      <div className="text-[11px] text-muted whitespace-nowrap">{r.model_key ?? "–"} · {r.dataset_name ?? "–"}{r.dataset_version ? ` ${r.dataset_version}` : ""} · {fmt.when(r.finished_at)}</div>
    </div>
  );
}

function Section({ title, hint, children }: { title: string; hint: string; children: ReactNode }) {
  return (
    <Card className="overflow-hidden">
      <div className="px-4 pt-3 pb-2">
        <div className="font-medium">{title}</div>
        <div className="text-xs text-muted">{hint}</div>
      </div>
      {children}
    </Card>
  );
}

function Pending({ entries, onOpen }: { entries: QueueEntry[]; onOpen: Open }) {
  const { visible, control } = usePagination(entries);
  const { can } = useAccess();
  const { openDialog } = useJobs();
  const evaluate = async (e: QueueEntry) => {
    const { versions } = await api.promptVersions(e.name);
    openDialog({ promptName: e.name, version: e.version, versions: versions.map((v) => v.version) });
  };
  return (
    <Section title="Waiting for review" hint="Oldest first. Review opens the version's review page on its latest evaluation run.">
      {entries.length === 0 ? <Empty>Nothing is waiting for review.</Empty> : (
        <div className="overflow-x-auto scrollbar-thin"><table className="w-full text-sm">
          <thead className="text-xs text-muted"><tr><th className={th}>Prompt</th><th className={th}>Version</th><th className={th}>Registered</th>
            <th className={th}>Change note</th><th className={th}>Evidence</th><th className={th}></th></tr></thead>
          <tbody>{visible.map((e) => (
            <tr key={`${e.name}:${e.version}`} className="border-t border-line">
              <td className={`${td} whitespace-nowrap`} title={e.name}><PromptName e={e} /></td>
              <td className={td}><span className="inline-flex items-center gap-2">{ver(e.version)}{e.yours && <Badge tone="muted">yours</Badge>}</span></td>
              <td className={`${td} whitespace-nowrap text-muted`}>{fmt.when(e.created_ms)}</td>
              <td className={`${td} max-w-xs`}><span className="line-clamp-2">{e.commit_message || "–"}</span></td>
              <td className={td}><Evidence e={e} /></td>
              <td className={`${td} text-right whitespace-nowrap`}>
                {e.evidence
                  ? <button onClick={() => onOpen(e.name, e.version, e.evidence!.run_id)} className={btn.primary}><ClipboardCheck size={14} /> Review</button>
                  : <span className="inline-flex gap-2">
                      {can("eval.run") && <button onClick={() => evaluate(e)} className={btn.secondary}><FlaskConical size={14} /> Run evaluation</button>}
                      <button onClick={() => onOpen(e.name, e.version)} className={btn.link}>Open version</button>
                    </span>}
              </td>
            </tr>
          ))}</tbody>
        </table></div>
      )}
      {entries.length > 0 && <div className="px-3 pb-2">{control}</div>}
    </Section>
  );
}

function Approved({ entries, onOpen }: { entries: QueueEntry[]; onOpen: Open }) {
  const { visible, control } = usePagination(entries);
  return (
    <Section title="Approved, not published" hint="Approved on evidence but not serving yet: the copilot, the Playground and evaluations against @champion still use the published version.">
      {entries.length === 0 ? <Empty>No approved version is waiting to be published.</Empty> : (
        <div className="overflow-x-auto scrollbar-thin"><table className="w-full text-sm">
          <thead className="text-xs text-muted"><tr><th className={th}>Prompt</th><th className={th}>Version</th><th className={th}>Approved by</th>
            <th className={th}>Approved</th><th className={th}>Evidence</th><th className={th}></th></tr></thead>
          <tbody>{visible.map((e) => (
            <tr key={`${e.name}:${e.version}`} className="border-t border-line">
              <td className={`${td} whitespace-nowrap`} title={e.name}><PromptName e={e} /></td>
              <td className={td}>{ver(e.version)}</td>
              <td className={td}><Reviewer e={e} /></td>
              <td className={`${td} whitespace-nowrap text-muted`}>{fmt.when(e.review?.decided_at)}</td>
              <td className={td}><Evidence e={e} /></td>
              <td className={`${td} text-right whitespace-nowrap`}>
                <button onClick={() => onOpen(e.name, e.version, e.review?.run_id ?? e.evidence?.run_id)} className={btn.secondary}><ExternalLink size={14} /> Open to publish</button>
              </td>
            </tr>
          ))}</tbody>
        </table></div>
      )}
      {entries.length > 0 && <div className="px-3 pb-2">{control}</div>}
    </Section>
  );
}

function Reviewer({ e }: { e: QueueEntry }) {
  return <span className="inline-flex items-center gap-2 whitespace-nowrap">{e.review?.reviewer ?? "–"}
    {e.review?.self_approved === "true" && <Badge tone="warn">Self-approved</Badge>}</span>;
}

const DECISION_TONE: Record<string, string> = { published: "ok", approved: "accent", rejected: "bad" };

function Decided({ entries, onOpen }: { entries: QueueEntry[]; onOpen: Open }) {
  const { visible, control } = usePagination(entries);
  return (
    <Section title="Recent decisions" hint="The latest approvals, rejections and publications, newest first: the audit trail of who decided what, on which evidence.">
      {entries.length === 0 ? <Empty>No decisions recorded yet.</Empty> : (
        <div className="overflow-x-auto scrollbar-thin"><table className="w-full text-sm">
          <thead className="text-xs text-muted"><tr><th className={th}>Prompt</th><th className={th}>Version</th><th className={th}>Status</th>
            <th className={th}>Reviewer</th><th className={th}>Decided</th><th className={th}>Rationale</th><th className={th}></th></tr></thead>
          <tbody>{visible.map((e) => (
            <tr key={`${e.name}:${e.version}`} className="border-t border-line">
              <td className={`${td} whitespace-nowrap`} title={e.name}><PromptName e={e} /></td>
              <td className={td}>{ver(e.version)}</td>
              <td className={td}><Badge tone={DECISION_TONE[e.status] ?? "muted"}>{e.status}</Badge></td>
              <td className={td}><Reviewer e={e} /></td>
              <td className={`${td} whitespace-nowrap text-muted`}>{fmt.when(e.review?.decided_at)}</td>
              <td className={`${td} max-w-sm`}><span className="line-clamp-2" title={e.review?.rationale}>{e.review?.rationale ?? "–"}</span></td>
              <td className={`${td} text-right`}><button onClick={() => onOpen(e.name, e.version, e.review?.run_id)} className={btn.link}>Open</button></td>
            </tr>
          ))}</tbody>
        </table></div>
      )}
      {entries.length > 0 && <div className="px-3 pb-2">{control}</div>}
    </Section>
  );
}
