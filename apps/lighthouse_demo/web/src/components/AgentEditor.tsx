// Create or edit an agent of the Agent Registry Marketplace (POST / PUT /api/agents/marketplace) and
// confirm deleting one. Every choice comes from the server (/api/agents/marketplace/options): types and
// risk tiers from config/agent_options.yaml, models and judges from the model catalog, evaluation specs
// from config/evals, prompts from the Prompt Registry, the owner team from the signed-in person's
// organization. Choosing a prompt fills the alias it runs, its published version and the guardrails of
// the evaluation spec that tests it. The server checks every rule again.
import { ReactNode, useEffect, useState } from "react";
import { Info, Loader2, Plus, Trash2, X } from "lucide-react";
import { AgentForm, ApiError, api, MarketplaceAgent, MarketplaceOptions, ToolSpec } from "../api";
import { ConfirmDialog } from "./Confirm";
import { Badge, btn, ErrorNotice, IconButton, Modal } from "./ui";

const APP_SETTING = "__app_setting__"; // model: follow the app's default model (stored as no pin)
const input = "w-full rounded-lg border border-line bg-bg px-2.5 py-1.5 text-sm outline-none focus:border-accent/60 disabled:opacity-60";
type Errors = Record<string, string>;
type State = Omit<AgentForm, "runs_in_app"> & { runs_in_app: "" | "yes" | "no"; guardrails_text: string };

function blank(o: MarketplaceOptions): State {
  return {
    agent_id: o.suggested_agent_id,
    display_name: "",
    description: "",
    agent_type: "",
    status: "",
    current_version: "",
    use_case_id: "",
    owner_team: o.owner_team ?? "",
    risk_tier: "",
    runs_in_app: "",
    runtime: "",
    interface: "",
    model_key: "",
    judge_model_key: "",
    eval_spec: "",
    prompt_name: "",
    guardrails: [],
    guardrails_text: "",
    notes: "",
    tools: [],
  };
}

function fromAgent(a: MarketplaceAgent, o: MarketplaceOptions): State {
  return {
    agent_id: a.id,
    display_name: a.name,
    description: a.summary ?? "",
    agent_type: a.agent_type,
    status: a.status,
    current_version: a.current_version ?? "",
    use_case_id: a.use_case_id ?? "",
    owner_team: a.owner_team ?? "",
    risk_tier: a.risk_tier ?? "",
    runs_in_app: o.runtimes.includes(a.runtime) ? "yes" : "no",
    runtime: a.runtime,
    interface: a.interface,
    model_key: a.model_key ?? APP_SETTING,
    judge_model_key: a.judge_model_key ?? "",
    eval_spec: a.eval_spec ?? "",
    prompt_name: a.prompt?.short_name ?? "",
    guardrails: a.guardrails,
    guardrails_text: a.guardrails.join("\n"),
    notes: a.version_notes ?? "",
    tools: a.tool_specs ?? [],
  };
}

/** Fields the person must fill (tools are optional); the server checks the same and more. */
function missing(f: State, ownerEditable: boolean): Errors {
  const e: Errors = {};
  const need: [keyof State, string][] = [
    ["display_name", "Name"],
    ["description", "Description"],
    ["agent_type", "Type"],
    ["status", "Status"],
    ["use_case_id", "Use case"],
    ["risk_tier", "Risk tier"],
    ["runs_in_app", "Runs in this app"],
    ["runtime", "Runtime"],
    ["interface", "Interface"],
    ["model_key", "Model"],
    ["judge_model_key", "Judge model"],
    ["eval_spec", "Evaluation spec"],
    ["prompt_name", "Prompt"],
    ["notes", "Notes"],
  ];
  for (const [k] of need) if (!String(f[k] ?? "").trim()) e[k] = "is required";
  if (ownerEditable && !String(f.owner_team ?? "").trim()) e.owner_team = "is required";
  if (!/^\d+$/.test(String(f.current_version)) || Number(f.current_version) < 1) e.current_version = "a whole number from 1";
  if (!f.guardrails_text.split("\n").some((l) => l.trim())) e.guardrails = "at least one guardrail is required";
  f.tools.forEach((t, i) => {
    if (!t.tool_name.trim() || !t.label.trim() || !t.backend_kind) e.tools = `tool ${i + 1}: name, label and kind are required`;
  });
  return e;
}

