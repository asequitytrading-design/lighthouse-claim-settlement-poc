// Agents, Models and AI Gateway (docs/spec-workspace-v2.md, A5): what is
// configured (profile, model catalog, rate card, live settings) next to what happened (calls in the
// last 7 days from the usage summary). Models are added and edited in the Catalog tab (ADR-041); the model behind an
// alias, agents and their keys are written to the gateway from here (GatewayAccess.tsx, ADR-039).
import { ReactNode, useEffect, useMemo, useState } from "react";
import { Archive, BellRing, Check, Eye, MessageSquare, Minus, Pencil, Plus, ShieldCheck } from "lucide-react";
import { AgentInfo, api, fmt, GatewayAlias, GatewayInfo, GatewayModels, ModelInfo, ModelList } from "../api";
import { useAccess } from "./Access";
import { announce } from "./a11y";
import { ConfirmDialog } from "./Confirm";
import Page, { Card } from "./Page";
import { Badge, btn, Empty, ErrorNotice, IconButton, Tabs, usePagination } from "./ui";
import { GatewayAgentsCard } from "./GatewayAccess";
import GatewayConnectionPage from "./GatewayConnection";
import ModelForm from "./ModelForm";
import ModelNoticeDialog, { day, NoticeBadge } from "./ModelNotice";
import { ParametersTab } from "./ModelAssessment";
import ModelRegisterTab from "./ModelRegister";
import ModelUpgrade from "./ModelUpgrade";
import type { View } from "./Sidebar";

type Go = (view: View, parts?: string[]) => void;
type Usage = Record<string, { calls: number; errors: number; p95_ms: number | null }>;
const th = "text-left font-medium px-3 py-2 whitespace-nowrap";
const td = "px-3 py-2 align-top";
const ver = (v: string) => (/^\d+$/.test(v) ? `v${v}` : v);

function useData<T>(fetcher: () => Promise<T>) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => {
    let live = true;
    fetcher()
      .then((d) => {
        if (live) setData(d);
      })
      .catch((e) => {
        if (live) setError(e);
      });
    return () => {
      live = false;
    };
  }, []);
  return { data, error };
}

/** Calls per logical model over the last 7 days (the gateway's and the app's records). */
export function useUsage() {
  const { data, error } = useData<any>(() => api.usage(168));
  const byModel = useMemo<Usage>(
    () =>
      Object.fromEntries(
        ((data?.by_model ?? []) as any[]).map((m) => [
          m.model_key,
          { calls: m.calls ?? 0, errors: m.errors ?? 0, p95_ms: m.p95_ms ?? null },
        ]),
      ),
    [data],
  );
  return { byModel, error, loaded: data != null };
}

const Loading = ({ what }: { what: string }) => <Card className="p-4 text-sm text-muted">Loading {what}…</Card>;

