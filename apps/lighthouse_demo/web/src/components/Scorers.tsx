// Scorers of a use case (US4, ADR-030): the built-in gates, and custom scorers written as small YAML files
// (one rubric criterion or one LLM judge). Save makes the next draft version; the check runs the scorer on
// the examples in its file; a person approves. Also the forms that create and describe a use case.
import { RowButton } from "./a11y";
import { head } from "./a11y";
import { useEffect, useState } from "react";
import { Archive, ArrowLeft, Check, FlaskConical, Loader2, Pencil, Plus, Sparkles, X } from "lucide-react";
import {
  api,
  Experiment,
  fmt,
  noticeOf,
  ScorerCheckResult,
  ScorerListing,
  ScorerTrial,
  ScorerVersion,
  UseCaseSettings as Settings,
} from "../api";
import { useAccess } from "./Access";
import { RunningInBackground, useJob } from "./Activity";
import { ConfirmDialog } from "./Confirm";
import { TrialResult } from "./Guidance";
import { Card } from "./Page";
import { ScorerStudio } from "./ScorerStudio";
import { Badge, btn, CodeBlock, Empty, ErrorNotice, IconButton, OpenButton, usePagination } from "./ui";

const KIND: Record<string, string> = { rubric: "rubric criterion", judge: "LLM judge" };
const tone = (status: string) => (status === "approved" ? "ok" : status === "rejected" ? "bad" : status === "retired" ? "muted" : "warn");
const field = "mt-1 w-full rounded-lg border border-line bg-bg px-3 py-1.5 text-sm";
const Busy = () => <Loader2 size={14} className="animate-spin" />;
type View =
  | { at: "list" }
  | { at: "scorer"; name: string }
  | { at: "edit"; content: string; name?: string }
  | { at: "studio"; content?: string; name?: string };