export function AgentEditor({
  agent,
  onClose,
  onSaved,
}: {
  agent: MarketplaceAgent | null;
  onClose: () => void;
  onSaved: (agentId: string, message: string) => void;
}) {
  const editing = agent != null;
  const [options, setOptions] = useState<MarketplaceOptions | null>(null);
  const [loadError, setLoadError] = useState<unknown>(null);
  const [form, setForm] = useState<State | null>(null);
  const [errors, setErrors] = useState<Errors>({});
  const [saveError, setSaveError] = useState<unknown>(null);
  const [saving, setSaving] = useState(false);
  const [riskHelp, setRiskHelp] = useState(false);

  useEffect(() => {
    let live = true;
    api
      .marketplaceOptions()
      .then((o) => {
        if (live) {
          setOptions(o);
          setForm(agent ? fromAgent(agent, o) : blank(o));
        }
      })
      .catch((e) => {
        if (live) setLoadError(e);
      });
    return () => {
      live = false;
    };
  }, [agent]);

  const ownerEditable = !!options && !options.owner_team && !editing;
  const set = <K extends keyof State>(key: K, value: State[K]) => {
    setForm((f) => (f ? { ...f, [key]: value } : f));
    setErrors((e) => {
      const { [key as string]: _, ...rest } = e;
      return rest;
    });
  };
  const prompt = options?.prompts.find((p) => p.short_name === form?.prompt_name) ?? null;
  const specOfPrompt = (name: string) => options?.eval_specs.find((s) => s.prompt_name === name) ?? null;
  const selectedSpec = options?.eval_specs.find((s) => s.name === form?.eval_spec) ?? null;

  /** Choosing a prompt fills the guardrails of the spec that evaluates it (and that spec, if none is chosen). */
  const choosePrompt = (name: string) => {
    if (!form) return;
    const spec = specOfPrompt(name);
    setForm({
      ...form,
      prompt_name: name,
      eval_spec: form.eval_spec || spec?.name || "",
      guardrails_text: spec ? spec.guardrails.join("\n") : form.guardrails_text,
    });
    setErrors((e) => {
      const { prompt_name: _p, guardrails: _g, eval_spec: _s, ...rest } = e;
      return rest;
    });
  };
  const chooseRunsHere = (v: "" | "yes" | "no") => {
    if (!form || !options) return;
    const here = v === "yes";
    setForm({
      ...form,
      runs_in_app: v,
      runtime: here
        ? options.runtimes.includes(form.runtime)
          ? form.runtime
          : ""
        : options.runtimes.includes(form.runtime)
          ? ""
          : form.runtime,
      interface: here
        ? options.app_interfaces.includes(form.interface)
          ? form.interface
          : (options.app_interfaces[0] ?? "")
        : form.interface,
    });
    setErrors((e) => {
      const { runs_in_app: _a, runtime: _b, interface: _c, ...rest } = e;
      return rest;
    });
  };

  const save = async () => {
    if (!form || !options) return;
    const local = missing(form, ownerEditable);
    setErrors(local);
    if (Object.keys(local).length) return;
    const body: AgentForm = {
      ...form,
      runs_in_app: form.runs_in_app === "yes",
      current_version: Number(form.current_version),
      model_key: form.model_key === APP_SETTING ? "" : form.model_key,
      guardrails: form.guardrails_text
        .split("\n")
        .map((l) => l.trim())
        .filter(Boolean),
      tools: form.tools.map((t) => ({ ...t, tool_name: t.tool_name.trim(), label: t.label.trim(), purpose: t.purpose.trim() })),
    };
    delete (body as any).guardrails_text;
    setSaving(true);
    setSaveError(null);
    try {
      if (editing && agent) {
        const r = await api.updateAgent(agent.id, body);
        onSaved(agent.id, r.new_version ? `Saved ${form.display_name}: version ${r.version} registered.` : `Saved ${form.display_name}.`);
      } else {
        const r = await api.createAgent(body);
        onSaved(r.agent_id, `Created ${form.display_name} (${r.agent_id}).`);
      }
    } catch (e) {
      const fields = fieldErrors(e);
      if (fields) setErrors(fields.fields);
      setSaveError(fields ? fields.message : e);
    } finally {
      setSaving(false);
    }
  };

  const title = editing ? `Edit ${agent!.name}` : "New agent";
  const fromConfig = editing && options?.config_agents.includes(agent!.id);
  return (
    <Modal
      wide
      title={title}
      subtitle={editing ? <code>{agent!.id}</code> : "Every field is required except tools."}
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose} className={btn.secondary}>
            Cancel
          </button>
          <button onClick={save} disabled={!form || saving} className={btn.primary}>
            {saving && <Loader2 size={14} className="animate-spin" />}
            {editing ? "Save changes" : "Create agent"}
          </button>
        </>
      }
    >
      <ErrorNotice error={loadError} />
      {!form && !loadError && (
        <div className="text-sm text-muted flex items-center gap-2">
          <Loader2 size={14} className="animate-spin" /> Loading the choices…
        </div>
      )}
      {form && options && (
        <div className="space-y-5">
          {fromConfig && (
            <div className="rounded-lg border border-warn/40 bg-warn/10 px-3 py-2 text-sm">
              This agent is also configured in <code>config/evals</code>. Running <code>lighthouse platform agents sync</code> sets its
              name, owner, status and other agent fields back to that configuration.
            </div>
          )}
          {editing && (
            <div className="rounded-lg border border-line bg-sunken/60 px-3 py-2 text-xs text-muted">
              A registered version is never rewritten. To change the prompt, model, judge model, evaluation spec, guardrails, tools or
              notes, raise the current version (now {agent!.current_version ?? "none"}).
            </div>
          )}
          <ErrorNotice error={saveError} compact />

          <Section title="Agent">
            <Field label="Agent ID" hint="Generated automatically; it never changes.">
              <input value={form.agent_id} disabled className={`${input} font-mono`} />
            </Field>
            <Field label="Name" error={errors.display_name}>
              <input
                value={form.display_name}
                onChange={(e) => set("display_name", e.target.value)}
                maxLength={120}
                className={input}
                placeholder="e.g. Claim Document Checker"
              />
            </Field>
            <Field label="Description" error={errors.description} wide>
              <textarea
                value={form.description}
                onChange={(e) => set("description", e.target.value)}
                rows={2}
                maxLength={1000}
                className={input}
                placeholder="What the agent prepares for a person, and what it never decides"
              />
            </Field>
            <Field label="Type" error={errors.agent_type} hint={options.types.find((t) => t.code === form.agent_type)?.description}>
              <Select value={form.agent_type} onChange={(v) => set("agent_type", v)} items={options.types.map((t) => [t.code, t.label])} />
            </Field>
            <Field label="Status" error={errors.status} hint={options.statuses.find((t) => t.code === form.status)?.description}>
              <Select value={form.status} onChange={(v) => set("status", v)} items={options.statuses.map((t) => [t.code, t.label])} />
            </Field>
            <Field label="Current version" error={errors.current_version}>
              <input
                type="number"
                min={1}
                step={1}
                value={form.current_version}
                onChange={(e) => set("current_version", e.target.value)}
                className={input}
                placeholder="e.g. 1"
              />
            </Field>
            <Field label="Use case" error={errors.use_case_id} hint="Lowercase letters, digits and _; tags every model call of the agent.">
              <input
                value={form.use_case_id}
                onChange={(e) => set("use_case_id", e.target.value.toLowerCase())}
                list="agent-use-cases"
                maxLength={100}
                className={input}
                placeholder="e.g. claim_document_check"
              />
              <datalist id="agent-use-cases">
                {options.use_cases.map((u) => (
                  <option key={u} value={u} />
                ))}
              </datalist>
            </Field>
            <Field
              label="Owner team"
              error={errors.owner_team}
              hint={
                editing
                  ? "The team that registered the agent."
                  : options.owner_team
                    ? `Your ${options.owner_team_from}.`
                    : "Nobody is signed in: name the team."
              }
            >
              <input
                value={form.owner_team ?? ""}
                onChange={(e) => set("owner_team", e.target.value)}
                disabled={!ownerEditable}
                className={input}
              />
            </Field>
            <Field
              label={
                <span className="inline-flex items-center gap-1">
                  Risk tier
                  <button
                    type="button"
                    onClick={() => setRiskHelp((v) => !v)}
                    title="How to choose the risk tier"
                    aria-label="How to choose the risk tier"
                    className={`rounded-full p-0.5 ${riskHelp ? "text-accent" : "text-muted hover:text-ink"}`}
                  >
                    <Info size={14} />
                  </button>
                </span>
              }
              error={errors.risk_tier}
              hint={options.risk_tiers.tiers.find((t) => t.code === form.risk_tier)?.description}
            >
              <Select
                value={form.risk_tier}
                onChange={(v) => set("risk_tier", v)}
                items={options.risk_tiers.tiers.map((t) => [t.code, t.label])}
              />
            </Field>
            {riskHelp && <RiskGuide options={options} onClose={() => setRiskHelp(false)} />}
          </Section>

          <Section title="Where it runs">
            <Field
              label="Runs in this app"
              error={errors.runs_in_app}
              hint={
                form.runs_in_app === "yes"
                  ? "Opens with Open agent when its status is live."
                  : form.runs_in_app === "no"
                    ? "Listed here; it runs elsewhere (for example another service)."
                    : undefined
              }
            >
              <Select
                value={form.runs_in_app}
                onChange={(v) => chooseRunsHere(v as State["runs_in_app"])}
                items={[
                  ["yes", "Yes, it runs in this app"],
                  ["no", "No, listed only (runs elsewhere)"],
                ]}
              />
            </Field>
            <Field
              label="Runtime"
              error={errors.runtime}
              hint={form.runs_in_app === "yes" ? "This app's agent runtimes." : "Where the agent runs, e.g. a service or module name."}
            >
              {form.runs_in_app === "yes" ? (
                <Select
                  value={form.runtime}
                  onChange={(v) => {
                    set("runtime", v);
                    if (options.runtime_interfaces[v]) set("interface", options.runtime_interfaces[v]);
                  }}
                  items={options.runtimes.map((r) => [r, r])}
                />
              ) : (
                <input
                  value={form.runtime}
                  onChange={(e) => set("runtime", e.target.value)}
                  maxLength={200}
                  disabled={!form.runs_in_app}
                  className={`${input} font-mono`}
                  placeholder="e.g. claims-intake-service"
                />
              )}
            </Field>
            <Field
              label="Interface"
              error={errors.interface}
              hint={form.runs_in_app === "yes" ? "How it opens in this app." : "How people or systems reach it, e.g. chat or api."}
            >
              {form.runs_in_app === "yes" ? (
                <Select value={form.interface} onChange={(v) => set("interface", v)} items={options.app_interfaces.map((i) => [i, i])} />
              ) : (
                <input
                  value={form.interface}
                  onChange={(e) => set("interface", e.target.value.toLowerCase())}
                  maxLength={30}
                  disabled={!form.runs_in_app}
                  className={input}
                  placeholder="e.g. api"
                />
              )}
            </Field>
          </Section>

          <Section title="Version: what it runs">
            <Field label="Model" error={errors.model_key}>
              <Select
                value={form.model_key}
                onChange={(v) => set("model_key", v)}
                items={[
                  [APP_SETTING, "The app setting (default model)"],
                  ...options.models.map((m) => [m.key, catalogLabel(m)] as [string, string]),
                ]}
              />
            </Field>
            <Field label="Judge model" error={errors.judge_model_key}>
              <Select
                value={form.judge_model_key}
                onChange={(v) => set("judge_model_key", v)}
                items={options.judge_models.map((m) => [m.key, catalogLabel(m)])}
              />
            </Field>
            <Field
              label="Evaluation spec"
              error={errors.eval_spec}
              hint={
                selectedSpec && form.prompt_name && selectedSpec.prompt_name !== form.prompt_name
                  ? `This spec evaluates ${selectedSpec.prompt_name ?? "no prompt"}, not the chosen prompt.`
                  : undefined
              }
            >
              <Select
                value={form.eval_spec}
                onChange={(v) => set("eval_spec", v)}
                items={options.eval_specs.map((s) => [s.name, s.prompt_name ? `${s.name} (prompt ${s.prompt_name})` : s.name])}
              />
            </Field>
            <Field label="Notes" error={errors.notes} wide>
              <textarea
                value={form.notes}
                onChange={(e) => set("notes", e.target.value)}
                rows={2}
                maxLength={1000}
                className={input}
                placeholder="What this version changes, and why"
              />
            </Field>
          </Section>

          <Section title="Prompt (one per agent)">
            {options.prompts_error && (
              <div className="sm:col-span-2 rounded-lg border border-warn/40 bg-warn/10 px-3 py-2 text-sm">
                {options.prompts_error} Please try again later.
              </div>
            )}
            <Field label="Prompt" error={errors.prompt_name} hint="Prompts another agent runs cannot be chosen.">
              <select value={form.prompt_name} onChange={(e) => choosePrompt(e.target.value)} className={input}>
                <option value="">Select…</option>
                {options.prompts.map((p) => {
                  const taken = !!p.used_by && p.used_by !== agent?.id;
                  return (
                    <option key={p.short_name} value={p.short_name} disabled={taken}>
                      {p.short_name}
                      {taken ? ` (runs in ${p.used_by})` : ""}
                    </option>
                  );
                })}
              </select>
            </Field>
            <Field label="Alias it runs" hint="The published version (set when a version is approved and published).">
              <input value={prompt ? `@${prompt.alias}` : ""} disabled className={input} placeholder="Filled from the prompt" />
            </Field>
            <Field label="Published version">
              <input
                value={prompt ? (prompt.published_version ? `v${prompt.published_version}` : "none yet (not published)") : ""}
                disabled
                className={input}
                placeholder="Filled from the prompt"
              />
            </Field>
            <Field
              label="Guardrails"
              error={errors.guardrails}
              wide
              hint={
                form.prompt_name
                  ? specOfPrompt(form.prompt_name)
                    ? `Filled from evaluation spec ${specOfPrompt(form.prompt_name)!.name}: its hard gates and judge guidelines. One per line.`
                    : "No evaluation spec tests this prompt: write the guardrails, one per line."
                  : "Filled when you choose the prompt. One per line."
              }
            >
              <textarea
                value={form.guardrails_text}
                onChange={(e) => set("guardrails_text", e.target.value)}
                rows={5}
                className={`${input} text-xs`}
              />
            </Field>
          </Section>

          <ToolsEditor tools={form.tools} options={options} error={errors.tools} onChange={(t) => set("tools", t)} />
        </div>
      )}
    </Modal>
  );
}

