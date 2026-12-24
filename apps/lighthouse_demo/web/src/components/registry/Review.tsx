import { ReactNode, useEffect, useMemo, useState } from "react";
import { useAccess } from "../Access";
import { CheckCircle2, FlaskConical, Loader2, Pencil, Rocket, ShieldCheck, Wand2, XCircle } from "lucide-react";
import { api, errorText, fmt, PromptVersion } from "../../api";
import { Card } from "../Page";
import { Badge, btn, Empty, IconButton, InfoButton, MlflowLink, Verdict } from "../ui";
import { JobCard } from "../EvalJobs";
import { reviewQueueChanged } from "../../lib/reviewQueue";

export function Review({
  name,
  version,
  runs,
  runId,
  onDone,
  onPickRun,
  onOpenRun,
  onRunEval,
  readOnly = false,
}: {
  name: string;
  version: PromptVersion;
  runs: any[];
  runId?: string;
  onDone: () => void;
  onPickRun: (id: string) => void;
  onOpenRun: (id: string) => void;
  onRunEval?: () => void;
  readOnly?: boolean;
}) {
  const [decision, setDecision] = useState<"approved" | "rejected">("approved");
  const { canOwn, me } = useAccess(); // the API enforces the same rules (separation of duties, AC8/AC13)
  const author = version.tags?.lighthouse_author_principal;
  const mine = !!author && author === me?.principal?.principal_id;
  const selfBlocked = mine && me?.active_org?.self_approval === "blocked"; // the org wants another approver
  const selfApproved = version.review?.self_approved === "true";
  const [check, setCheck] = useState<any>(null);
  const [checking, setChecking] = useState(false);
  const [reviewer, setReviewer] = useState(() => {
    try {
      return localStorage.getItem("lh-reviewer") ?? "";
    } catch {
      return "";
    }
  });
  const [rationale, setRationale] = useState("");
  const [publish, setPublish] = useState(true);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ tone: string; text: string } | null>(null);
  const run = useMemo(() => runs.find((r) => r.run_id === runId) ?? null, [runs, runId]);

  useEffect(() => {
    setCheck(null);
    setMessage(null);
    if (!runId || readOnly) return;
    setChecking(true);
    api
      .review(name, version.version, runId, decision)
      .then(setCheck)
      .catch((e) => setMessage({ tone: "bad", text: errorText(e) }))
      .finally(() => setChecking(false));
  }, [runId, decision, version.version]);

  async function submit() {
    setBusy(true);
    setMessage(null);
    try {
      localStorage.setItem("lh-reviewer", reviewer);
    } catch {
      /* ignore */
    }
    try {
      const r = await api.decide(name, version.version, {
        run_id: runId!,
        decision,
        reviewer,
        rationale,
        publish: decision === "approved" && publish,
      });
      setMessage({
        tone: "ok",
        text: `Recorded ${r.decision} ${r.record_id.slice(0, 8)} by ${r.reviewer}${r.published ? ` and published: @champion → v${version.version}${r.previous_version ? ` (was v${r.previous_version})` : ""}` : ""}.`,
      });
      setRationale("");
      reviewQueueChanged(); // the left panel's count and the queue ask again (X-66)
      onDone();
    } catch (e) {
      setMessage({ tone: "bad", text: errorText(e) });
    } finally {
      setBusy(false);
    }
  }

  async function doPublish() {
    setBusy(true);
    setMessage(null);
    try {
      const r = await api.publish(name, version.version);
      reviewQueueChanged();
      setMessage({
        tone: "ok",
        text: `Published: @champion → v${r.version}${r.previous_version ? ` (was v${r.previous_version})` : ""}. The copilot, try and the Playground now load this version.`,
      });
      onDone();
    } catch (e) {
      setMessage({ tone: "bad", text: errorText(e) });
    } finally {
      setBusy(false);
    }
  }

  if (readOnly) return <Empty>Reviewed by the people who work on this prompt. The evaluations are on the Evaluations tab.</Empty>;
  const allowed = check?.allowed && reviewer.trim() && rationale.trim().length >= 20;
  return (
    <div className="space-y-4">
      {version.status === "approved" && (
        <Card className="p-4 flex items-center justify-between gap-4">
          <div className="text-sm">
            <div className="font-medium flex items-center gap-2">
              Approved, not published{selfApproved && <Badge tone="warn">Self-approved</Badge>}
            </div>
            <div className="text-muted">
              Approved by {version.review?.reviewer} on {version.review?.decided_at} (run {version.review?.run_id?.slice(0, 8)}).{" "}
            </div>
          </div>
          {!selfBlocked && canOwn("prompt.version.publish") && (
            <button onClick={doPublish} disabled={busy} className={btn.primary}>
              <Rocket size={14} /> Publish v{version.version}
            </button>
          )}
        </Card>
      )}
      {version.status === "published" && (
        <Card className="p-4 text-sm">
          <span className="font-medium">Published.</span>
          {selfApproved && (
            <>
              {" "}
              <Badge tone="warn">Self-approved</Badge>
            </>
          )}{" "}
          <span className="text-muted">
            Approved by {version.review?.reviewer} on {version.review?.decided_at}.
          </span>
        </Card>
      )}
      <Card className="p-4">
        <div className="text-sm font-medium mb-3 flex items-center gap-1.5">
          1. Choose the evaluation to decide on{" "}
          <InfoButton label="Which runs count">
            To approve, it must be a finished run of this version that is Ready, with every gate passed and today's scoring rules.
          </InfoButton>
        </div>
        {runs.length === 0 ? (
          <div className="text-sm text-muted flex items-center gap-3 flex-wrap">
            No evaluation run for version {version.version} yet.{" "}
            {onRunEval && (
              <>
                <button onClick={onRunEval} className={btn.secondary}>
                  <FlaskConical size={14} /> Run evaluation
                </button>
                <span className="text-xs">It appears here when it finishes.</span>
              </>
            )}
          </div>
        ) : (
          <div className="flex flex-wrap gap-2">
            {runs.map((r) => (
              <button
                key={r.run_id}
                onClick={() => onPickRun(r.run_id)}
                className={`text-left rounded-lg border px-3 py-2 text-xs ${runId === r.run_id ? "border-accent bg-accent/5" : "border-line hover:bg-sunken"}`}
              >
                <div className="flex items-center gap-2">
                  <span className="font-mono">{r.run_id.slice(0, 8)}</span>
                  <Verdict value={r.verdict} />
                </div>
                <div className="text-muted mt-0.5">
                  {fmt.pct(r.combined_score)} · {r.model_key} · {fmt.when(r.finished_at)}
                </div>
              </button>
            ))}
          </div>
        )}
      </Card>
      {runId && (
        <Card className="p-4">
          <div className="flex items-center justify-between mb-3">
            <div className="text-sm font-medium">2. Evidence checks</div>
            <div className="flex items-center gap-3 text-xs">
              <button onClick={() => onOpenRun(runId)} className={btn.link}>
                Open run in Evaluations
              </button>
              <MlflowLink url={run?.mlflow_url} name="this run" />
            </div>
          </div>
          <div className="flex gap-2 mb-3">
            {(["approved", "rejected"] as const)
              .filter((d) => (d === "approved" ? canOwn("prompt.version.approve") && !selfBlocked : canOwn("prompt.version.reject")))
              .map((d) => (
                <button
                  key={d}
                  onClick={() => setDecision(d)}
                  className={`text-sm rounded-lg border px-3 py-1.5 ${decision === d ? (d === "approved" ? "border-ok bg-ok/10 text-ok" : "border-bad bg-bad/10 text-bad") : "border-line hover:bg-sunken"}`}
                >
                  {d === "approved" ? "Approve" : "Reject"}
                </button>
              ))}
          </div>
          {selfBlocked && (
            <div className="text-sm text-muted mb-3">
              You registered this version, and {me?.active_org?.name ?? "this organization"} asks for another person to approve it. A
              developer, reviewer or org admin of the organization can approve it; you can still reject it.
            </div>
          )}
          {mine && !selfBlocked && canOwn("prompt.version.approve") && (
            <div className="text-sm text-muted mb-3">
              You registered this version. If you approve it, the decision is recorded as self-approved.
            </div>
          )}
          {checking && (
            <div className="text-sm text-muted">
              <Loader2 size={14} className="inline animate-spin mr-2" />
              Checking evidence…
            </div>
          )}
          {check && (
            <>
              <ul className="space-y-1.5 text-sm">
                {check.checks.map((c: any) => (
                  <li key={c.name} className="flex items-start gap-2">
                    {c.passed ? (
                      <CheckCircle2 size={16} className="text-ok mt-0.5 shrink-0" />
                    ) : (
                      <XCircle size={16} className="text-bad mt-0.5 shrink-0" />
                    )}
                    <span className="font-mono text-xs mt-0.5 w-40 shrink-0">{c.name}</span>
                    <span className="text-muted">{c.detail}</span>
                  </li>
                ))}
              </ul>
              <div className="mt-3 text-xs text-muted">
                Evidence: model {check.evidence.model_service} · judge {check.evidence.judge_model} · dataset {check.evidence.dataset}{" "}
                {check.evidence.dataset_version} · combined {fmt.pct(check.evidence.combined_score)} · hard gates{" "}
                {fmt.pct(check.evidence.hard_gate_pass_rate)} · @champion now{" "}
                {check.current_champion ? `v${check.current_champion}` : "unset"}
                {check.evidence.eval_config && (
                  <div>
                    Configuration {check.evidence.eval_config}: the always-on rules and {check.evidence.scorers} · pass from{" "}
                    {fmt.pct(Number(check.evidence.pass_threshold))}
                  </div>
                )}
              </div>
              {!check.allowed && (
                <div className="mt-3 text-sm rounded-lg bg-bad/10 text-bad px-3 py-2">
                  The evidence does not support {decision === "approved" ? "an approval" : "this decision"}. Nothing can be recorded on this
                  run.
                </div>
              )}
            </>
          )}
        </Card>
      )}
      {runId && check?.allowed && (
        <Card className="p-4">
          <div className="text-sm font-medium mb-3">3. Record the decision</div>
          <div className="grid md:grid-cols-2 gap-3">
            <label className="block">
              <div className="text-xs text-muted mb-1">Reviewer (name and role)</div>
              <input
                value={reviewer}
                onChange={(e) => setReviewer(e.target.value)}
                placeholder="e.g. A. Reviewer, operations lead"
                className="w-full rounded-lg border border-line bg-bg px-3 py-2 text-sm outline-none focus:border-accent/60"
              />
            </label>
            {decision === "approved" && (
              <label className="flex items-center gap-2 text-sm mt-5">
                <input type="checkbox" checked={publish} onChange={(e) => setPublish(e.target.checked)} />
                Publish now
              </label>
            )}
          </div>
          <label className="block mt-3">
            <div className="text-xs text-muted mb-1">Why? (at least 20 characters)</div>
            <textarea
              value={rationale}
              onChange={(e) => setRationale(e.target.value)}
              rows={3}
              placeholder="What you checked and why you decided this way"
              className="w-full rounded-lg border border-line bg-bg px-3 py-2 text-sm outline-none focus:border-accent/60"
            />
          </label>
          <div className="flex items-center gap-3 mt-3">
            <button onClick={submit} disabled={busy || !allowed} className={decision === "approved" ? btn.approve : btn.reject}>
              {busy ? <Loader2 size={14} className="animate-spin" /> : <ShieldCheck size={14} />}
              {decision === "approved" ? (publish ? "Approve and publish" : "Approve") : "Reject"}
            </button>
            <InfoButton label="What this decides">
              You decide whether this prompt version may be used. It is never a decision about a person's case.
            </InfoButton>
          </div>
        </Card>
      )}
      {message && (
        <div className={`text-sm rounded-lg px-3 py-2 ${message.tone === "ok" ? "bg-ok/10 text-ok" : "bg-bad/10 text-bad"}`}>
          {message.text}
        </div>
      )}
    </div>
  );
}