// ``start``: what a link opens: ["~new"] the studio, [scorer] its page, [scorer, "change"] the studio with its newest version
export function ScorersPanel({ useCase, onChanged, start = [] }: { useCase: string; onChanged?: () => void; start?: string[] }) {
  const { canOwn } = useAccess();
  const [data, setData] = useState<ScorerListing | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [starters, setStarters] = useState<Record<string, string>>({});
  const [view, setView] = useState<View>({ at: "list" });
  const load = () => {
    api
      .scorers(useCase)
      .then((d) => {
        setData(d);
        setError(null);
      })
      .catch(setError);
  };
  const [first, second] = start;
  useEffect(() => {
    let current = true;
    if (first === "~new") setView({ at: "studio" });
    else if (first && second === "change") {
      setView({ at: "scorer", name: first });
      api
        .scorerVersions(useCase, first)
        .then((d) => api.scorerContent(useCase, first, d.versions[0].version))
        .then((d) => {
          if (current) setView({ at: "studio", content: d.content, name: first });
        })
        .catch((e) => {
          if (current) setError(e);
        });
    } else setView(first ? { at: "scorer", name: first } : { at: "list" });
    return () => {
      current = false;
    };
  }, [useCase, first, second]);
  useEffect(() => {
    load();
    api
      .scorerFormat()
      .then((f) => setStarters(f.starters))
      .catch(() => undefined);
  }, [useCase]);
  const page = usePagination(data?.custom ?? [], [useCase]);
  if (view.at === "edit")
    return (
      <ScorerEditor
        useCase={useCase}
        initial={view.content}
        name={view.name}
        onCancel={() => setView(view.name ? { at: "scorer", name: view.name } : { at: "list" })}
        onSaved={(name) => {
          load();
          setView({ at: "scorer", name });
        }}
      />
    );
  if (view.at === "studio")
    return (
      <ScorerStudio
        useCase={useCase}
        initial={view.content}
        name={view.name}
        onCancel={() => setView(view.name ? { at: "scorer", name: view.name } : { at: "list" })}
        onSaved={(name) => {
          load();
          setView({ at: "scorer", name });
        }}
      />
    );
  if (view.at === "scorer")
    return (
      <ScorerDetail
        useCase={useCase}
        name={view.name}
        canEdit={!!data?.custom.find((c) => c.name === view.name)?.can_edit}
        onBack={() => {
          load();
          onChanged?.();
          setView({ at: "list" });
        }}
        onEdit={(content) => setView({ at: "edit", content, name: view.name })}
        onStudio={canOwn("studio.use") ? (content) => setView({ at: "studio", content, name: view.name }) : undefined}
      />
    );
  return (
    <div className="space-y-4">
      <ErrorNotice error={error} />
      {!data && !error && (
        <div className="text-sm text-muted">
          <Loader2 size={14} className="inline animate-spin mr-2" />
          Loading prompt scorers…
        </div>
      )}
      {data && (
        <>
          <div className="flex flex-wrap items-center gap-2">
            <div className="text-xs text-muted flex-1 min-w-[16rem]">Your own checks. A person approves each one before it counts.</div>
            {canOwn("scorer.create") && (
              <>
                {canOwn("studio.use") && (
                  <button onClick={() => setView({ at: "studio" })} className={btn.primary}>
                    <Sparkles size={14} /> Draft with the studio
                  </button>
                )}
                <button
                  disabled={!starters.rubric}
                  onClick={() => setView({ at: "edit", content: starters.rubric })}
                  className={btn.secondary}
                >
                  <Plus size={14} /> Create rubric criterion
                </button>
                <button
                  disabled={!starters.judge}
                  onClick={() => setView({ at: "edit", content: starters.judge })}
                  className={btn.secondary}
                >
                  <Plus size={14} /> Create LLM judge
                </button>
              </>
            )}
          </div>
          <Card className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="text-xs text-muted">
                <tr>
                  {["Prompt scorer", "Kind", "Latest version", "Approved version", "Actions"].map((h) => (
                    <th key={h} className="text-left font-medium px-3 py-2 whitespace-nowrap">
                      {head(h)}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {page.visible.map((s) => (
                  <tr
                    key={s.name}
                    onClick={() => setView({ at: "scorer", name: s.name })}
                    className="border-t border-line hover:bg-sunken cursor-pointer"
                  >
                    <td className="px-3 py-2 font-mono text-xs">
                      <RowButton>{s.name}</RowButton>
                    </td>
                    <td className="px-3 py-2">{KIND[s.kind]}</td>
                    <td className="px-3 py-2 whitespace-nowrap">
                      v{s.latest_version} <Badge tone={tone(s.latest_status)}>{s.latest_status}</Badge>
                    </td>
                    <td className="px-3 py-2">
                      {s.approved_version ? `v${s.approved_version}` : <span className="text-xs text-muted">none</span>}
                    </td>
                    <td className="px-3 py-1.5">
                      <OpenButton name={s.name} onClick={() => setView({ at: "scorer", name: s.name })} />
                    </td>
                  </tr>
                ))}
                {data.custom.length === 0 && (
                  <tr>
                    <td colSpan={5}>
                      <Empty>
                        No prompt scorers of your own yet.
                        {canOwn("scorer.create") ? " Say what to check in the studio, or start from a simple example." : ""}
                      </Empty>
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
            {page.control}
          </Card>
          <div className="rounded-lg border border-line p-3">
            <div className="text-xs font-medium mb-1.5">Built-in rules · always on</div>
            {data.settings === null ? (
              <div className="text-xs text-muted">The built-in gates are on the Overview tab.</div>
            ) : (
              <ul className="space-y-1">
                {data.builtin.map((g) => (
                  <li key={g.name}>
                    <span className="font-mono text-xs">{g.name}</span>
                    <div className="text-xs text-muted">
                      {g.description}
                      {g.fields ? ` (${g.fields.join(", ")})` : ""}
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </>
      )}
    </div>
  );
}

function ScorerEditor({
  useCase,
  initial,
  name,
  onCancel,
  onSaved,
}: {
  useCase: string;
  initial: string;
  name?: string;
  onCancel: () => void;
  onSaved: (name: string) => void;
}) {
  const [content, setContent] = useState(initial);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [problems, setProblems] = useState<string[]>([]);
  const [error, setError] = useState<unknown>(null);
  const save = async () => {
    setBusy(true);
    setError(null);
    setProblems([]);
    try {
      const checked = await api.validateScorer(content);
      if (!checked.valid) setProblems(checked.errors);
      else if (name && checked.name !== name)
        setProblems([`name: must stay ${name}; a new name makes a new prompt scorer, use a create button for that`]);
      else {
        onSaved((await api.saveScorer(useCase, content, note)).name);
        return;
      }
    } catch (e) {
      setError(e);
    }
    setBusy(false);
  };
  return (
    <div className="space-y-3">
      <div className="text-sm font-medium">{name ? `New version of ${name}` : "New prompt scorer"}</div>
      <textarea
        value={content}
        onChange={(e) => setContent(e.target.value)}
        rows={20}
        spellCheck={false}
        aria-label="Prompt scorer file"
        className="w-full rounded-lg border border-line bg-bg p-3 font-mono text-xs"
      />
      {problems.length > 0 && (
        <div role="alert" className="rounded-lg bg-bad/10 text-bad px-3 py-2 text-sm">
          Please correct:
          <ul className="list-disc ml-5">
            {problems.map((p) => (
              <li key={p}>{p}</li>
            ))}
          </ul>
        </div>
      )}
      <ErrorNotice error={error} compact />
      <label className="block">
        <span className="text-xs text-muted">Change note (optional)</span>
        <input value={note} maxLength={500} onChange={(e) => setNote(e.target.value)} className={field} />
      </label>
      <div className="flex items-center gap-2 justify-end">
        <div className="text-xs text-muted flex-1">Use invented examples only. Saving makes a draft.</div>
        <button onClick={onCancel} className={btn.secondary}>
          Cancel
        </button>
        <button onClick={save} disabled={busy || (!!name && content === initial)} className={btn.primary}>
          {busy && <Busy />} Save draft
        </button>
      </div>
    </div>
  );
}

function ScorerDetail({
  useCase,
  name,
  canEdit,
  onBack,
  onEdit,
  onStudio,
}: {
  useCase: string;
  name: string;
  canEdit: boolean;
  onBack: () => void;
  onEdit: (content: string) => void;
  onStudio?: (content: string) => void;
}) {
  const { can } = useAccess();
  const [versions, setVersions] = useState<ScorerVersion[] | null>(null);
  const [number, setNumber] = useState<number | null>(null);
  const [content, setContent] = useState<string | null>(null);
  const [results, setResults] = useState<ScorerCheckResult[] | null>(null);
  const [trial, setTrial] = useState<ScorerTrial | null>(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState("");
  const [error, setError] = useState<unknown>(null);
  const [mirror, setMirror] = useState<string | null>(null);
  const [jobId, setJobId] = useState<string | null>(null); // the check or trial running in the background (Q8)
  const { job } = useJob(busy === "check" ? jobId : null);
  const load = () =>
    api
      .scorerVersions(useCase, name)
      .then((d) => {
        setVersions(d.versions);
        setNumber((n) => n ?? d.versions[0].version);
      })
      .catch(setError);
  useEffect(() => {
    load();
  }, [useCase, name]);
  useEffect(() => {
    if (number == null) return;
    let current = true;
    setContent(null);
    setResults(null);
    setTrial(null);
    setNote("");
    setError(null);
    setMirror(null);
    api
      .scorerContent(useCase, name, number)
      .then((d) => {
        if (current) setContent(d.content);
      })
      .catch((e) => {
        if (current) setError(e);
      });
    return () => {
      current = false;
    };
  }, [number]);
  const v = versions?.find((x) => x.version === number);
  const run = async (what: string, work: () => Promise<void>) => {
    setBusy(what);
    setError(null);
    try {
      await work();
    } catch (e) {
      setError(e);
    }
    await load();
    setBusy("");
  };
  const check = () =>
    run("check", async () => {
      setResults(null);
      setTrial(null);
      setResults((await api.checkScorer(useCase, name, number!, setJobId)).results);
      setTrial(await api.tryScorer(useCase, content!, setJobId));
    });
  const [retiring, setRetiring] = useState(false);
  const decide = (decision: string) =>
    run(decision, async () => {
      const done = await api.decideScorer(useCase, name, number!, decision, note.trim());
      setNote("");
      setMirror(
        done.mlflow?.status === "done"
          ? `Also registered in MLflow as ${done.mlflow.name}.`
          : done.mlflow && v?.check_model
            ? `Not registered in MLflow: ${done.mlflow.detail}.`
            : null,
      );
    });
  const ready = note.trim().length >= 5 && !busy;
  return (
    <div className="space-y-3">
      <button onClick={onBack} className={btn.back}>
        <ArrowLeft size={15} /> All prompt scorers
      </button>
      <RunningInBackground job={job && job.job_id === jobId ? job : null} />
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-mono text-sm font-medium">{name}</span>
        {versions && (
          <select
            value={number ?? ""}
            onChange={(e) => setNumber(Number(e.target.value))}
            aria-label="Version"
            className="rounded-lg border border-line bg-bg px-2 py-1.5 text-sm"
          >
            {versions.map((x, i) => (
              <option key={x.version} value={x.version}>
                version {x.version}
                {i === 0 ? " (latest)" : ""} · {x.status}
              </option>
            ))}
          </select>
        )}
        {v && <Badge tone={tone(v.status)}>{v.status}</Badge>}
        {v?.ai_drafted && v.status === "draft" && <Badge tone="accent">AI-drafted</Badge>}
        <div className="flex-1" />
        {canEdit && content && onStudio && (
          <button onClick={() => onStudio(content)} className={btn.secondary}>
            <Sparkles size={14} /> Change with the studio
          </button>
        )}
        {canEdit && content && (
          <IconButton icon={Pencil} label="Edit" tip="Edit: saving makes a new version" onClick={() => onEdit(content)} />
        )}
        {v?.status === "approved" && v.can_reject && (
          <IconButton icon={Archive} danger label={`Retire version ${v.version}`} onClick={() => setRetiring(true)} disabled={!!busy} />
        )}
      </div>
      {!versions && !error && (
        <div className="text-sm text-muted">
          <Loader2 size={14} className="inline animate-spin mr-2" />
          Loading…
        </div>
      )}
      <ErrorNotice error={error} />
      {content != null && <CodeBlock code={content} />}
      {v && (
        <div className="rounded-lg border border-line p-3 text-sm space-y-2">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-medium">Check</span>
            {v.check_status ? (
              <Badge tone={v.check_status === "passed" ? "ok" : "bad"}>{v.check_status}</Badge>
            ) : (
              <Badge>not checked</Badge>
            )}
            <span className="text-xs text-muted flex-1">
              {v.check_status
                ? `${v.check_summary} · ${v.check_model ? `${v.check_model} · ` : ""}${fmt.when(v.checked_at)}`
                : "Runs the prompt scorer on its own examples and on the correct answers of your golden dataset."}
            </span>
            {v.status === "draft" && can("eval.run") && (
              <button onClick={check} disabled={!!busy || content == null} className={btn.secondary}>
                {busy === "check" ? <Busy /> : <FlaskConical size={14} />} Run check
              </button>
            )}
          </div>
          {busy === "check" && <div className="text-xs text-muted">A judge can take up to a minute when its model has to load first.</div>}
          {results?.map((r) => (
            <div key={r.example} className="text-xs flex gap-2">
              {r.correct ? <Check size={14} className="text-ok shrink-0" /> : <X size={14} className="text-bad shrink-0" />}
              <span>
                Example {r.example}: should {r.expected}, {r.correct ? "and did" : `but the scorer says ${r.actual}`}.{" "}
                <span className="text-muted">{r.rationale}</span>
              </span>
            </div>
          ))}
          {trial && <TrialResult trial={trial} />}
        </div>
      )}
      {mirror && <div className="text-xs text-muted">{mirror}</div>}
      {v && v.status !== "draft" && v.decided_at && (
        <div className="text-xs text-muted">
          {v.status} {fmt.when(v.decided_at)}
          {v.self_approved ? " by its author (self-approved)" : ""}: {v.decision_note}
        </div>
      )}
      {retiring && v && (
        <ConfirmDialog
          title={`Retire ${name} version ${v.version}?`}
          subtitle={useCase}
          action="Retire version"
          check={() => api.scorerImpact(useCase, name, v.version)}
          reason={{ label: "Reason (at least 5 characters)", min: 5, max: 1000 }}
          onClose={() => setRetiring(false)}
          onConfirm={(why) =>
            api.decideScorer(useCase, name, v.version, "retired", why).then(async () => {
              setRetiring(false);
              await load();
            })
          }
        >
          <p>This version is no longer offered for new evaluations. Retiring is final; other versions stay as they are.</p>
          <p className="text-muted">Nothing is deleted: the evaluation runs that used it stay as history.</p>
        </ConfirmDialog>
      )}
      {v && v.status === "draft" && (v.can_approve || v.can_reject) && (
        <div className="rounded-lg border border-line p-3 space-y-2">
          <label className="block">
            <span className="text-xs text-muted">Reason for the decision (at least 5 characters)</span>
            <input value={note} maxLength={1000} onChange={(e) => setNote(e.target.value)} className={field} />
          </label>
          <div className="flex flex-wrap items-center gap-2 justify-end">
            {v.status === "draft" && v.check_status !== "passed" && (
              <span className="text-xs text-muted flex-1">Approving needs a passed check.</span>
            )}
            {v.status === "draft" && v.can_reject && (
              <button onClick={() => decide("rejected")} disabled={!ready} className={btn.reject}>
                {busy === "rejected" && <Busy />} Reject
              </button>
            )}
            {v.status === "draft" && v.can_approve && (
              <button onClick={() => decide("approved")} disabled={!ready || v.check_status !== "passed"} className={btn.approve}>
                {busy === "approved" && <Busy />} Approve{v.own ? " (self-approval)" : ""}
              </button>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

const list = (text: string) =>
  text
    .split(",")
    .map((x) => x.trim())
    .filter(Boolean);
type Form = { variables: string; output: string; decision: string; meanings: Record<string, string> };
const EMPTY: Form = { variables: "", output: "", decision: "", meanings: {} };
const settingsOf = (f: Form): Settings => {
  const output = list(f.output);
  return {
    variables: list(f.variables),
    output_fields: output,
    decision_field: output.includes(f.decision) ? f.decision : null,
    field_meanings: Object.fromEntries(output.flatMap((o) => (f.meanings[o]?.trim() ? [[o, f.meanings[o].trim()]] : []))),
  };
};

function SettingsFields({ value, onChange }: { value: Form; onChange: (v: Form) => void }) {
  const output = Array.from(new Set(list(value.output)));
  return (
    <>
      <label className="block">
        <span className="text-xs text-muted">What goes in: the inputs of each request, separated by commas</span>
        <input
          value={value.variables}
          onChange={(e) => onChange({ ...value, variables: e.target.value })}
          placeholder="member_message, plan_type"
          className={field}
        />
      </label>
      <label className="block">
        <span className="text-xs text-muted">What comes out: the fields every answer must have, separated by commas</span>
        <input
          value={value.output}
          onChange={(e) => onChange({ ...value, output: e.target.value })}
          placeholder="summary, missing_information"
          className={field}
        />
      </label>
      {output.length > 0 && (
        <div className="rounded-lg bg-sunken p-3 space-y-2">
          <div className="text-xs text-muted">What belongs in each field? The starter prompt and the studio use your words.</div>
          {output.map((o) => (
            <label key={o} className="grid sm:grid-cols-[10rem_minmax(0,1fr)] gap-2 items-center">
              <span className="font-mono text-xs truncate" title={o}>
                {o}
              </span>
              <input
                value={value.meanings[o] ?? ""}
                maxLength={300}
                onChange={(e) => onChange({ ...value, meanings: { ...value.meanings, [o]: e.target.value } })}
                placeholder={o === value.decision ? 'always "Not determined"' : "for example: two sentences on what the member asks"}
                className={`${field} !mt-0`}
              />
            </label>
          ))}
        </div>
      )}
      <label className="block">
        <span className="text-xs text-muted">Does one of them announce a decision a person makes, such as an approval or an amount?</span>
        <select
          value={output.includes(value.decision) ? value.decision : ""}
          onChange={(e) => onChange({ ...value, decision: e.target.value })}
          className={field}
        >
          <option value="">No, none of them</option>
          {output.map((o) => (
            <option key={o} value={o}>
              Yes: {o}
            </option>
          ))}
        </select>
        {output.includes(value.decision) && (
          <span className="block text-xs text-warn mt-1">
            Every answer must then say “Not determined” in {value.decision}. Anything else there fails the test.
          </span>
        )}
      </label>
    </>
  );
}

export function UseCaseSettings({ useCase, settings, onSaved }: { useCase: string; settings: Settings; onSaved: () => void }) {
  const { canOwn } = useAccess();
  const before: Form = {
    variables: settings.variables.join(", "),
    output: settings.output_fields.join(", "),
    decision: settings.decision_field ?? "",
    meanings: settings.field_meanings ?? {},
  };
  const [form, setForm] = useState<Form>(before);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const save = async () => {
    setBusy(true);
    setError(null);
    try {
      await api.useCaseSettings(useCase, settingsOf(form));
      onSaved();
    } catch (e) {
      setError(e);
    }
    setBusy(false);
  };
  const allowed = canOwn("usecase.edit"),
    changed = JSON.stringify(settingsOf(form)) !== JSON.stringify(settingsOf(before));
  return (
    <Card className="p-5 space-y-4">
      <fieldset disabled={!allowed} className="space-y-4">
        <SettingsFields value={form} onChange={setForm} />
      </fieldset>
      <ErrorNotice error={error} compact />
      {allowed && (
        <div className="flex justify-end">
          <button onClick={save} disabled={busy || !changed} className={btn.primary}>
            {busy && <Busy />} Save changes
          </button>
        </div>
      )}
    </Card>
  );
}

const slug = (text: string) =>
  text
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^[^a-z]+|_+$/g, "")
    .slice(0, 60);

/** The first step of a new use case. The name comes from the title until someone writes another one. */
export function CreateUseCase({ onCancel, onDone }: { onCancel: () => void; onDone: (made: Experiment) => void }) {
  const [label, setLabel] = useState("");
  const [own, setOwn] = useState<string | null>(null);
  const [form, setForm] = useState<Form>(EMPTY);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const name = own ?? slug(label);
  const valid = /^[a-z][a-z0-9_]{2,59}$/.test(name);
  const save = async () => {
    setBusy(true);
    setError(null);
    try {
      onDone(await api.createUseCase({ name, label: label.trim(), ...settingsOf(form) }));
    } catch (e) {
      setError(noticeOf(e) ? e : "The use case could not be created.");
      setBusy(false);
    }
  };
  return (
    <Card className="p-5 space-y-4">
      <label className="block">
        <span className="text-xs text-muted">What is it called?</span>
        <input
          value={label}
          maxLength={100}
          autoFocus
          onChange={(e) => setLabel(e.target.value)}
          placeholder="Dental letters"
          className={field}
        />
      </label>
      <label className="block">
        <span className="text-xs text-muted">Name in the system: lower-case letters, digits and underscores; cannot be changed later</span>
        <input
          value={name}
          maxLength={60}
          onChange={(e) => setOwn(e.target.value)}
          placeholder="dental_letters"
          className={`${field} font-mono`}
        />
      </label>
      {name && !valid && <div className="text-xs text-bad">At least 3 characters, starting with a letter.</div>}
      <SettingsFields value={form} onChange={setForm} />
      <ErrorNotice error={error} compact />
      <div className="flex justify-end gap-2">
        <button onClick={onCancel} className={btn.secondary}>
          Cancel
        </button>
        <button onClick={save} disabled={!valid || busy} className={btn.primary}>
          {busy && <Busy />} Create use case
        </button>
      </div>
    </Card>
  );
}
