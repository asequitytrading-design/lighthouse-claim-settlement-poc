// Doctor (docs/spec-workspace-v2.md, Track C): the access you have and lack on this workspace, what differs
// from config/workspace.yaml, and the requests to send the workspace administrator. Read-only: the checks
// only read, and run as the account this app is signed in with (your own login when the app runs on your
// laptop, the app's service principal when it is deployed). The command `lighthouse platform doctor` and
// notebook 00 step 0a run the same checks before any app exists.
import { useEffect, useMemo, useState } from "react";
import { Check, Copy, Loader2, Stethoscope } from "lucide-react";
import { api, DoctorFinding, DoctorResult, DoctorStatus, QueueJob } from "../api";
import { RunningInBackground, useActivity, useJob } from "./Activity";
import Page, { Card } from "./Page";
import { Badge, btn, CodeBlock, Empty, ErrorNotice, Tabs, usePagination } from "./ui";

const th = "text-left font-medium px-3 py-2 whitespace-nowrap";
const td = "px-3 py-2 align-top";
const TONE: Record<DoctorStatus, string> = { MISSING: "bad", UNKNOWN: "warn", OK: "ok" };
type Group = DoctorFinding["group"];
type Filter = "all" | DoctorStatus;
const GROUPS: { id: Group; label: string; hint: string }[] = [
  {
    id: "access",
    label: "Access",
    hint: "What this account can do on the workspace: catalog and schema rights, SQL warehouse, models, Vector Search, Genie, managed MCP, Apps, Lakebase, experiment.",
  },
  {
    id: "config",
    label: "Configuration",
    hint: "Each value in config/workspace.yaml against the workspace. Replace the values shown; the doctor never edits files.",
  },
  {
    id: "code",
    label: "Code",
    hint: "Workspace-specific values found outside config/workspace.yaml. Catalog names and model services are informational until every consumer reads the workspace file.",
  },
];
const where = (f: DoctorFinding) => (f.file ? (f.line ? `${f.file}:${f.line}` : f.file) : "");

export default function DoctorPage({ onOpenJob }: { onOpenJob: (id: string) => void }) {
  const [result, setResult] = useState<(DoctorResult & { job?: QueueJob }) | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [jobId, setJobId] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const { started } = useActivity();
  // Q5: a run is a background job (platform.doctor); the page follows it and reads the result when it ends
  const { job } = useJob(jobId);
  const load = () =>
    api
      .doctor()
      .then((r) => {
        setResult(r);
        if (r.job && (r.job.status === "queued" || r.job.status === "running")) setJobId(r.job.job_id); // a run still going
      })
      .catch(setError);
  useEffect(() => {
    load();
  }, []);
  const ended = job != null && job.status !== "queued" && job.status !== "running";
  useEffect(() => {
    if (ended) load();
  }, [ended, job?.job_id]);
  const running = starting || (job != null && !ended);
  const run = () => {
    setStarting(true);
    setError(null);
    api
      .runDoctor()
      .then((r) => {
        if ("job_id" in r) {
          started(r);
          setJobId(r.job_id);
        } else setResult(r);
      })
      .catch(setError)
      .finally(() => setStarting(false));
  };
  return (
    <Page
      title="Doctor"
      subtitle="What this workspace allows, and what to ask its administrator for"
      actions={
        result?.available === false ? undefined : (
          <button onClick={run} disabled={running} className={btn.primary}>
            {running ? <Loader2 size={14} className="animate-spin" /> : <Stethoscope size={14} />} {running ? "Running…" : "Run doctor"}
          </button>
        )
      }
    >
      <ErrorNotice error={error} className="mb-4" onRetry={run} />
      <RunningInBackground job={job} onOpen={() => jobId && onOpenJob(jobId)} />
      {ended && job?.notice && <ErrorNotice error={job.notice} className="mb-4" onRetry={run} />}
      {result == null && error == null && <Card className="p-4 text-sm text-muted">Loading…</Card>}
      {result?.available === false && <Card className="p-4 text-sm">{result.reason}</Card>}
      {result?.available === true && !result.ran && !running && (
        <Card className="p-4 text-sm text-muted">
          The doctor has not run yet. Run it to list what this account can and cannot do on the workspace, which values in{" "}
          <code>config/workspace.yaml</code> differ, and the requests to send the administrator. It only reads: nothing is created or
          changed.
        </Card>
      )}
      {result?.available === true && result.ran && <Report r={result} />}
    </Page>
  );
}