function catalogLabel(m: { key: string; status: string; routed: boolean }) {
  return `${m.key}${m.status !== "approved" ? ` · ${m.status}` : ""}${m.routed ? "" : " · not routed here"}`;
}

/** {message, fields} from a 422 of the form API, else null. */
function fieldErrors(e: unknown): { message: string; fields: Errors } | null {
  if (!(e instanceof ApiError)) return null;
  try {
    const d = JSON.parse(e.detail);
    if (d && typeof d === "object" && d.message) return { message: d.message, fields: d.fields ?? {} };
  } catch {
    /* plain text */
  }
  return null;
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section>
      <h3 className="text-sm font-semibold mb-2">{title}</h3>
      <div className="grid sm:grid-cols-2 gap-x-4 gap-y-3">{children}</div>
    </section>
  );
}

function Field({
  label,
  hint,
  error,
  wide,
  children,
}: {
  label: ReactNode;
  hint?: string;
  error?: string;
  wide?: boolean;
  children: ReactNode;
}) {
  return (
    <label className={`block min-w-0 ${wide ? "sm:col-span-2" : ""}`}>
      <span className="block text-xs text-muted mb-1">{label}</span>
      {children}
      {error ? (
        <span className="block text-xs text-bad mt-1">{error}</span>
      ) : hint ? (
        <span className="block text-xs text-muted mt-1">{hint}</span>
      ) : null}
    </label>
  );
}

