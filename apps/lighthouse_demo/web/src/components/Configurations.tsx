// Evaluation configurations of a use case (US5, ADR-030): a saved selection of dataset version, scorers,
// prompt versions and models. A run uses exactly that. Saved ones are never changed; "Copy" starts a new one.
import { ReactNode, useEffect, useRef, useState } from "react";
import { Archive, Copy, Loader2, Play, Plus } from "lucide-react";
import { api, ConfigurationOptions, EvalConfiguration, fmt, NewConfiguration } from "../api";
import { useAccess } from "./Access";
import { ConfirmDialog } from "./Confirm";
import { useActivity } from "./Activity";
import { useJobs } from "./EvalJobs";
import { Card } from "./Page";
import { Badge, btn, Empty, ErrorNotice, IconButton, usePagination, verdictTone } from "./ui";

const field = "mt-1 w-full rounded-lg border border-line bg-bg px-3 py-1.5 text-sm";
const Busy = () => <Loader2 size={14} className="animate-spin" />;
const short = (n: string) => n.split(".").pop() ?? n;
const REF: Record<string, string> = { latest: "latest version", "@champion": "published version" };
const ref = (p: string) => REF[p] ?? `v${p}`;
const key = (s: { source: string; kind: string; name: string }) => `${s.source}/${s.kind}/${s.name}`;
const datasetLabel = (name: string) => (name.startsWith("golden:") ? "golden set (seed file)" : short(name));

