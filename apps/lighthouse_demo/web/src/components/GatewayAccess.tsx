// Agents in the AI gateway (ADR-039): an agent's own access on its details (AgentGatewayAccess) and the
// list of every agent's state on the AI Gateway page (GatewayAgentsCard). The gateway follows the Agent
// Registry by itself; a person only creates, replaces or removes an agent's key. A new key is in the
// answer of that one request: it stays in this component until the person closes it.
import { useCallback, useEffect, useState } from "react";
import { CirclePause, CirclePlay, KeyRound, ListChecks, Loader2, RefreshCw, Trash2 } from "lucide-react";
import { api, fmt, GatewayAgent, GatewayAgents, NewGatewayKey } from "../api";
import { useAccess } from "./Access";
import { useActivity, useJob } from "./Activity";
import { PRODUCT } from "../brand";
import { announce } from "./a11y";
import { ConfirmDialog } from "./Confirm";
import { Card } from "./Page";
import { Badge, btn, CodeBlock, Empty, ErrorNotice, IconButton, KeyValues, usePagination } from "./ui";

const th = "text-left font-medium px-3 py-2 whitespace-nowrap";
const td = "px-3 py-2 align-top";

function SyncBadge({ agent: a }: { agent: GatewayAgent }) {
  if (a.status === "in_sync") return <Badge tone="ok">in sync</Badge>;
  if (a.status === "failed")
    return (
      <Badge tone="bad" title={a.reason ?? undefined}>
        failed
      </Badge>
    );
  return (
    <Badge tone="warn" title="Written at the next check">
      waiting
    </Badge>
  );
}

const halted = (a: GatewayAgent) => a.paused || !!a.stopped_at;

/** Whether the agent may call models. Until the gateway has taken a stop, calls still go through: that is said. */
function CallState({ agent: a }: { agent: GatewayAgent }) {
  if (!halted(a)) return <Badge tone="ok">allowed</Badge>;
  return (
    <>
      <Badge tone="bad">{a.stopped_at ? "stopped" : "paused"}</Badge>
      {a.stopped_at && <span className="text-xs text-muted"> {fmt.when(a.stopped_at)}</span>}
      {a.stop_reason && <div className="text-xs text-muted mt-1 break-words">{a.stop_reason}</div>}
      {a.status !== "in_sync" && (
        <div className="text-xs text-bad mt-1">The gateway has not taken this yet: calls may still go through.</div>
      )}
    </>
  );
}

function KeyState({ agent: a }: { agent: GatewayAgent }) {
  if (a.key === "active") return <>created {fmt.when(a.key_created_at)}</>;
  if (a.key === "lost") return <span className="text-bad">missing in the gateway</span>;
  return <span className="text-muted">{a.runs_in_app ? `not needed (runs in ${PRODUCT})` : "not created yet"}</span>;
}

function CallCount({ agent: a }: { agent: GatewayAgent }) {
  if (a.calls == null) return <span className="text-muted">–</span>;
  return (
    <>
      {fmt.int(a.calls)}
      {!!a.errors && <span className="text-bad"> · {fmt.int(a.errors)} failed</span>}
    </>
  );
}

/** What the agent said it runs, and what is published when that is something else. */
function PromptSeen({ agent: a }: { agent: GatewayAgent }) {
  if (!a.prompt_seen) return <span className="text-muted">–</span>;
  return (
    <>
      <code className="break-all">{a.prompt_seen}</code>
      {a.prompt_behind && <div className="text-xs text-warn mt-0.5 break-all">published: {a.prompt_behind}</div>}
    </>
  );
}

/** The states of the active organization's agents. `data.enabled` false: the gateway is managed elsewhere. */
function useGatewayAgents() {
  const [data, setData] = useState<GatewayAgents | null>(null);
  const [error, setError] = useState<unknown>(null);
  const load = useCallback(
    () =>
      api
        .gatewayAgents()
        .then((d) => {
          setData(d);
          setError(null);
        })
        .catch(setError),
    [],
  );
  useEffect(() => {
    void load();
  }, [load]);
  return { data, error, load };
}