function Select({ value, onChange, items }: { value: string; onChange: (v: string) => void; items: [string, string][] }) {
  return (
    <select value={value} onChange={(e) => onChange(e.target.value)} className={input}>
      <option value="">Select…</option>
      {items.map(([v, l]) => (
        <option key={v} value={v}>
          {l}
        </option>
      ))}
    </select>
  );
}

function RiskGuide({ options, onClose }: { options: MarketplaceOptions; onClose: () => void }) {
  const r = options.risk_tiers;
  return (
    <div className="sm:col-span-2 rounded-lg border border-accent/30 bg-accent/5 p-3 text-sm">
      <div className="flex items-start gap-2">
        <div className="flex-1">
          <div className="font-medium mb-1">How to choose the risk tier</div>
          <div className="text-muted">{r.how_to_choose}</div>
        </div>
        <button type="button" onClick={onClose} className="p-1 rounded-md text-muted hover:bg-sunken" title="Close">
          <X size={14} />
        </button>
      </div>
      <div className="overflow-x-auto mt-2">
        <table className="w-full text-xs">
          <thead className="text-muted">
            <tr>
              <th className="text-left py-1 pr-2">Factor</th>
              <th className="text-left py-1 pr-2">Low</th>
              <th className="text-left py-1 pr-2">Medium</th>
              <th className="text-left py-1">High</th>
            </tr>
          </thead>
          <tbody>
            {r.factors.map((f) => (
              <tr key={f.name} className="border-t border-line align-top">
                <td className="py-1 pr-2 font-medium whitespace-nowrap">{f.name}</td>
                <td className="py-1 pr-2">{f.low}</td>
                <td className="py-1 pr-2">{f.medium}</td>
                <td className="py-1">{f.high}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <ul className="mt-2 space-y-1 text-xs">
        {r.tiers.map((t) => (
          <li key={t.code}>
            <Badge tone={t.code === "high" ? "bad" : t.code === "medium" ? "warn" : "ok"}>{t.label}</Badge> {t.description}
          </li>
        ))}
      </ul>
    </div>
  );
}

function ToolsEditor({
  tools,
  options,
  error,
  onChange,
}: {
  tools: ToolSpec[];
  options: MarketplaceOptions;
  error?: string;
  onChange: (t: ToolSpec[]) => void;
}) {
  const update = (i: number, patch: Partial<ToolSpec>) => onChange(tools.map((t, j) => (j === i ? { ...t, ...patch } : t)));
  return (
    <section>
      <div className="flex items-center gap-2 mb-2">
        <h3 className="text-sm font-semibold">
          Tools <span className="font-normal text-muted">(optional)</span>
        </h3>
        <button
          type="button"
          onClick={() => onChange([...tools, { tool_name: "", label: "", purpose: "", backend_kind: "", required_feature: "none" }])}
          disabled={tools.length >= 20}
          className={`${btn.secondary} ml-auto`}
        >
          <Plus size={14} /> Add tool
        </button>
      </div>
      {error && <div className="text-xs text-bad mb-2">{error}</div>}
      {tools.length === 0 && <div className="text-sm text-muted">No tools: the agent answers with its prompt only.</div>}
      <div className="space-y-2">
        {tools.map((t, i) => (
          <div key={i} className="grid sm:grid-cols-[1fr_1fr_2fr_1fr_1fr_auto] gap-2 items-start">
            <input
              value={t.tool_name}
              onChange={(e) => update(i, { tool_name: e.target.value.toLowerCase() })}
              placeholder="tool_name"
              className={`${input} font-mono`}
              aria-label="Tool name"
            />
            <input
              value={t.label}
              onChange={(e) => update(i, { label: e.target.value })}
              placeholder="Label"
              className={input}
              aria-label="Tool label"
            />
            <input
              value={t.purpose}
              onChange={(e) => update(i, { purpose: e.target.value })}
              placeholder="What it does"
              className={input}
              aria-label="Tool purpose"
            />
            <select
              value={t.backend_kind}
              onChange={(e) => update(i, { backend_kind: e.target.value })}
              className={input}
              aria-label="Tool kind"
            >
              <option value="">Kind…</option>
              {options.tool_backend_kinds.map((k) => (
                <option key={k} value={k}>
                  {k}
                </option>
              ))}
            </select>
            <select
              value={t.required_feature}
              onChange={(e) => update(i, { required_feature: e.target.value })}
              className={input}
              aria-label="Needs"
            >
              {options.tool_required_features.map((k) => (
                <option key={k} value={k}>
                  {k === "none" ? "needs nothing" : `needs ${k}`}
                </option>
              ))}
            </select>
            <IconButton
              icon={Trash2}
              danger
              label={`Remove tool ${t.tool_name || i + 1}`}
              tip="Remove this tool"
              onClick={() => onChange(tools.filter((_, j) => j !== i))}
            />
          </div>
        ))}
      </div>
    </section>
  );
}

/** Retire, never delete (ADR-037): the agent stays listed as retired, with its versions, tools and history. */
export function RetireAgent({
  agent,
  onClose,
  onRetired,
}: {
  agent: MarketplaceAgent;
  onClose: () => void;
  onRetired: (message: string) => void;
}) {
  return (
    <ConfirmDialog
      title={`Retire ${agent.name}?`}
      subtitle={<code>{agent.id}</code>}
      action="Retire agent"
      check={() => api.agentImpact(agent.id)}
      onClose={onClose}
      onConfirm={() =>
        api
          .retireAgent(agent.id)
          .then(() => onRetired(`Retired ${agent.name}. It stays in the Agent Registry as retired; filter by Retired to see it.`))
      }
    >
      <p>
        The agent's status becomes <b>retired</b>: nobody can open, run or edit it any more, and its conversations cannot be continued.
        Retiring is final.
      </p>
      <p className="text-muted">
        Nothing is deleted. Its versions, tools, conversations and evaluation runs are kept as history, and its prompt can be given to
        another agent or retired.
      </p>
    </ConfirmDialog>
  );
}