// What the user should do next with this version, in plain words, with the button for it.
export function NextStep({
  version,
  runs,
  jobs,
  onRunEval,
  onNewVersion,
  onReview,
  onOpenRun,
  onPublishTab,
  onTest,
}: {
  version: PromptVersion;
  runs: any[];
  jobs: any[];
  onRunEval?: () => void;
  onNewVersion?: () => void;
  onTest: () => void;
  onReview: (runId: string) => void;
  onOpenRun: (id: string) => void;
  onPublishTab: () => void;
}) {
  const running = jobs.filter((j) => !j.done);
  if (running.length)
    return (
      <div className="mb-4 space-y-2">
        {running.map((j) => (
          <JobCard key={j.job_id} job={j} compact />
        ))}
      </div>
    );
  const ready = runs.filter((r) => String(r.verdict).startsWith("READY") && !r.review);
  const latest = runs[0];
  let tone = "accent",
    text: ReactNode,
    actions: ReactNode;
  if (version.status === "retired") {
    tone = "muted";
    text = (
      <>
        <b>Retired</b>
        {version.retired?.at ? ` on ${version.retired.at.slice(0, 10)}` : ""}
        {version.retired?.by ? ` by ${version.retired.by}` : ""}. It is kept as history and never offered again.
      </>
    );
    actions = null;
  } else if (version.status === "published") {
    tone = "accent";
    text = (
      <>
        <b>In use.</b> Editing it registers a new version; this one stays published.
      </>
    );
    actions = onNewVersion && <IconButton icon={Pencil} label="Edit prompt" onClick={onNewVersion} />;
  } else if (version.status === "approved") {
    tone = "ok";
    text = <>Approved by {version.review?.reviewer}, not published yet.</>;
    actions = (
      <button onClick={onPublishTab} className={btn.primary}>
        <Rocket size={14} /> Publish…
      </button>
    );
  } else if (version.status === "rejected") {
    tone = "bad";
    text = (
      <>
        <b>Rejected</b> by {version.review?.reviewer}. The reason is under Details.
      </>
    );
    actions = onNewVersion && <IconButton icon={Pencil} label="Edit prompt" onClick={onNewVersion} />;
  } else if (!runs.length) {
    text = (
      <>
        <b>Next:</b> try it in the Playground, then run an evaluation.
      </>
    );
    actions = (
      <>
        <button onClick={onTest} className={btn.secondary}>
          <Wand2 size={14} /> Test in Playground
        </button>
        {onRunEval && (
          <button onClick={onRunEval} className={btn.primary}>
            <FlaskConical size={14} /> Run evaluation
          </button>
        )}
      </>
    );
  } else if (ready.length) {
    tone = "ok";
    text = (
      <>
        <b>Next:</b> review it. The evaluation passed with {fmt.pct(ready[0].combined_score)}.
      </>
    );
    actions = (
      <button onClick={() => onReview(ready[0].run_id)} className={btn.primary}>
        <ShieldCheck size={14} /> Review this run
      </button>
    );
  } else {
    tone = "warn";
    text = (
      <>
        <b>{latest.verdict === "BLOCKED" ? "Blocked" : "Needs work"}</b> with {fmt.pct(latest.combined_score)}. See what failed, then fix it
        in a new version.
      </>
    );
    actions = (
      <>
        <button onClick={() => onOpenRun(latest.run_id)} className={btn.secondary}>
          Open results
        </button>
        {onNewVersion && <IconButton icon={Pencil} label="Edit prompt" onClick={onNewVersion} />}
        <button onClick={onTest} className={btn.secondary}>
          <Wand2 size={14} /> Test in Playground
        </button>
        {onRunEval && (
          <button onClick={onRunEval} className={btn.secondary}>
            <FlaskConical size={14} /> Run again
          </button>
        )}
      </>
    );
  }
  const border = {
    accent: "border-accent/30 bg-accent/5",
    ok: "border-ok/30 bg-ok/5",
    bad: "border-bad/30 bg-bad/5",
    warn: "border-warn/30 bg-warn/5",
    muted: "border-line bg-sunken",
  }[tone];
  return (
    <div className={`mb-4 rounded-lg border px-4 py-3 flex items-center gap-3 flex-wrap ${border}`}>
      <div className="text-sm flex-1 min-w-[16rem]">{text}</div>
      <div className="flex gap-2 flex-wrap">{actions}</div>
    </div>
  );
}

export type Next = "test" | "evaluate" | "none";

export function NextChoice({ value, onChange }: { value: Next; onChange: (n: Next) => void }) {
  return (
    <label className="flex items-center gap-2 text-sm mr-2">
      <span className="text-muted">Then</span>
      <select
        value={value}
        onChange={(e) => onChange(e.target.value as Next)}
        className="rounded-lg border border-line bg-bg px-2 py-1 text-sm"
      >
        <option value="test">test it in the Playground</option>
        <option value="evaluate">run an evaluation</option>
        <option value="none">stay here</option>
      </select>
    </label>
  );
}