export function ConfigurationsPanel({ useCase, onOpenRun }: { useCase: string; onOpenRun?: (runId: string) => void }) {
  const { can } = useAccess();
  const { jobs, refresh } = useJobs();
  const { started } = useActivity();
  // Q6: a configuration's jobs name it only in their result; the ones started here are known by their IDs meanwhile
  const [startedFor, setStartedFor] = useState<Record<string, string[]>>({});
  const [list, setList] = useState<EvalConfiguration[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [editing, setEditing] = useState<null | { from?: EvalConfiguration }>(null);
  const [busy, setBusy] = useState("");
  const [archiving, setArchiving] = useState<EvalConfiguration | null>(null);
  const load = () => {
    api
      .configurations(useCase)
      .then((d) => {
        setList(d.configurations);
      })
      .catch(setError);
  };
  useEffect(() => {
    setEditing(null);
    setList(null);
    setError(null);
    load();
  }, [useCase]);
  const finished = jobs.filter((j) => j.config_id && j.done).length;
  const before = useRef(finished);
  useEffect(() => {
    if (finished !== before.current) {
      before.current = finished;
      load();
    }
  }, [finished]);
  const page = usePagination(list ?? [], [useCase]);
  const act = async (id: string, work: () => Promise<unknown>) => {
    setBusy(id);
    setError(null);
    try {
      await work();
    } catch (e) {
      setError(e);
    }
    setBusy("");
    refresh();
    load();
  };
  if (editing)
    return (
      <ConfigurationEditor
        useCase={useCase}
        from={editing.from}
        onCancel={() => setEditing(null)}
        onSaved={() => {
          setEditing(null);
          load();
        }}
      />
    );
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <div className="text-xs text-muted flex-1 min-w-[16rem]">Save a test setup once and run it again the same way.</div>
        {can("eval.run") && (
          <button onClick={() => setEditing({})} className={btn.primary}>
            <Plus size={14} /> Create configuration
          </button>
        )}
      </div>
      <ErrorNotice error={error} />
      {!list && !error && (
        <div className="text-sm text-muted">
          <Loader2 size={14} className="inline animate-spin mr-2" />
          Loading configurations…
        </div>
      )}
      {list?.length === 0 && <Empty>No configurations yet.</Empty>}
      {archiving && (
        <ConfirmDialog
          title={`Archive ${archiving.name}?`}
          subtitle="Evaluation configuration"
          action="Archive configuration"
          onClose={() => setArchiving(null)}
          onConfirm={() =>
            api.archiveConfiguration(useCase, archiving.config_id).then(() => {
              setArchiving(null);
              refresh();
              load();
            })
          }
        >
          <p>It cannot be run again, and it leaves this list. Archiving is final; to keep the setup, copy it first.</p>
          {archiving.runs.length > 0 && (
            <p>
              <b>Its evaluation runs stay, but no longer count as evidence for approving a prompt version.</b> A version waiting for
              approval then needs a new evaluation.
            </p>
          )}
        </ConfirmDialog>
      )}
      {page.visible.map((c) => {
        const running = jobs.filter((j) => !j.done && (j.config_id === c.config_id || startedFor[c.config_id]?.includes(j.job_id)));
        return (
          <Card key={c.config_id} className="p-3 space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-sm font-medium">{c.name}</span>
              <span className="text-xs text-muted flex-1">
                {fmt.when(c.created_at)} · <span className="font-mono">{c.config_id}</span>
              </span>
              {can("eval.run") && (
                <IconButton
                  icon={Copy}
                  label={`Copy ${c.name}`}
                  tip="Copy to a new configuration"
                  onClick={() => setEditing({ from: c })}
                />
              )}
              {c.can_archive && can("eval.run") && (
                <IconButton
                  icon={Archive}
                  danger
                  label={`Archive ${c.name}`}
                  tip="Archive"
                  onClick={() => setArchiving(c)}
                  disabled={!!busy}
                  blocked={running.length ? "An evaluation of it is running" : null}
                />
              )}
              {can("eval.run") && (
                <button
                  disabled={!!busy || running.length > 0}
                  onClick={() =>
                    act(c.config_id, () =>
                      api.runConfiguration(useCase, c.config_id).then((r) => {
                        r.jobs.forEach(started);
                        setStartedFor((s) => ({ ...s, [c.config_id]: r.jobs.map((j) => j.job_id) }));
                      }),
                    )
                  }
                  className={btn.primary}
                >
                  {busy === c.config_id ? <Busy /> : <Play size={14} />} Run evaluation
                </button>
              )}
            </div>
            <div className="text-xs text-muted space-y-0.5">
              <div>
                Prompt {short(c.prompt_name)}: {c.prompts.map(ref).join(", ")} · models {c.models.join(", ")}
              </div>
              <div>
                Dataset {datasetLabel(c.dataset_name)} {c.dataset_version} · judge {c.judge_model} · pass from{" "}
                {fmt.pct(c.scoring.pass_threshold)}
              </div>
              <div className="flex flex-wrap gap-1">
                {c.scorers.map((s) => (
                  <Badge key={key(s)}>
                    {s.name}
                    {s.version ? ` v${s.version}` : ""}
                  </Badge>
                ))}
              </div>
            </div>
            {running.map((j) => (
              <div key={j.job_id} className="text-xs">
                <Loader2 size={12} className="inline animate-spin mr-1.5" />v{j.version} with {j.model}: {j.phase}
              </div>
            ))}
            {c.runs.length > 0 && (
              <div className="border-t border-line pt-2 space-y-0.5">
                {c.runs.map((r) => (
                  <button
                    key={r.run_id}
                    disabled={!onOpenRun}
                    onClick={() => onOpenRun?.(r.run_id)}
                    className="w-full text-left text-xs flex items-center gap-2 enabled:hover:bg-sunken rounded px-1 py-0.5"
                  >
                    <Badge tone={verdictTone(r.verdict)}>{r.verdict}</Badge>
                    <span>{fmt.pct(r.combined_score)}</span>
                    <span className="text-muted">
                      v{r.prompt_version} with {r.model_key} · {r.cases} cases · {fmt.when(r.finished_at)}
                    </span>
                  </button>
                ))}
              </div>
            )}
          </Card>
        );
      })}
      {(list?.length ?? 0) > 0 && page.control}
    </div>
  );
}

