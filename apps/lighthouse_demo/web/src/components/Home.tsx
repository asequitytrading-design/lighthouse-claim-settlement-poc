// Home (docs/spec-workspace-v2.md, A4): what needs attention. Every number opens the page that acts
// on it. Built from existing endpoints only; each section loads on its own, so one unavailable
// source shows its notice without hiding the rest (ADR-023: a partial result says what is missing).
import { ReactNode, useEffect, useState } from "react";
import { BarChart3, ClipboardCheck, FlaskConical, Loader2, MessageSquare } from "lucide-react";
import { api, fmt, forMe, PublishedPrompt, QueueEntry, ReviewQueue } from "../api";
import { useAccess } from "./Access";
import Page, { Card } from "./Page";
import { Badge, btn, Empty, ErrorNotice, Stat, Verdict } from "./ui";
import { useJobs } from "./EvalJobs";
import type { View } from "./Sidebar";

type Go = (view: View, parts?: string[]) => void;
type Load<T> = { data: T | null; error: unknown };

function useLoad<T>(fetcher: () => Promise<T>, deps: unknown[] = []): Load<T> {
  const [state, setState] = useState<Load<T>>({ data: null, error: null });
  useEffect(() => {
    let live = true;
    fetcher().then((data) => { if (live) setState({ data, error: null }); })
             .catch((error) => { if (live) setState({ data: null, error }); });
    return () => { live = false; };
  }, deps);
  return state;
}

const ver = (v: string) => (/^\d+$/.test(v) ? `v${v}` : v);
const daysSince = (ms: number | null) => (ms == null ? null : Math.max(0, Math.floor((Date.now() - ms) / 86_400_000)));

function Section({ title, action, children }: { title: string; action?: ReactNode; children: ReactNode }) {
  return (
    <Card className="overflow-hidden">
      <div className="px-4 pt-3 pb-2 flex items-center gap-2">
        <div className="font-medium">{title}</div>
        <div className="ml-auto">{action}</div>
      </div>
      {children}
    </Card>
  );
}

const dash = <Loader2 size={18} className="animate-spin text-muted" />;