export function AgentGatewayAccess({ agentId, canEdit, published }: { agentId: string; canEdit: boolean; published?: string | null }) {
  const { data, error, load } = useGatewayAgents();
  const [busy, setBusy] = useState(false);
  const [asking, setAsking] = useState<"replace" | "remove" | "models" | "stop" | null>(null);
  const { can } = useAccess();
  const [fresh, setFresh] = useState<NewGatewayKey | null>(null);
  const [failed, setFailed] = useState<unknown>(null);
  const agent = data?.agents.find((a) => a.agent_id === agentId);
  if (error)
    return (
      <Section>
        <ErrorNotice error={error} compact />
      </Section>
    );
  if (!data || !data.enabled || !agent) return null;

  const act = async (what: () => Promise<unknown>, done: string) => {
    setBusy(true);
    setFailed(null);
    setAsking(null);
    try {
      await what();
      announce(done);
    } catch (e) {
      setFailed(e);
    } finally {
      setBusy(false);
      await load();
    }
  };
  const create = () => act(async () => setFresh(await api.createGatewayKey(agentId)), "The key was created");
  const finished = async (done: string) => {
    setAsking(null);
    announce(done);
    await load();
  };
  const has = agent.key === "active";

  return (
    <Section>
      <KeyValues
        rows={[
          [data.gateway, <SyncBadge agent={agent} />],
          ["Model calls", <CallState agent={agent} />],
          ["Key", <KeyState agent={agent} />],
          ["Models", agent.models ? agent.models.join(", ") : "all"],
          ...(agent.calls == null ? [] : [["Calls, 7 d", <CallCount agent={agent} />] as [string, React.ReactNode]]),
          ...(agent.prompt_seen ? [["Prompt it reports", <PromptSeen agent={agent} />] as [string, React.ReactNode]] : []),
        ]}
      />
      {agent.status === "failed" && agent.reason && <p className="text-sm text-bad mt-2">{agent.reason}</p>}
      <ErrorNotice error={failed} compact className="mt-3" />
      {fresh && (
        <div className="rounded-lg border border-accent/40 bg-accent/10 p-3 mt-3 text-sm">
          <p className="font-medium mb-2">Copy the key now. It is not shown again.</p>
          <CodeBlock label="Key" code={fresh.key} />
          <p className="text-muted mt-2">
            Send it as the <code>{data.key_header ?? "apikey"}</code> header to{" "}
            <code className="break-all">{data.base_url}/&lt;model&gt;/chat/completions</code>
          </p>
          {!fresh.old_key_removed && (
            <p className="text-bad mt-2">The earlier key could not be removed and still works. Please replace the key again.</p>
          )}
          <button onClick={() => setFresh(null)} className={`${btn.secondary} mt-3`}>
            Hide key
          </button>
        </div>
      )}
      {published && data.prompt_header && (
        <div className="mt-3">
          <CodeBlock label="Header to send with every call, so its prompt version is known" code={`${data.prompt_header}: ${published}`} />
        </div>
      )}
      {asking !== "models" && (canEdit || can("org.settings.manage")) && (
        <div className="flex flex-wrap gap-2 mt-3">
          {canEdit && (
            <>
              <button onClick={has ? () => setAsking("replace") : create} disabled={busy} className={btn.secondary}>
                {busy ? <Loader2 size={14} className="animate-spin" /> : <KeyRound size={14} />} {has ? "Replace key" : "Create key"}
              </button>
              {has && <IconButton icon={Trash2} danger label="Remove key" onClick={() => setAsking("remove")} disabled={busy} />}
              <button onClick={() => setAsking("models")} disabled={busy} className={btn.secondary}>
                <ListChecks size={14} /> Choose models
              </button>
            </>
          )}
          {can("org.settings.manage") &&
            (agent.stopped_at ? (
              <button
                onClick={() => act(() => api.resumeAgentCalls(agentId), "Model calls resumed")}
                disabled={busy}
                className={btn.secondary}
              >
                <CirclePlay size={14} /> Resume calls
              </button>
            ) : (
              <button onClick={() => setAsking("stop")} disabled={busy} className={`${btn.secondary} text-bad`}>
                <CirclePause size={14} /> Stop calls
              </button>
            ))}
        </div>
      )}
      {asking === "models" && (
        <ModelChoice
          aliases={data.aliases}
          allowed={agent.models}
          onCancel={() => setAsking(null)}
          onSave={(models) => act(() => api.allowGatewayModels(agentId, models), "The models were saved")}
        />
      )}
      {asking === "stop" && (
        <ConfirmDialog
          title={`Stop the model calls of ${agent.name}?`}
          subtitle={data.gateway}
          action="Stop calls"
          icon={CirclePause}
          reason={{ label: "Reason (optional)", min: 0, max: 200 }}
          onClose={() => setAsking(null)}
          onConfirm={(reason) => api.stopAgentCalls(agentId, reason).then(() => finished("Model calls stopped"))}
        >
          <p>New model calls are refused within seconds, until an administrator resumes the agent. Its key stays.</p>
        </ConfirmDialog>
      )}
      {asking === "replace" && (
        <ConfirmDialog
          title={`Replace the key of ${agent.name}?`}
          subtitle={data.gateway}
          action="Replace key"
          icon={KeyRound}
          onClose={() => setAsking(null)}
          onConfirm={() =>
            api.createGatewayKey(agentId).then((key) => {
              setFresh(key);
              return finished("The key was created");
            })
          }
        >
          <p>The current key stops working at once. Every program that uses it needs the new one.</p>
        </ConfirmDialog>
      )}
      {asking === "remove" && (
        <ConfirmDialog
          title={`Remove the key of ${agent.name}?`}
          subtitle={data.gateway}
          action="Remove key"
          icon={Trash2}
          onClose={() => setAsking(null)}
          onConfirm={() =>
            api.removeGatewayKey(agentId).then(() => {
              setFresh(null);
              return finished("The key was removed");
            })
          }
        >
          <p>
            The agent can no longer call a model through the gateway, and every program that uses this key stops working. You can create a
            new key later.
          </p>
        </ConfirmDialog>
      )}
    </Section>
  );
}

