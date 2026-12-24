// One agent opened from the Agents page (ADR-026): the chat for that agent, with its
// own conversations in a sub-panel on the left. Routes: #agents/<agent> (new conversation) and
// #agents/<agent>/<conversation>. The left panel lists places, not agents, so it stays the same size
// however many agents are registered.
import { usePageTitle } from "./a11y";
import { useCallback, useEffect, useState } from "react";
import { ArrowLeft, MessageSquarePlus, Trash2 } from "lucide-react";
import { AgentInfo, api, Model, SessionSummary } from "../api";
import ChatView from "./ChatView";
import { ConfirmDialog } from "./Confirm";
import { Badge, ErrorNotice, IconButton } from "./ui";

export default function AgentWorkspace({
  agentId,
  sessionId,
  models,
  onRoute,
  onBack,
}: {
  agentId: string;
  sessionId: string | null;
  models: Model[];
  onRoute: (sessionId: string | null, replace?: boolean) => void;
  onBack: () => void;
}) {
  const [agent, setAgent] = useState<AgentInfo | null>(null);
  const [agentError, setAgentError] = useState<unknown>(null);
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [sessionsError, setSessionsError] = useState<unknown>(null);
  // Remount the chat only when the person picks a conversation or starts a new one, never when the
  // first message of a new conversation gets its ID (the answer is still streaming into the view).
  const [chatKey, setChatKey] = useState(0);
  const pick = (id: string | null) => {
    setChatKey((k) => k + 1);
    onRoute(id);
  };

  useEffect(() => {
    let live = true;
    // the Agent Registry's list (feature agent_marketplace); the earlier list only where that is switched off
    api
      .marketplace()
      .catch(() => api.agents())
      .then((r: { agents: Pick<AgentInfo, "id" | "name" | "status" | "summary" | "runnable">[] }) => {
        if (!live) return;
        const found = (r.agents.find((a) => a.id === agentId) as AgentInfo | undefined) ?? null;
        setAgent(found);
        setAgentError(
          found
            ? null
            : {
                title: "This agent cannot be opened here",
                message: "It is not in the Agent Registry of this environment.",
                action: "Open the Agent Registry and choose a live agent (View, then Open agent).",
              },
        );
      })
      .catch((e) => {
        if (live) setAgentError(e);
      });
    return () => {
      live = false;
    };
  }, [agentId]);

  const refresh = useCallback(() => {
    api
      .sessions(agentId)
      .then((s) => {
        setSessions(s);
        setSessionsError(null);
      })
      .catch(setSessionsError);
  }, [agentId]);
  useEffect(() => {
    refresh();
  }, [refresh]);

  const [deleting, setDeleting] = useState<SessionSummary | null>(null);
  function deleted(id: string) {
    setDeleting(null);
    if (id === sessionId) {
      setChatKey((k) => k + 1);
      onRoute(null, true);
    }
    refresh();
  }

  const name = agent?.name ?? agentId;
  usePageTitle(name);
  return (
    <div className="flex-1 flex min-h-0">
      <aside aria-label="Conversations" className="w-60 shrink-0 border-r border-line bg-panel/60 flex flex-col min-h-0">
        <div className="px-3 pt-3 pb-2 space-y-2">
          <button onClick={onBack} className="text-xs text-muted hover:text-ink inline-flex items-center gap-1">
            <ArrowLeft size={12} /> All agents
          </button>
          <div className="flex items-center gap-2 min-w-0">
            <h1 className="font-semibold truncate" title={name}>
              {name}
            </h1>
            {agent && <Badge tone={agent.status === "live" ? "ok" : "muted"}>{agent.status}</Badge>}
          </div>
          <button
            onClick={() => pick(null)}
            disabled={!agent?.runnable}
            className="w-full flex items-center gap-2 rounded-lg border border-line px-3 py-1.5 text-sm hover:bg-sunken disabled:opacity-40"
          >
            <MessageSquarePlus size={14} /> New conversation
          </button>
        </div>
        <div className="px-3 pt-1 pb-1 text-xs font-semibold uppercase tracking-wide text-muted">Conversations</div>
        <div className="flex-1 min-h-0 overflow-y-auto scrollbar-thin px-2 pb-3">
          <ErrorNotice error={sessionsError} compact />
          {!sessionsError && sessions.length === 0 && <div className="px-2 py-1 text-xs text-muted">No conversations yet</div>}
          {sessions.map((s) => (
            <div
              key={s.session_id}
              className={`group flex items-center rounded-lg ${sessionId === s.session_id ? "bg-sunken" : "hover:bg-sunken"}`}
            >
              <button onClick={() => pick(s.session_id)} title={s.title} className="flex-1 min-w-0 text-left px-2 py-1.5 text-xs truncate">
                {s.title}
              </button>
              <span className="opacity-0 group-hover:opacity-100 focus-within:opacity-100">
                <IconButton icon={Trash2} danger label={`Delete the conversation ${s.title}`} tip="Delete" onClick={() => setDeleting(s)} />
              </span>
            </div>
          ))}
        </div>
        {deleting && (
          <ConfirmDialog
            title="Delete this conversation?"
            subtitle={deleting.title}
            action="Delete conversation"
            icon={Trash2}
            onClose={() => setDeleting(null)}
            onConfirm={() => api.deleteSession(deleting.session_id).then(() => deleted(deleting.session_id))}
          >
            <p>Its messages are deleted for good and cannot be brought back. Nothing else uses them.</p>
          </ConfirmDialog>
        )}
      </aside>
      <div className="flex-1 min-w-0 flex flex-col">
        {agentError != null && (
          <div className="p-6">
            <ErrorNotice error={agentError} />
          </div>
        )}
        {agent && !agent.runnable && agentError == null && (
          <div className="p-6">
            <ErrorNotice
              error={{
                title: "This agent cannot be opened here",
                message: `${agent.name} is registered (${agent.status}) but this app has no runtime for it.`,
                action: "Ask the agent's owner where it runs, or choose another agent.",
              }}
            />
          </div>
        )}
        {agent?.runnable && (
          <ChatView
            key={`${agentId}/${chatKey}`}
            agentId={agentId}
            agentName={agent.name}
            intro={agent.summary}
            sessionId={sessionId}
            models={models}
            agentModel={agent.default_model}
            onSession={(id) => {
              if (id !== sessionId) onRoute(id, true);
              refresh();
            }}
          />
        )}
      </div>
    </div>
  );
}