// ------------------------------------------------------------------------------------- Agents
export function AgentsPage({ go }: { go: Go }) {
  const { data, error } = useData(() => api.agents());
  const [query, setQuery] = useState("");
  const agents = (data?.agents ?? []).filter(
    (a) =>
      !query.trim() ||
      `${a.name} ${a.summary} ${a.use_case_id ?? ""} ${a.owner_team ?? ""}`.toLowerCase().includes(query.trim().toLowerCase()),
  );
  const { visible, control } = usePagination(agents, [query]);
  const open = (a: AgentInfo) => go("agents", [a.id]);
  return (
    <Page title="Agent Registry Old" subtitle="The earlier, read-only list of agents">
      <ErrorNotice error={error} />
      {data == null && error == null && <Loading what="agents" />}
      {data?.registry.source === "built-in" && (
        <div className="rounded-xl border border-warn/40 bg-warn/10 px-4 py-2.5 mb-4 text-sm">{data.registry.detail}</div>
      )}
      {data && (
        <div className="flex items-center gap-3 mb-3">
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search agents by name, use case or owner"
            aria-label="Search agents by name, use case or owner"
            className="w-full max-w-sm rounded-lg border border-line bg-panel px-3 py-1.5 text-sm outline-none focus:border-accent/60"
          />
          <span className="text-sm text-muted">
            {agents.length} of {data.agents.length} agents
          </span>
        </div>
      )}
      <div className="space-y-4">
        {visible.map((a) => (
          <Card key={a.id} className="p-4">
            <div className="flex items-start gap-3">
              <div className="h-9 w-9 rounded-lg bg-accent/15 text-accent grid place-items-center shrink-0">
                <MessageSquare size={18} />
              </div>
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-2 flex-wrap">
                  <span className="font-semibold">{a.name}</span>
                  <Badge tone={a.status === "live" ? "ok" : "muted"}>{a.status}</Badge>
                  {a.is_default && <Badge tone="accent">default</Badge>}
                  <span className="text-xs text-muted">
                    {a.agent_type}
                    {a.version != null ? ` · version ${a.version}` : ""}
                  </span>
                </div>
                <div className="text-sm text-muted">{a.summary}</div>
              </div>
              <IconButton
                icon={Eye}
                label={`Open ${a.name}`}
                tip="Open"
                blocked={a.runnable ? null : "No runtime for this agent in this app"}
                onClick={() => open(a)}
              />
            </div>
            <div className="grid md:grid-cols-3 gap-3 mt-4 text-sm">
              <Fact label="Use case">{a.use_case_id ?? "–"}</Fact>
              <Fact label="Owner · risk">
                {a.owner_team ?? "–"}
                {a.risk_tier ? ` · ${a.risk_tier}` : ""}
              </Fact>
              <Fact label="Published prompt">
                {a.published_version && a.prompt_name ? (
                  <button onClick={() => go("registry", [encodeURIComponent(a.prompt_name!), a.published_version!])} className={btn.link}>
                    {a.prompt_name.split(".").pop()} {ver(a.published_version)}
                  </button>
                ) : (
                  <span className="text-warn">
                    {a.prompt_error ? "Registry unavailable" : `None published (@${a.prompt_alias ?? "champion"})`}
                  </span>
                )}
              </Fact>
              <Fact label="Model">
                <button onClick={() => go("models")} className={btn.link}>
                  {a.default_model}
                </button>
                <div className="text-xs text-muted">{a.model_source}</div>
                {!a.default_model_routed && <div className="text-xs text-warn whitespace-normal">Not routed in this environment.</div>}
              </Fact>
              <Fact label="Judge · evaluation spec">
                {a.judge_model ?? "–"}
                {a.eval_spec ? ` · ${a.eval_spec}` : ""}
              </Fact>
              <Fact label="Tools served by">
                {a.tool_provider === "mcp_servers"
                  ? "MCP servers in the profile"
                  : a.tool_provider === "databricks_managed_mcp"
                    ? "Databricks managed MCP"
                    : a.tool_provider}
              </Fact>
            </div>
            {(a.tools.length > 0 || a.guardrails.length > 0) && (
              <div className="grid lg:grid-cols-[minmax(0,1fr)_22rem] gap-4 mt-4">
                <div className="overflow-x-auto scrollbar-thin">
                  <table className="w-full text-sm">
                    <thead className="text-xs text-muted">
                      <tr>
                        <th className={th}>Tool</th>
                        <th className={th}>What it does</th>
                        <th className={th}>Served by</th>
                        <th className={th}>State</th>
                      </tr>
                    </thead>
                    <tbody>
                      {a.tools.map((t) => (
                        <tr key={t.name} className="border-t border-line">
                          <td className={`${td} whitespace-nowrap`}>
                            <div className="font-medium">{t.label}</div>
                            <code className="text-xs text-muted">{t.name}</code>
                          </td>
                          <td className={td}>{t.purpose}</td>
                          <td className={`${td} text-muted`}>{t.backend}</td>
                          <td className={td}>
                            <Badge tone={t.enabled ? "ok" : "muted"}>{t.enabled ? "on" : "off"}</Badge>
                            {t.note && <div className="text-xs text-muted mt-0.5 max-w-[14rem]">{t.note}</div>}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <div className="rounded-lg border border-line p-3">
                  <div className="text-sm font-medium mb-2 flex items-center gap-1.5">
                    <ShieldCheck size={14} /> Guardrails
                  </div>
                  <ul className="space-y-1.5 text-sm">
                    {a.guardrails.map((g) => (
                      <li key={g} className="flex gap-2">
                        <Check size={14} className="text-ok shrink-0 mt-0.5" />
                        {g}
                      </li>
                    ))}
                  </ul>
                  <div className="text-xs text-muted mt-3">
                    Live settings: grounding check {a.settings.grounding_check}, answer cache {a.settings.semantic_cache}, portfolio
                    questions {a.settings.portfolio_questions}.
                  </div>
                </div>
              </div>
            )}
          </Card>
        ))}
        {data && agents.length === 0 && <Empty>No agent matches the search.</Empty>}
      </div>
      {agents.length > 0 && <div className="mt-3">{control}</div>}
      <div className="text-xs text-muted mt-3">
        Agents are registered in the Agent Registry tables (revision 0009). Registering agents from this page, and versioned agents with
        their own evaluations and release gate, are on the roadmap (R6).
      </div>
    </Page>
  );
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="rounded-lg bg-sunken/60 px-3 py-2 min-w-0">
      <div className="text-xs text-muted">{label}</div>
      <div className="truncate">{children}</div>
    </div>
  );
}

// ------------------------------------------------------------------------------------- Models
export const STATUS_TONE: Record<string, string> = { approved: "ok", candidate: "accent", unavailable: "muted", retired: "muted" };

type ModelsTab = "catalog" | "register" | "parameters" | "council" | "upgrade";

export function ModelsPage({ route = [], onRoute, go }: { route?: string[]; onRoute?: (parts: string[]) => void; go?: Go }) {
  const { features } = useAccess();
  const governed = features?.model_governance !== false; // MM8: the Register and Council tabs (config/features.yaml)
  const tab: ModelsTab =
    route[0] === "upgrade"
      ? "upgrade"
      : governed && (route[0] === "register" || route[0] === "parameters" || route[0] === "council")
        ? route[0]
        : "catalog";
  return (
    <Page
      title="Model Management"
      subtitle="The models you can use here"
      info={
        <>
          <span className="block">Platform administrators add and edit models and prices.</span>
          <span className="block">The gateway route decides which model answers in this environment.</span>
        </>
      }
    >
      <Tabs<ModelsTab>
        value={tab}
        onChange={(t) => onRoute?.(t === "catalog" ? [] : [t])}
        tabs={[
          { id: "catalog", label: "Catalog" },
          ...(governed
            ? [
                { id: "register" as const, label: "Register" },
                { id: "parameters" as const, label: "Parameters" },
                {
                  id: "council" as const,
                  label: (
                    <span className="inline-flex items-center gap-1.5">
                      Council <Badge tone="warn">soon</Badge>
                    </span>
                  ),
                },
              ]
            : []),
          {
            id: "upgrade",
            label: (
              <span className="inline-flex items-center gap-1.5">
                Upgrade readiness <Badge tone="warn">soon</Badge>
              </span>
            ),
          },
        ]}
      />
      {tab === "catalog" ? (
        <ModelCatalog route={route} onRoute={(p) => onRoute?.(p)} />
      ) : tab === "register" ? (
        <ModelRegisterTab route={route.slice(1)} onRoute={(p) => onRoute?.(p)} />
      ) : tab === "parameters" ? (
        <ParametersTab />
      ) : tab === "council" ? (
        <Card className="p-4 text-sm text-muted">
          The model council decides on proposed models here, with the assessment and its scorecard. It comes next.
        </Card>
      ) : (
        <ModelUpgrade go={go} model={route[1]} onModel={(k) => onRoute?.(["upgrade", k])} />
      )}
    </Page>
  );
}

function RetireModel({ model, onClose, onRetired }: { model: ModelInfo; onClose: () => void; onRetired: () => void }) {
  return (
    <ConfirmDialog
      title={`Retire ${model.key}?`}
      subtitle="Model"
      action="Retire model"
      check={() => api.modelImpact(model.key)}
      onClose={onClose}
      onConfirm={() => api.retireModel(model.key).then(onRetired)}
    >
      <p>
        The model's status becomes <b>retired</b>. It can no longer be chosen for agents, evaluations or the Playground, in any
        organization.
      </p>
      <p className="text-muted">
        Nothing is deleted: its calls, prices and evaluation runs stay. To use it again, edit it and change the status.
      </p>
    </ConfirmDialog>
  );
}

function ModelCatalog({ route, onRoute }: { route: string[]; onRoute: (parts: string[]) => void }) {
  const [list, setList] = useState<ModelList | null>(null);
  const [error, setError] = useState<unknown>(null);
  const load = () =>
    api
      .platformModels()
      .then((l) => {
        setList(l);
        setError(null);
      })
      .catch(setError);
  useEffect(() => {
    load();
  }, []);
  const data = list?.models;
  const usage = useUsage();
  const [show, setShow] = useState<"routed" | "all">("routed");
  const [retiring, setRetiring] = useState<ModelInfo | null>(null);
  const [noticing, setNoticing] = useState<ModelInfo | null>(null); // the model whose notice is being recorded or edited
  const [saved, setSaved] = useState<string | null>(null); // shown first, so a new model is seen at once
  const rows = (data ?? []).filter((m) => show === "all" || m.routed).sort((a, b) => Number(b.key === saved) - Number(a.key === saved));
  const { visible, control } = usePagination(rows, [show]);
  const chosen = route[0] === "edit" ? (data?.find((m) => m.key === route[1] && m.in_catalog) ?? null) : null;
  const adding = route[0] === "add" ? (data?.find((m) => m.key === route[1] && !m.in_catalog && m.via_gateway) ?? null) : null;
  if (list?.can_edit && (route[0] === "new" || chosen || adding)) {
    return (
      <ModelForm
        key={route.join("/")}
        model={chosen}
        from={adding}
        options={list.form}
        onBack={() => onRoute([])}
        onSaved={(key) => {
          load().then(() => {
            setShow("all");
            setSaved(key);
            onRoute([]);
            announce(`${key} is in the list`);
          });
        }}
      />
    );
  }
  return (
    <>
      <ErrorNotice error={error} />
      <ErrorNotice error={usage.error} compact className="mb-3" />
      {data == null && error == null && <Loading what="models" />}
      {retiring && (
        <RetireModel
          model={retiring}
          onClose={() => setRetiring(null)}
          onRetired={() => {
            const key = retiring.key;
            setRetiring(null);
            load().then(() => announce(`${key} is retired`));
          }}
        />
      )}
      {noticing && data && (
        <ModelNoticeDialog
          model={noticing}
          models={data}
          onClose={() => setNoticing(null)}
          onSaved={(message) => {
            setNoticing(null);
            load().then(() => announce(message));
          }}
        />
      )}
      {data && (
        <Card className="overflow-hidden">
          <div className="px-4 pt-3 pb-2 flex items-center gap-3 text-sm">
            <span className="text-muted">
              {rows.length} of {data.length} models
            </span>
            <div className="ml-auto inline-flex rounded-lg border border-line overflow-hidden text-xs">
              {(["routed", "all"] as const).map((k) => (
                <button
                  key={k}
                  onClick={() => setShow(k)}
                  className={`px-2.5 py-1 ${show === k ? "bg-sunken font-medium" : "text-muted hover:bg-sunken"}`}
                >
                  {k === "routed" ? "Routed here" : "Whole catalog"}
                </button>
              ))}
            </div>
            {list?.can_edit && (
              <button onClick={() => onRoute(["new"])} className={btn.primary}>
                <Plus size={14} /> Add model
              </button>
            )}
          </div>
          {rows.length === 0 ? (
            <Empty>No model is routed in this environment.</Empty>
          ) : (
            <div className="overflow-x-auto scrollbar-thin">
              <table className="w-full text-sm">
                <thead className="text-xs text-muted">
                  <tr>
                    <th className={th}>Model</th>
                    <th className={th}>Role</th>
                    <th className={th}>Status</th>
                    <th className={th}>Gateway route</th>
                    <th className={th}>Price per 1M tokens (in · out)</th>
                    <th className={th}>Calls, 7 d</th>
                    {list?.can_edit && <th className={th}>Actions</th>}
                  </tr>
                </thead>
                <tbody>
                  {visible.map((m) => {
                    const u = usage.byModel[m.key];
                    return (
                      <tr key={m.key} className="border-t border-line">
                        <td className={`${td} whitespace-nowrap`}>
                          <div className="font-medium flex items-center gap-1.5">
                            {m.key}
                            {m.default_app && <Badge tone="accent">app default</Badge>}
                            {m.default_judge && <Badge tone="accent">judge default</Badge>}
                          </div>
                          <div className="text-xs text-muted">{[m.family, m.provider].filter(Boolean).join(" · ") || m.task}</div>
                          {m.notice && <NoticeBadge notice={m.notice} retired={m.status === "retired"} />}
                          {m.allowed && m.allowed.state !== "allowed" && (
                            <div className="mt-1">
                              <Badge
                                tone={m.allowed.state === "not_allowed" ? "bad" : "warn"}
                                title={`${m.allowed.reason}. ${list?.form.register_mode === "warn" ? "In warning mode this is only shown and logged." : "It cannot be chosen or called."}`}
                              >
                                {m.allowed.state === "not_allowed" ? "Not allowed here" : "Register not readable"}
                              </Badge>
                            </div>
                          )}
                          {m.register_label && (
                            <div className="text-xs text-muted">
                              Register: {m.register_label}
                              {m.model_version ? ` · ${m.model_version}` : ""}
                              {m.platform ? ` · ${m.platform}` : ""}
                            </div>
                          )}
                          {m.register_retires_on && !m.notice && (
                            <div className="mt-1">
                              <Badge tone="warn" title="The register says this model ends. Use the bell to record it as a notice.">
                                Register: ends {day(m.register_retires_on)}
                              </Badge>
                            </div>
                          )}
                        </td>
                        <td className={td}>{m.roles.length ? m.roles.join(", ") : m.task}</td>
                        <td className={td}>
                          <Badge tone={STATUS_TONE[m.status] ?? "warn"}>{m.status}</Badge>
                        </td>
                        <td className={`${td} whitespace-nowrap`}>
                          {m.route ?? <span className="text-muted">not routed here</span>}
                          {m.upstream_model && <div className="text-xs text-muted">pinned: {m.upstream_model}</div>}
                        </td>
                        <td className={`${td} whitespace-nowrap`}>
                          {m.input_usd_per_1m == null ? (
                            <span className="text-muted">no rate</span>
                          ) : (
                            <span title={`${m.price_source ?? ""} from ${m.price_from ?? "–"}`}>
                              ${m.input_usd_per_1m} · ${m.output_usd_per_1m}
                            </span>
                          )}
                        </td>
                        <td className={`${td} whitespace-nowrap`}>
                          {u ? (
                            <>
                              {fmt.int(u.calls)}
                              {u.errors > 0 && <span className="text-bad"> · {u.errors} err</span>}
                            </>
                          ) : (
                            <span className="text-muted">{usage.loaded ? "0" : "–"}</span>
                          )}
                        </td>
                        {list?.can_edit && (
                          <td className={`${td} whitespace-nowrap text-right`}>
                            {m.in_catalog ? (
                              <>
                                <IconButton icon={Pencil} label={`Edit ${m.key}`} tip="Edit" onClick={() => onRoute(["edit", m.key])} />
                                {(m.status !== "retired" || m.notice) && ( // a retired model: only to change or withdraw what exists
                                  <IconButton
                                    icon={BellRing}
                                    label={`${m.notice ? "Edit" : "Record"} notice of ${m.key}`}
                                    tip={m.notice ? "Edit notice" : "Record notice"}
                                    onClick={() => setNoticing(m)}
                                  />
                                )}
                                {m.status !== "retired" && (
                                  <IconButton icon={Archive} danger label={`Retire ${m.key}`} tip="Retire" onClick={() => setRetiring(m)} />
                                )}
                              </>
                            ) : (
                              <>
                                {/* routed by this environment's settings only: add it to the catalog to edit it; nothing to retire */}
                                <IconButton
                                  icon={Pencil}
                                  label={`Edit ${m.key}`}
                                  tip="Add to the catalog to edit it"
                                  onClick={() => onRoute(["add", m.key])}
                                  blocked={m.via_gateway ? null : "A built-in test model that makes no model call; it is not edited here."}
                                />
                                <IconButton
                                  icon={Archive}
                                  danger
                                  label={`Retire ${m.key}`}
                                  blocked="Set in this environment's settings, not in the catalog. Add it to the catalog first; then it can be retired."
                                />
                              </>
                            )}
                          </td>
                        )}
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
          {rows.length > 0 && <div className="px-3 pb-2">{control}</div>}
        </Card>
      )}
    </>
  );
}

// ------------------------------------------------------------------------------------- AI Gateway
/** The model the gateway has behind an alias; a change on its way shows both. */
function AliasModel({
  alias: a,
  pinned,
  onChange,
  name,
}: {
  alias?: GatewayAlias;
  pinned: string | null;
  onChange?: () => void;
  name: string;
}) {
  const model = a?.model ?? a?.wanted ?? pinned;
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
      <span>
        {model ?? (
          <span className="text-muted" title="The gateway decides the model">
            <Minus size={14} />
          </span>
        )}
      </span>
      {a?.status === "waiting" && (
        <Badge tone="warn" title="Written at the next check">
          changing to {a.wanted}
        </Badge>
      )}
      {a?.status === "failed" && (
        <Badge tone="bad" title={a.reason ?? undefined}>
          not confirmed
        </Badge>
      )}
      {a?.fixed && (
        <Badge tone="muted" title="Evaluations depend on this model. It is set in Model Management, Catalog">
          fixed
        </Badge>
      )}
      {onChange && (
        <button onClick={onChange} className={btn.link} aria-label={`Change the model of ${name}`}>
          Change
        </button>
      )}
      {a?.changed_at && <span className="text-xs text-muted w-full">changed {fmt.when(a.changed_at)}</span>}
    </div>
  );
}

function AliasEditor({
  alias: a,
  data,
  onClose,
  onSaved,
}: {
  alias: GatewayAlias;
  data: GatewayModels;
  onClose: () => void;
  onSaved: () => void;
}) {
  const now = a.wanted ?? a.model ?? "";
  const [model, setModel] = useState(now);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState<unknown>(null);
  const options = data.choices.includes(now) || !now ? data.choices : [now, ...data.choices];
  const save = async () => {
    setBusy(true);
    setFailed(null);
    try {
      await api.changeGatewayModel(a.route, model);
      announce("The model was changed");
      onSaved();
    } catch (e) {
      setFailed(e);
      setBusy(false);
    }
  };
  return (
    <div className="space-y-2 min-w-64 max-w-md">
      <select
        value={model}
        onChange={(e) => setModel(e.target.value)}
        aria-label={`Model behind ${a.route}`}
        className="w-full rounded-lg border border-line bg-panel px-2 py-1.5 text-sm"
      >
        {options.map((m) => (
          <option key={m} value={m}>
            {m}
          </option>
        ))}
      </select>
      {model !== now && (
        <p className="text-sm">
          Every agent that calls {a.route} gets this model within seconds. Please evaluate the published prompts again with it.
        </p>
      )}
      {model !== now && data.judges.includes(model) && (
        <p className="text-sm text-warn">This is also a judge's model, so it would score its own answers.</p>
      )}
      <ErrorNotice error={failed} compact />
      <div className="flex gap-2">
        <button onClick={save} disabled={busy || model === now} className={btn.primary}>
          Change model
        </button>
        <button onClick={onClose} className={btn.secondary}>
          Cancel
        </button>
      </div>
    </div>
  );
}

export function GatewayPage({ route = [], ...props }: { health: Record<string, string> | null; go?: Go; route?: string[] }) {
  return route[0] === "connection" ? <GatewayConnectionPage onBack={() => props.go?.("gateway", [])} /> : <GatewayOverview {...props} />;
}

function GatewayOverview({ health, go }: { health: Record<string, string> | null; go?: Go }) {
  const gw = useData<GatewayInfo>(() => api.gateway());
  const models = useData<ModelList>(() => api.platformModels());
  const usage = useUsage();
  const routed = (models.data?.models ?? []).filter((m) => m.via_gateway); // mock makes no gateway call
  const { visible, control } = usePagination(routed);
  const { can } = useAccess();
  const aliases = useData<GatewayModels>(() => api.gatewayModels());
  const [changed, setChanged] = useState<GatewayModels | null>(null);
  const live = changed ?? aliases.data;
  const [editing, setEditing] = useState<string | null>(null);
  const connected = health?.workspace_auth === "ok";
  const label = gw.data?.kind === "kong" ? "Kong" : gw.data?.kind === "unity_gateway" ? "Unity Gateway" : gw.data?.kind;
  return (
    <Page
      title="AI Gateway"
      subtitle="Every model call goes through here"
      info="Agents and their keys follow the Agent Registry. Agents call an alias, so a platform administrator can put another model behind it."
      actions={
        gw.data?.can_configure && go ? (
          <button onClick={() => go("gateway", ["connection"])} className={btn.secondary}>
            Configure connection
          </button>
        ) : undefined
      }
    >
      <ErrorNotice error={gw.error} />
      {gw.data && (
        <div className="grid md:grid-cols-4 gap-3 mb-4">
          <Fact label="Gateway">{label}</Fact>
          <Fact label="Address">
            <span title={gw.data.base_url ?? ""}>{gw.data.base_url ?? "–"}</span>
          </Fact>
          <Fact label="Authentication">
            {gw.data.auth_type.replace(/_/g, " ")}
            {gw.data.auth_header ? ` (${gw.data.auth_header} header)` : ""}
          </Fact>
          <Fact label="Credentials">
            {health == null ? (
              "checking…"
            ) : connected ? (
              <span className="text-ok">available</span>
            ) : (
              <span className="text-bad">{health.workspace_auth}</span>
            )}
          </Fact>
        </div>
      )}
      <GatewayAgentsCard onOpen={go && ((id) => go("marketplace", [id]))} />
      <ErrorNotice error={models.error} compact className="mb-3" />
      <ErrorNotice error={usage.error} compact className="mb-3" />
      <Card className="overflow-hidden">
        <h2 className="px-4 pt-3 pb-2 font-medium">Model aliases</h2>
        {models.data == null && models.error == null ? (
          <div className="px-4 pb-3 text-sm text-muted">Loading routes…</div>
        ) : routed.length === 0 ? (
          <Empty>No routes configured.</Empty>
        ) : (
          <div className="overflow-x-auto scrollbar-thin">
            <table className="w-full text-sm">
              <thead className="text-xs text-muted">
                <tr>
                  <th className={th}>Alias</th>
                  <th className={th}>Route</th>
                  <th className={th}>Model behind it</th>
                  <th className={th}>Calls, 7 d</th>
                  <th className={th}>Errors</th>
                  <th className={th}>p95 latency</th>
                </tr>
              </thead>
              <tbody>
                {visible.map((m) => {
                  const u = usage.byModel[m.key],
                    alias = live?.aliases.find((a) => a.route === m.route);
                  return (
                    <tr key={m.key} className="border-t border-line">
                      <td className={`${td} font-medium whitespace-nowrap`}>{m.key}</td>
                      <td className={`${td} whitespace-nowrap`}>
                        <code className="text-xs">{m.route}</code>
                      </td>
                      <td className={td}>
                        {alias && live && editing === m.key ? (
                          <AliasEditor
                            alias={alias}
                            data={live}
                            onClose={() => setEditing(null)}
                            onSaved={() => {
                              setEditing(null);
                              api
                                .gatewayModels()
                                .then(setChanged)
                                .catch(() => {});
                            }}
                          />
                        ) : (
                          <AliasModel
                            alias={alias}
                            pinned={m.upstream_model}
                            onChange={alias?.changeable && can("gateway.model.manage") ? () => setEditing(m.key) : undefined}
                            name={m.key}
                          />
                        )}
                      </td>
                      <td className={td}>{u ? fmt.int(u.calls) : usage.loaded ? "0" : "–"}</td>
                      <td className={td}>{u && u.errors > 0 ? <span className="text-bad">{u.errors}</span> : u ? "0" : "–"}</td>
                      <td className={td}>{u ? fmt.ms(u.p95_ms) : "–"}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
        {routed.length > 0 && <div className="px-3 pb-2">{control}</div>}
      </Card>
    </Page>
  );
}