/** Which aliases the agent may call. Every box ticked is stored as "all", so an alias added later is open too. */
function ModelChoice({
  aliases,
  allowed,
  onSave,
  onCancel,
}: {
  aliases: string[];
  allowed: string[] | null;
  onSave: (models: string[] | null) => void;
  onCancel: () => void;
}) {
  const [chosen, setChosen] = useState<string[]>(allowed ?? aliases);
  const flip = (a: string) => setChosen((c) => (c.includes(a) ? c.filter((x) => x !== a) : [...c, a]));
  return (
    <fieldset className="rounded-lg border border-line p-3 mt-3 text-sm">
      <legend className="px-1 font-medium">Models this agent may call</legend>
      <div className="flex flex-wrap gap-x-5 gap-y-2">
        {aliases.map((a) => (
          <label key={a} className="inline-flex items-center gap-2">
            <input type="checkbox" checked={chosen.includes(a)} onChange={() => flip(a)} /> {a}
          </label>
        ))}
      </div>
      <p className="text-muted mt-2">{chosen.length === 0 ? "Choose at least one model." : "Other calls are refused within seconds."}</p>
      <div className="flex gap-2 mt-2">
        <button
          onClick={() => onSave(chosen.length === aliases.length ? null : chosen)}
          disabled={chosen.length === 0}
          className={btn.primary}
        >
          Save models
        </button>
        <button onClick={onCancel} className={btn.secondary}>
          Cancel
        </button>
      </div>
    </fieldset>
  );
}