export default function Home({ go, health, features }: { go: Go; health: Record<string, any> | null; features?: Record<string, boolean> }) {
  const on = (f: string) => !features || features[f] !== false;   // switched off in config/features.yaml
  const queue = useLoad<ReviewQueue>(() => api.reviewQueue());
  const runs = useLoad(() => api.evalRunsPage(5, 0, {}));
  const published = useLoad<PublishedPrompt[]>(() => api.publishedPrompts());
  const usage = useLoad<any>(() => api.usage(24));
  // live agents from the Agent Registry (or the earlier list where only that is on); chat needs feature "agents"
  const agentList = on("agent_marketplace") ? api.marketplace : on("agents_old") ? api.agents : null;
  const agents = useLoad(() => (on("agents") && agentList ? agentList() : Promise.resolve({ agents: [] as any[] })));
  const { active } = useJobs();

  const { can } = useAccess();
  const decides = can("prompt.version.approve") || can("prompt.version.publish");   // AC13: approvers see their queue first
  const yours: QueueEntry[] = decides ? [...forMe(queue.data?.pending), ...forMe(queue.data?.approved)] : [];
  const pending = decides ? yours : queue.data?.pending ?? [];
  const oldest = pending.length ? daysSince(Math.min(...pending.map((e) => e.created_ms ?? Date.now()))) : null;
  const calls = (usage.data?.by_model ?? []) as { calls: number; errors: number; cost_usd: number }[];
  const callCount = calls.reduce((n, m) => n + (m.calls ?? 0), 0);
  const errorCount = calls.reduce((n, m) => n + (m.errors ?? 0), 0);
  const cost = calls.reduce((n, m) => n + (m.cost_usd ?? 0), 0);
  const connected = health?.workspace_auth === "ok";

  const reviewSection = (
        <Section title={decides ? "Waiting for your review" : "Waiting for review"} action={<button onClick={() => go("review")} className={btn.link}>Open the queue</button>}>
          <ErrorNotice error={queue.error} compact className="mx-4 mb-3" />
          {queue.data && (pending.length === 0 ? <Empty>{decides ? "Nothing is waiting for your decision." : "Nothing is waiting for review."}</Empty> : (
            <ul className="divide-y divide-line border-t border-line text-sm">
              {pending.slice(0, 5).map((e) => (
                <li key={`${e.name}:${e.version}`}>
                  <button onClick={() => go("registry", [encodeURIComponent(e.name), e.version, ...((e.review?.run_id ?? e.evidence?.run_id) ? [(e.review?.run_id ?? e.evidence?.run_id)!] : [])])}
                          className="w-full text-left px-4 py-2 hover:bg-sunken flex max-sm:flex-wrap items-center gap-2">
                    <span className="font-medium truncate" title={e.name}>{e.short_name}</span><span className="text-muted">{ver(e.version)}</span>
                    {decides && <Badge tone={e.status === "approved" ? "accent" : "warn"}>{e.status === "approved" ? "to publish" : "to approve"}</Badge>}
                    {e.yours && <Badge tone="muted">yours</Badge>}
                    <span className="ml-auto flex items-center gap-2 shrink-0">
                      {e.evidence ? <Verdict value={e.evidence.verdict} />
                                  : <span className="text-xs text-muted">no evaluation yet</span>}
                      <span className="text-xs text-muted w-24 text-right">{fmt.when(e.created_ms).slice(0, 10)}</span>
                    </span>
                  </button>
                </li>
              ))}
              {pending.length > 5 && <li className="px-4 py-2 text-xs text-muted">and {pending.length - 5} more in the queue</li>}
            </ul>
          ))}
        </Section>
  );

  return (
    <Page title="Home" subtitle="What needs your attention">
      <div className="grid grid-cols-2 xl:grid-cols-4 gap-3 mb-4">
        <Stat icon={ClipboardCheck} label={decides ? "Waiting for your review" : "Waiting for review"} onClick={() => go("review")}
              value={queue.error ? "–" : queue.data ? pending.length : dash} tone={pending.length ? "warn" : undefined}
              note={queue.error ? "unavailable" : oldest != null ? `oldest ${oldest === 0 ? "today" : `${oldest} day${oldest === 1 ? "" : "s"} ago`}` : queue.data ? "nothing waiting" : ""} />
        <Stat icon={FlaskConical} label="Evaluations running" onClick={() => go("evals")}
              value={active.length} tone={active.length ? "accent" : undefined}
              note={active.length ? active.map((j) => `${j.prompt_name.split(".").pop()} ${ver(j.version)}`).slice(0, 2).join(", ") : "none running"} />
        <Stat icon={MessageSquare} label="Published prompts" onClick={() => go("registry")}
              value={published.error ? "–" : published.data ? published.data.length : dash}
              note={published.error ? "unavailable" : published.data ? "in use now" : ""} />
        <Stat icon={BarChart3} label="Model calls, last 24 h" onClick={() => go("observability")}
              value={usage.error ? "–" : usage.data ? fmt.int(callCount) : dash} tone={errorCount ? "bad" : undefined}
              note={usage.error ? "unavailable" : usage.data ? `${errorCount} error${errorCount === 1 ? "" : "s"} · ${fmt.usd(cost)}` : ""} />
      </div>

      <div className="grid xl:grid-cols-2 gap-4">
        {reviewSection}

        <Section title="Latest evaluations" action={<button onClick={() => go("evals")} className={btn.link}>All runs</button>}>
          <ErrorNotice error={runs.error} compact className="mx-4 mb-3" />
          {runs.data && (runs.data.runs.length === 0 ? <Empty>No evaluation runs yet. Start one from Evaluations or a prompt version.</Empty> : (
            <ul className="divide-y divide-line border-t border-line text-sm">
              {runs.data.runs.map((r: any) => (
                <li key={r.run_id}>
                  <button onClick={() => go("evals", [r.run_id])} className="w-full text-left px-4 py-2 hover:bg-sunken flex max-sm:flex-wrap items-center gap-2">
                    <span className="font-medium truncate">{String(r.prompt_name ?? "").split(".").pop()}</span>
                    <span className="text-muted">{ver(String(r.prompt_version ?? ""))}</span>
                    <span className="ml-auto flex items-center gap-2 shrink-0">
                      <Verdict value={r.verdict} />
                      <span className="text-xs w-12 text-right">{fmt.pct(r.combined_score)}</span>
                      <span className="text-xs text-muted w-24 text-right">{fmt.when(r.finished_at).slice(0, 10)}</span>
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          ))}
        </Section>

        <Section title={on("agents") ? "Live agents" : "Published prompts"} action={on("agents") && agentList ? <button onClick={() => go(on("agent_marketplace") ? "marketplace" : "agentsold")} className={btn.link}>All agents</button> : undefined}>
          <div className="px-4 pb-3 text-sm space-y-2">
            {on("agents") && <ErrorNotice error={agents.error} compact />}
            {agents.data?.agents.filter((a) => a.status === "live").slice(0, 4).map((a) => (
              <div key={a.id} className="flex items-start gap-2">
                <MessageSquare size={16} className="text-accent mt-0.5 shrink-0" />
                <div className="min-w-0 flex-1">
                  <div className="font-medium flex items-center gap-1.5">{a.name}{a.is_default && <Badge tone="accent">default</Badge>}</div>
                  <div className="text-xs text-muted truncate" title={a.summary}>{a.summary}</div>
                </div>
                {a.runnable && connected
                  ? <button onClick={() => go("agents", [a.id])} className={btn.secondary}>Open</button>
                  : a.opens_in === "use_case" && on("usecases") ? <button onClick={() => go("usecases")} className={btn.secondary}>Open</button>
                  : connected ? null : <Badge tone="bad">not connected</Badge>}
              </div>
            ))}
            <ErrorNotice error={published.error} compact />
            {published.data && (published.data.length === 0
              ? <div className="text-xs text-warn">No prompt is published yet.</div>
              : on("agents") ? null : <div className="text-xs text-muted">{published.data.map((p) => `${p.short_name} ${ver(p.version)}`).join(" · ")}</div>)}
          </div>
        </Section>

        <Section title="Platform" action={<button onClick={() => go("observability")} className={btn.link}>Observability</button>}>
          <div className="px-4 pb-3 text-sm grid grid-cols-2 gap-y-1.5">
            <span className="text-muted">Connection</span>
            <span>{health == null ? "checking…" : connected ? <Badge tone="ok">connected</Badge> : <Badge tone="bad">{health.workspace_auth}</Badge>}</span>
            <span className="text-muted">Environment profile</span><span>{health?.profile ?? "–"}</span>
            {on("lakebase") && <>
              <span className="text-muted">Lakebase</span>
              <span>{health == null ? "checking…" : health.lakebase?.connected ? <Badge tone="ok">connected</Badge> : <Badge tone="bad">{health.lakebase?.fallback ? "fell back to sqlite" : "not connected"}</Badge>}</span>
            </>}
            {on("agents") && <>
              <span className="text-muted">Conversation store</span><span className="truncate" title={health?.session_store}>{health?.session_store ?? "–"}</span>
              <span className="text-muted">Answer cache</span><span>{health?.semantic_cache ?? "–"}</span>
            </>}
          </div>
        </Section>
      </div>
    </Page>
  );
}