function Report({ r }: { r: Extract<DoctorResult, { ran: true }> }) {
  const [group, setGroup] = useState<Group>("access");
  const [filter, setFilter] = useState<Filter>("all");
  const inGroup = useMemo(() => r.findings.filter((f) => f.group === group), [r, group]);
  const rows = inGroup.filter((f) => filter === "all" || f.status === filter);
  const { visible, control } = usePagination(rows, [group, filter, r]);
  const count = (g: Group) => r.findings.filter((f) => f.group === g && f.status !== "OK").length;
  const missingAsks = r.asks.filter((a) => a.status === "MISSING");
  const laterAsks = r.asks.filter((a) => a.status === "UNKNOWN");
  const spec = GROUPS.find((g) => g.id === group)!;
  return (
    <div className="space-y-4">
      <Card className="p-4">
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-sm">
          <span className="text-muted">Checked as</span>
          <span className="font-medium">{r.runs_as || "an unknown account"}</span>
          <span className="text-muted">· {r.generated_at}</span>
          <div className="ml-auto flex items-center gap-2">
            <Badge tone="bad">{r.counts.MISSING} missing</Badge>
            <Badge tone="warn">{r.counts.UNKNOWN} unknown</Badge>
            <Badge tone="ok">{r.counts.OK} ok</Badge>
          </div>
        </div>
        <div className="text-xs text-muted mt-2">
          The checks run as the account this app is signed in with: your own login when the app runs on your laptop, the app's service
          principal when it is deployed. {r.ok ? "Nothing is missing." : "The setup stops at the missing items until they are fixed."}
        </div>
      </Card>

      <Card className="p-4">
        <div className="flex items-center gap-3 mb-2">
          <div className="font-medium text-sm">Ask your administrator</div>
          {missingAsks.length > 0 && <CopyRequests asks={missingAsks} />}
        </div>
        {missingAsks.length === 0 ? (
          <div className="text-sm text-muted">Nothing is missing, so there is nothing to ask for.</div>
        ) : (
          <ul className="space-y-1.5 text-sm">
            {missingAsks.map((a, i) => (
              <li key={i} className="flex gap-2">
                <Badge tone="bad">{a.item}</Badge>
                <span className="min-w-0 break-words">{a.ask}</span>
              </li>
            ))}
          </ul>
        )}
        {laterAsks.length > 0 && (
          <details className="mt-3 text-sm">
            <summary className="cursor-pointer text-muted">Only if the step fails ({laterAsks.length})</summary>
            <ul className="space-y-1.5 mt-2">
              {laterAsks.map((a, i) => (
                <li key={i} className="flex gap-2">
                  <Badge tone="warn">{a.item}</Badge>
                  <span className="min-w-0 break-words">{a.ask}</span>
                </li>
              ))}
            </ul>
          </details>
        )}
      </Card>

      <Card className="overflow-hidden">
        <div className="px-4 pt-3">
          <Tabs
            tabs={GROUPS.map((g) => ({
              id: g.id,
              label: (
                <>
                  {g.label}
                  {count(g.id) > 0 && <span className="ml-1.5 text-xs text-muted">{count(g.id)}</span>}
                </>
              ),
            }))}
            value={group}
            onChange={(g) => setGroup(g as Group)}
          />
          <div className="flex items-center gap-3 text-sm pb-2">
            <span className="text-muted text-xs">{spec.hint}</span>
            <div className="ml-auto inline-flex rounded-lg border border-line overflow-hidden text-xs shrink-0">
              {(["all", "MISSING", "UNKNOWN", "OK"] as const).map((k) => (
                <button
                  key={k}
                  onClick={() => setFilter(k)}
                  className={`px-2.5 py-1 ${filter === k ? "bg-sunken font-medium" : "text-muted hover:bg-sunken"}`}
                >
                  {k === "all" ? "All" : k.charAt(0) + k.slice(1).toLowerCase()}
                </button>
              ))}
            </div>
          </div>
        </div>
        {rows.length === 0 ? (
          <Empty>Nothing to show for this filter.</Empty>
        ) : (
          <div className="overflow-x-auto scrollbar-thin">
            <table className="w-full text-sm">
              <thead className="text-xs text-muted">
                <tr>
                  <th className={th}>Status</th>
                  <th className={th}>{group === "access" ? "Area" : "Item"}</th>
                  {group === "access" ? (
                    <>
                      <th className={th}>Result</th>
                      <th className={th}>What to ask for</th>
                    </>
                  ) : (
                    <>
                      <th className={th}>Where</th>
                      <th className={th}>Value in the file</th>
                      {group === "config" && <th className={th}>Found in the workspace</th>}
                      <th className={th}>{group === "code" ? "Move it to" : "Replace with"}</th>
                    </>
                  )}
                </tr>
              </thead>
              <tbody>
                {visible.map((f, i) => (
                  <tr key={`${f.item}-${where(f)}-${i}`} className="border-t border-line">
                    <td className={td}>
                      <Badge tone={TONE[f.status]}>{f.status.toLowerCase()}</Badge>
                    </td>
                    <td className={`${td} whitespace-nowrap font-medium`}>{f.item}</td>
                    {group === "access" ? (
                      <>
                        <td className={`${td} min-w-[16rem]`}>{f.found_in_workspace || "–"}</td>
                        <td className={`${td} text-muted min-w-[16rem] break-words`}>{f.ask || "–"}</td>
                      </>
                    ) : (
                      <>
                        <td className={`${td} whitespace-nowrap`}>
                          <code className="text-xs">{where(f) || "–"}</code>
                        </td>
                        <td className={`${td} break-all`}>
                          <code className="text-xs">{f.value_in_file || "–"}</code>
                        </td>
                        {group === "config" && <td className={`${td} text-muted`}>{f.found_in_workspace || "–"}</td>}
                        <td className={`${td} break-words`}>{f.replace_with || "–"}</td>
                      </>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {rows.length > 0 && <div className="px-4 py-2 border-t border-line">{control}</div>}
      </Card>

      {r.suggested_yaml && (
        <Card className="p-4">
          <CodeBlock
            code={r.suggested_yaml}
            label="Values found in the workspace: review them and copy what applies into config/workspace.yaml"
          />
        </Card>
      )}
    </div>
  );
}

function CopyRequests({ asks }: { asks: { item: string; ask: string }[] }) {
  const [copied, setCopied] = useState(false);
  const copy = () => {
    const text = asks.map((a) => `- ${a.item}: ${a.ask}`).join("\n");
    navigator.clipboard
      ?.writeText(text)
      .then(() => {
        setCopied(true);
        setTimeout(() => setCopied(false), 1500);
      })
      .catch(() => {});
  };
  return (
    <button onClick={copy} className={btn.secondary}>
      {copied ? <Check size={14} className="text-ok" /> : <Copy size={14} />} {copied ? "Copied" : "Copy requests"}
    </button>
  );
}