function Section({ children }: { children: React.ReactNode }) {
  return (
    <section className="mt-5">
      <h3 className="text-sm font-semibold mb-2 flex items-center gap-1.5">
        <KeyRound size={14} /> Gateway access
      </h3>
      {children}
    </section>
  );
}

export function GatewayAgentsCard({ onOpen }: { onOpen?: (agentId: string) => void }) {
  const { data, error, load } = useGatewayAgents();
  const { can } = useAccess();
  const [starting, setStarting] = useState(false);
  const [failed, setFailed] = useState<unknown>(null);
  // Q6: "Check now" starts a platform.gateway_check job; the card follows it and reads the result when it ends
  const [checkId, setCheckId] = useState<string | null>(null);
  const { started } = useActivity();
  const { job: checkJob } = useJob(checkId);
  const checking = starting || (checkId != null && (checkJob == null || checkJob.status === "queued" || checkJob.status === "running"));
  useEffect(() => {
    if (!checkJob || checkJob.status === "queued" || checkJob.status === "running") return;
    setCheckId(null);
    if (checkJob.notice) setFailed(checkJob.notice);
    else announce("The gateway was checked");
    load();
  }, [checkJob?.status]); // eslint-disable-line react-hooks/exhaustive-deps
  const agents = data?.agents ?? [];
  const { visible, control } = usePagination(agents);
  if (data && !data.enabled) return null;
  const check = async () => {
    setStarting(true);
    setFailed(null);
    try {
      const job = await api.checkGateway();
      started(job);
      setCheckId(job.job_id);
    } catch (e) {
      setFailed(e);
    } finally {
      setStarting(false);
    }
  };
  const busy = checking;
  const last = data?.last_check;
  return (
    <Card className="overflow-hidden mb-4">
      <div className="px-4 pt-3 pb-2 flex flex-wrap items-center gap-3">
        <h2 className="font-medium">Agents</h2>
        <span className="text-sm text-muted">{last?.at ? `checked ${fmt.when(last.at)}` : data ? "not checked yet" : ""}</span>
        {can("org.settings.manage") && (
          <button onClick={check} disabled={busy} className={`${btn.secondary} ml-auto`}>
            {busy ? <Loader2 size={14} className="animate-spin" /> : <RefreshCw size={14} />} Check now
          </button>
        )}
      </div>
      <ErrorNotice error={error ?? failed} compact className="mx-4 mb-3" />
      {last?.error && !failed && <p className="px-4 pb-3 text-sm text-bad">{last.error}</p>}
      {!data && !error && <div className="px-4 pb-3 text-sm text-muted">Loading agents…</div>}
      {data && agents.length === 0 && <Empty>No agent is registered yet.</Empty>}
      {agents.length > 0 && (
        <>
          <div className="overflow-x-auto scrollbar-thin">
            <table className="w-full text-sm">
              <thead className="text-xs text-muted">
                <tr>
                  <th className={th}>Agent</th>
                  <th className={th}>Gateway</th>
                  <th className={th}>Model calls</th>
                  <th className={th}>Key</th>
                  <th className={th}>Calls, 7 d</th>
                  <th className={th}>Prompt reported</th>
                </tr>
              </thead>
              <tbody>
                {visible.map((a) => (
                  <tr key={a.agent_id} className="border-t border-line">
                    <td className={`${td} font-medium`}>
                      {onOpen ? (
                        <button onClick={() => onOpen(a.agent_id)} className="text-left hover:underline">
                          {a.name}
                        </button>
                      ) : (
                        a.name
                      )}
                    </td>
                    <td className={td}>
                      <SyncBadge agent={a} />
                      {a.reason && <div className="text-xs text-muted mt-1">{a.reason}</div>}
                    </td>
                    <td className={td}>
                      <CallState agent={a} />
                    </td>
                    <td className={td}>
                      <KeyState agent={a} />
                    </td>
                    <td className={td}>
                      <CallCount agent={a} />
                    </td>
                    <td className={td}>
                      <PromptSeen agent={a} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="px-3 pb-2">{control}</div>
        </>
      )}
    </Card>
  );
}