function Choice({ checked, onChange, children }: { checked: boolean; onChange: () => void; children: ReactNode }) {
  return (
    <label className="flex items-center gap-2 text-sm cursor-pointer">
      <input type="checkbox" checked={checked} onChange={onChange} />
      <span>{children}</span>
    </label>
  );
}

const toggle = (list: string[], item: string) => (list.includes(item) ? list.filter((x) => x !== item) : [...list, item]);

function ConfigurationEditor({
  useCase,
  from,
  onCancel,
  onSaved,
}: {
  useCase: string;
  from?: EvalConfiguration;
  onCancel: () => void;
  onSaved: () => void;
}) {
  const [options, setOptions] = useState<ConfigurationOptions | null>(null);
  const [form, setForm] = useState<null | (Omit<NewConfiguration, "scorers"> & { scorers: string[] })>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => {
    api
      .configurationOptions(useCase)
      .then((o) => {
        setOptions(o);
        const offered = o.scorers.map(key),
          prompt = o.prompts.find((p) => p.name === from?.prompt_name) ?? o.prompts[0];
        const dataset = o.datasets.find((d) => d.name === from?.dataset_name) ?? o.datasets[0];
        const scoring = from?.scoring ?? o.scoring;
        setForm({
          name: from ? `${from.name} (copy)` : "",
          prompt_name: prompt?.name ?? "",
          prompts: from ? from.prompts.filter((p) => REF[p] || prompt?.versions.includes(p)) : prompt ? ["latest"] : [],
          models: from ? from.models.filter((m) => o.models.includes(m)) : [],
          dataset_name: dataset?.name ?? "",
          dataset_version: dataset?.versions[0]?.version ?? "",
          scorers: from ? from.scorers.map(key).filter((k) => offered.includes(k)) : offered,
          ...scoring,
        });
      })
      .catch(setError);
  }, [useCase]);
  if (!options || !form)
    return (
      <div className="space-y-3">
        <ErrorNotice error={error} />
        {error ? (
          <button onClick={onCancel} className={btn.secondary}>
            Cancel
          </button>
        ) : (
          <div className="text-sm text-muted">
            <Loader2 size={14} className="inline animate-spin mr-2" />
            Loading…
          </div>
        )}
      </div>
    );
  const set = (changes: Partial<typeof form>) => setForm({ ...form, ...changes });
  const prompt = options.prompts.find((p) => p.name === form.prompt_name);
  const dataset = options.datasets.find((d) => d.name === form.dataset_name);
  const runs = form.prompts.length * form.models.length;
  const missing = !options.prompts.length
    ? "This use case has no prompt yet. Create one first."
    : !options.datasets.length
      ? "This use case has no saved golden dataset version yet."
      : null;
  const save = async () => {
    setBusy(true);
    setError(null);
    try {
      await api.saveConfiguration(useCase, {
        ...form,
        scorers: options.scorers.filter((s) => form.scorers.includes(key(s))).map(({ source, kind, name }) => ({ source, kind, name })),
      });
      onSaved();
    } catch (e) {
      setError(e);
      setBusy(false);
    }
  };
  const percent = (label: string, name: "rubric_weight" | "judge_weight" | "pass_threshold") => (
    <label className="block">
      <span className="text-xs text-muted">{label}</span>
      <input
        type="number"
        min={0}
        max={100}
        step={5}
        value={Math.round(form[name] * 100)}
        onChange={(e) => set({ [name]: Number(e.target.value) / 100 })}
        className={field}
      />
    </label>
  );
  return (
    <div className="space-y-4">
      <div className="text-sm font-medium">{from ? `Copy of ${from.name}` : "New configuration"}</div>
      {missing && <div className="rounded-lg bg-sunken px-3 py-2 text-sm">{missing}</div>}
      <label className="block">
        <span className="text-xs text-muted">Name</span>
        <input
          value={form.name}
          maxLength={80}
          onChange={(e) => set({ name: e.target.value })}
          placeholder="Release check"
          className={field}
        />
      </label>
      <div className="grid sm:grid-cols-2 gap-4">
        <div className="space-y-1.5">
          <label className="block">
            <span className="text-xs text-muted">Prompt</span>
            <select value={form.prompt_name} onChange={(e) => set({ prompt_name: e.target.value, prompts: ["latest"] })} className={field}>
              {options.prompts.map((p) => (
                <option key={p.name} value={p.name}>
                  {short(p.name)}
                </option>
              ))}
            </select>
          </label>
          <div className="max-h-40 overflow-y-auto space-y-1">
            {["latest", "@champion", ...(prompt?.versions ?? [])].map((p) => (
              <Choice key={p} checked={form.prompts.includes(p)} onChange={() => set({ prompts: toggle(form.prompts, p) })}>
                {ref(p)}
                {p === "latest" && <span className="text-xs text-muted"> at the time of the run</span>}
              </Choice>
            ))}
          </div>
        </div>
        <div className="space-y-1.5">
          <div className="text-xs text-muted">Models</div>
          <div className="max-h-52 overflow-y-auto space-y-1">
            {options.models.map((m) => (
              <Choice key={m} checked={form.models.includes(m)} onChange={() => set({ models: toggle(form.models, m) })}>
                {m}
              </Choice>
            ))}
          </div>
        </div>
        <label className="block">
          <span className="text-xs text-muted">Golden dataset</span>
          <select
            value={form.dataset_name}
            onChange={(e) =>
              set({
                dataset_name: e.target.value,
                dataset_version: options.datasets.find((d) => d.name === e.target.value)?.versions[0]?.version ?? "",
              })
            }
            className={field}
          >
            {options.datasets.map((d) => (
              <option key={d.name} value={d.name}>
                {d.label}
              </option>
            ))}
          </select>
        </label>
        <label className="block">
          <span className="text-xs text-muted">Golden dataset version</span>
          <select value={form.dataset_version} onChange={(e) => set({ dataset_version: e.target.value })} className={field}>
            {(dataset?.versions ?? []).map((v) => (
              <option key={v.version} value={v.version}>
                {v.version} · {v.records ?? "?"} cases
              </option>
            ))}
          </select>
        </label>
      </div>
      <div className="space-y-1.5">
        <div className="text-xs text-muted">Prompt scorers. Always included: {options.always.join(", ")}.</div>
        <div className="grid sm:grid-cols-2 gap-1">
          {options.scorers.map((s) => (
            <Choice key={key(s)} checked={form.scorers.includes(key(s))} onChange={() => set({ scorers: toggle(form.scorers, key(s)) })}>
              <span className="font-mono text-xs">{s.name}</span> <Badge>{s.kind === "judge" ? "LLM judge" : "rubric"}</Badge>{" "}
              {s.source === "custom" && <Badge tone="accent">v{s.version}</Badge>}
            </Choice>
          ))}
        </div>
        {options.scorers.length === 0 && (
          <div className="text-sm text-muted">No approved prompt scorers yet. Create and approve one under Prompt Scorers.</div>
        )}
      </div>
      <div className="grid sm:grid-cols-3 gap-4">
        {percent("Rubric weight (%)", "rubric_weight")}
        {percent("Judge weight (%)", "judge_weight")}
        {percent(`Pass threshold (%), at least ${Math.round(options.min_threshold * 100)}`, "pass_threshold")}
      </div>
      <ErrorNotice error={error} compact />
      <div className="flex items-center gap-2 justify-end">
        <div className="text-xs text-muted flex-1">
          {runs} run{runs === 1 ? "" : "s"} each time (versions × models, at most {options.max_runs}). Judge: {options.judge_model}.
        </div>
        <button onClick={onCancel} className={btn.secondary}>
          Cancel
        </button>
        <button onClick={save} disabled={busy || !!missing} className={btn.primary}>
          {busy && <Busy />} Save configuration
        </button>
      </div>
    </div>
  );
}
