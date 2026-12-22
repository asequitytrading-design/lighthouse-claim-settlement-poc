// The studio for scorers (US9, ADR-030): the developer says in a chat what to check, the draft is beside it.
// Every part of the draft can be edited or removed; "Use this draft" in the chat goes back to an earlier one.
// Nothing is stored before "Save draft"; a saved draft is then checked and approved by a person like any scorer.
import { ReactNode, useEffect, useRef, useState } from "react";
import { ArrowLeft, Check, Loader2, Pencil, Send, Sparkles, Trash2, X } from "lucide-react";
import { api, ScorerFields, ScorerTrial, StudioInfo } from "../api";
import { RunningInBackground, useJob } from "./Activity";
import { TrialResult } from "./Guidance";
import { Badge, btn, ErrorNotice, IconButton } from "./ui";

const field = "w-full rounded-lg border border-line bg-bg px-3 py-1.5 text-sm";
const KIND: Record<string, string> = { rubric: "Rubric criterion", judge: "LLM judge" };
const WHAT: Record<string, string> = {
  regex_absent: "must not contain the pattern",
  regex_present: "must contain the pattern",
  field_equals: "must have exactly this value",
  field_type: "must be of this kind",
  required_fields: "must all be there",
  expected_fields: "Fields must match the expected answer of each record",
  no_input_identifier_echo: "The output must not repeat ID numbers of the input",
};
const shown = (v: any) => (typeof v === "string" ? v : JSON.stringify(v));
const valueOf = (text: string) => {
  try {
    return JSON.parse(text);
  } catch {
    return text;
  }
};
type Draft = { content: string; fields: ScorerFields };
type Turn = { from: "you" | "studio"; text: string; notes?: string[]; draft?: Draft };

/** One part of the draft: shown as text, edited in place, removed where the scorer can do without it. */
function Part({
  label,
  value,
  multiline,
  mono,
  onSave,
  onRemove,
  children,
}: {
  label: ReactNode;
  value: string;
  multiline?: boolean;
  mono?: boolean;
  onSave?: (text: string) => void;
  onRemove?: () => void;
  children?: ReactNode;
}) {
  const [text, setText] = useState<string | null>(null);
  const done = () => {
    if (text !== null && text.trim() && text !== value) onSave!(text);
    setText(null);
  };
  return (
    <div
      className="rounded-lg border border-line px-3 py-2"
      onKeyDown={(e) => {
        if (e.key === "Escape" && text !== null) {
          e.stopPropagation();
          setText(null);
        }
      }}
    >
      <div className="flex items-center gap-1 min-h-6">
        <div className="text-xs text-muted flex-1">{label}</div>
        {text === null ? (
          <>
            {onSave && <IconButton icon={Pencil} label="Edit" onClick={() => setText(value)} />}
            {onRemove && <IconButton icon={Trash2} danger label="Remove" onClick={onRemove} />}
          </>
        ) : (
          <>
            <button onClick={done} title="Apply" aria-label="Apply" className="p-1 text-ok">
              <Check size={14} />
            </button>
            <button onClick={() => setText(null)} title="Cancel" aria-label="Cancel" className="p-1 text-muted hover:text-ink">
              <X size={14} />
            </button>
          </>
        )}
      </div>
      {text === null ? (
        (children ?? <div className={`text-sm whitespace-pre-wrap break-words ${mono ? "font-mono !text-xs" : ""}`}>{value}</div>)
      ) : multiline ? (
        <textarea
          autoFocus
          value={text}
          onChange={(e) => setText(e.target.value)}
          rows={4}
          className={`${field} ${mono ? "font-mono text-xs" : ""}`}
        />
      ) : (
        <input
          autoFocus
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") done();
          }}
          className={`${field} ${mono ? "font-mono text-xs" : ""}`}
        />
      )}
    </div>
  );
}

function DraftParts({ fields, fixedName, onChange }: { fields: ScorerFields; fixedName: boolean; onChange: (next: ScorerFields) => void }) {
  const set = (part: Partial<ScorerFields>) => onChange({ ...fields, ...part });
  const { criterion, judge, examples } = fields;
  const swap = <T,>(items: T[], i: number, item?: T) => items.flatMap((x, n) => (n !== i ? [x] : item === undefined ? [] : [item]));
  return (
    <div className="space-y-2">
      <div className="grid sm:grid-cols-[minmax(0,1fr)_7rem] gap-2">
        <Part
          label={fixedName ? "Name (stays the same for a new version)" : "Name"}
          value={fields.name}
          mono
          onSave={fixedName ? undefined : (t) => set({ name: t.trim() })}
        />
        <Part label="Weight" value={String(fields.weight ?? 1)} onSave={(t) => set({ weight: Number(t) || (t as any) })} />
      </div>
      <Part label="What a pass means" value={fields.description ?? ""} multiline onSave={(t) => set({ description: t.trim() })} />
      {criterion && (
        <div className="rounded-lg bg-sunken p-2 space-y-2">
          <div className="text-xs px-1">
            <span className="font-medium">Rule: </span>
            {criterion.field ? (
              <>
                <span className="font-mono">{criterion.field}</span>{" "}
              </>
            ) : criterion.fields ? (
              "these fields "
            ) : (
              ""
            )}
            {WHAT[criterion.type] ?? criterion.type}
          </div>
          {Object.entries(criterion)
            .filter(([k]) => k !== "type")
            .map(([k, v]) => (
              <div key={k} className="bg-panel rounded-lg">
                <Part
                  label={k}
                  value={shown(v)}
                  mono
                  onSave={(t) => set({ criterion: { ...criterion, [k]: typeof v === "string" ? t : valueOf(t) } })}
                />
              </div>
            ))}
        </div>
      )}
      {judge?.guidelines && (
        <div className="rounded-lg bg-sunken p-2 space-y-2">
          <div className="text-xs px-1">
            <span className="font-medium">Guidelines: </span>the judge says for each whether the output meets it
          </div>
          {judge.guidelines.map((g, i) => (
            <div key={`${i}-${g}`} className="bg-panel rounded-lg">
              <Part
                label={`Guideline ${i + 1}`}
                value={g}
                multiline
                onSave={(t) => set({ judge: { ...judge, guidelines: swap(judge.guidelines!, i, t.trim()) } })}
                onRemove={
                  judge.guidelines!.length > 1 ? () => set({ judge: { ...judge, guidelines: swap(judge.guidelines!, i) } }) : undefined
                }
              />
            </div>
          ))}
        </div>
      )}
      {judge?.instructions && (
        <Part
          label="Instructions for the judge"
          value={judge.instructions}
          multiline
          onSave={(t) => set({ judge: { ...judge, instructions: t } })}
        />
      )}
      <div className="rounded-lg bg-sunken p-2 space-y-2">
        <div className="text-xs px-1">
          <span className="font-medium">Examples: </span>the check runs the prompt scorer on them before it can be approved
        </div>
        {examples.map((e, i) => {
          const last = examples.filter((x) => x.expected === e.expected).length === 1;
          return (
            <div key={`${i}-${shown(e.outputs)}`} className="bg-panel rounded-lg">
              <Part
                mono
                multiline
                value={JSON.stringify(e.outputs, null, 2)}
                label={
                  <span className="inline-flex items-center gap-1.5">
                    Example {i + 1} <Badge tone={e.expected === "pass" ? "ok" : "bad"}>must {e.expected}</Badge>
                  </span>
                }
                onSave={(t) => set({ examples: swap(examples, i, { ...e, outputs: valueOf(t) }) })}
                onRemove={last ? undefined : () => set({ examples: swap(examples, i) })}
              >
                <div className="text-sm space-y-0.5">
                  {e.outputs && typeof e.outputs === "object"
                    ? Object.entries(e.outputs).map(([k, v]) => (
                        <div key={k} className="break-words">
                          <span className="font-mono text-xs text-muted">{k}: </span>
                          {shown(v)}
                        </div>
                      ))
                    : shown(e.outputs)}
                </div>
              </Part>
            </div>
          );
        })}
      </div>
    </div>
  );
}

export function ScorerStudio({
  useCase,
  initial,
  name,
  onCancel,
  onSaved,
}: {
  useCase: string;
  initial?: string;
  name?: string;
  onCancel: () => void;
  onSaved: (name: string) => void;
}) {
  const [info, setInfo] = useState<StudioInfo | null>(null);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [written, setWritten] = useState<string | null>(null); // the file as the studio wrote it
  const [file, setFile] = useState<string | null>(null); // the file while it is edited as text
  const [problems, setProblems] = useState<string[]>([]);
  const [trial, setTrial] = useState<ScorerTrial | null>(null); // the rule on the dataset's correct answers; a judge is tried by its check
  const [request, setRequest] = useState("");
  const [kind, setKind] = useState<"either" | "rubric" | "judge">("either");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState<"" | "draft" | "save" | "part">("");
  const [jobId, setJobId] = useState<string | null>(null); // the draft running in the background (Q8)
  const { job } = useJob(busy === "draft" ? jobId : null);
  const [error, setError] = useState<unknown>(null);
  const end = useRef<HTMLDivElement>(null);
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  const run = async (what: "draft" | "save" | "part", work: () => Promise<void>) => {
    setBusy(what);
    setError(null);
    try {
      await work();
    } catch (e) {
      if (alive.current) setError(e);
    }
    if (alive.current) setBusy("");
  };
  /** The file becomes the draft when it is valid; otherwise the draft stays and the problems are named. */
  const show = async (content: string): Promise<Draft | null> => {
    const checked = await api.validateScorer(content);
    const wrong = !checked.valid ? checked.errors : name && checked.name !== name ? [`name: must stay ${name}`] : [];
    setProblems(wrong);
    if (wrong.length) return null;
    const next = { content: checked.content!, fields: checked.fields! };
    setDraft(next);
    return next;
  };
  useEffect(() => {
    api.studio(useCase).then(setInfo).catch(setError);
    if (initial)
      run("part", async () => {
        await show(initial);
      });
  }, [useCase]);
  const tried = draft?.fields.kind === "rubric" ? draft.content : null;
  useEffect(() => {
    let current = true;
    setTrial(null);
    if (tried)
      api
        .tryScorer(useCase, tried)
        .then((t) => {
          if (current) setTrial(t);
        })
        .catch(() => undefined); // advice: the draft works without it
    return () => {
      current = false;
    };
  }, [useCase, tried]);
  useEffect(() => {
    end.current?.scrollIntoView({ block: "nearest" });
  }, [turns.length, busy]);

  const send = () =>
    run("draft", async () => {
      const said = request.trim();
      setTurns((t) => [...t, { from: "you", text: said }]);
      setRequest("");
      setFile(null);
      try {
        const found = await api.studioScorer(
          useCase,
          { request: said, kind: draft ? "either" : kind, current: draft?.content ?? "" },
          setJobId,
        );
        if (!alive.current) return;
        let made: Draft | null = null;
        if (found.content) {
          made = await show(found.content);
          if (found.status === "draft" && made) setWritten(made.content);
        }
        setTurns((t) => [
          ...t,
          found.status === "invalid"
            ? {
                from: "studio",
                text: draft
                  ? "I could not change the draft as you asked, so it stays as it was. Try to say it in another way, or edit the part yourself."
                  : "I could not write a valid prompt scorer for this. The draft is a simple example to start from; you can also say it in another way.",
                notes: found.errors,
                draft: made ?? undefined,
              }
            : { from: "studio", text: found.explanation, draft: made ?? undefined },
        ]);
      } catch (e) {
        if (alive.current) {
          setRequest(said);
          setTurns((t) => t.slice(0, -1));
        }
        throw e;
      }
    });
  const save = () =>
    run("save", async () => {
      const ready = file !== null ? await show(file) : draft;
      if (!ready) return;
      onSaved(
        (
          await api.saveScorer(
            useCase,
            ready.content,
            note.trim() || (turns.length ? "Drafted with the studio" : ""),
            ready.content === written,
          )
        ).name,
      );
    });
  const restart = () => {
    setDraft(null);
    setWritten(null);
    setFile(null);
    setProblems([]);
  };

  return (
    <div className="space-y-3">
      <button onClick={onCancel} className={btn.back}>
        <ArrowLeft size={15} /> {name ? `Back to ${name}` : "All prompt scorers"}
      </button>
      <RunningInBackground job={job && job.job_id === jobId ? job : null} />
      <div className="grid lg:grid-cols-2 gap-4 items-start">
        <section className="rounded-xl border border-line flex flex-col min-h-[26rem] max-h-[56vh]" aria-label="Studio chat">
          <div className="px-3 py-2 border-b border-line flex items-center gap-2 text-sm font-medium">
            <Sparkles size={14} className="text-accent" /> Studio
            {info?.prompt_version && (
              <span className="text-xs text-muted font-normal ml-auto">
                {info.model} · prompt {info.prompt_version}
              </span>
            )}
          </div>
          <div className="flex-1 overflow-y-auto scrollbar-thin p-3 space-y-3 text-sm">
            <div className="rounded-lg bg-sunken p-3 space-y-2">
              <div>
                {name
                  ? `Say what should change in ${name}.`
                  : "Say in your own words what a good output must or must not do. I write the prompt scorer, you change or reject any part of it."}
              </div>
              {!name && info?.suggestion && (
                <div className="rounded-lg bg-panel border border-accent p-2.5">
                  <div className="text-xs font-medium mb-0.5">Suggested: compare with the expected answer</div>
                  <div className="text-xs text-muted">{info.suggestion.explanation}</div>
                  <button
                    onClick={() =>
                      run("part", async () => {
                        setFile(null);
                        setWritten(null);
                        await show(info.suggestion!.content);
                      })
                    }
                    disabled={!!busy}
                    className={`${btn.link} text-xs mt-1.5`}
                  >
                    Start from this
                  </button>
                </div>
              )}
              {!name &&
                info?.starters.map((s) => (
                  <div key={s.kind} className="rounded-lg bg-panel border border-line p-2.5">
                    <div className="text-xs font-medium mb-0.5">{KIND[s.kind]}</div>
                    <div className="text-xs text-muted">{s.explanation}</div>
                    <button
                      onClick={() =>
                        run("part", async () => {
                          setFile(null);
                          setWritten(null);
                          await show(s.content);
                        })
                      }
                      disabled={!!busy}
                      className={`${btn.link} text-xs mt-1.5`}
                    >
                      Start from this example
                    </button>
                  </div>
                ))}
            </div>
            {info && !info.can_draft && <ErrorNotice error={info.notice} compact />}
            {turns.map((t, i) => (
              <div
                key={i}
                className={t.from === "you" ? "ml-8 rounded-lg bg-accent/10 p-3 whitespace-pre-wrap" : "mr-8 rounded-lg bg-sunken p-3"}
              >
                {t.text}
                {!!t.notes?.length && (
                  <ul className="list-disc ml-5 mt-1 text-xs text-muted">
                    {t.notes.map((n) => (
                      <li key={n}>{n}</li>
                    ))}
                  </ul>
                )}
                {t.draft && t.draft.content !== draft?.content && (
                  <button
                    onClick={() => {
                      setDraft(t.draft!);
                      setFile(null);
                      setProblems([]);
                    }}
                    disabled={!!busy}
                    className={`${btn.link} text-xs block mt-1.5`}
                  >
                    Use this draft
                  </button>
                )}
              </div>
            ))}
            {busy === "draft" && (
              <div className="mr-8 rounded-lg bg-sunken p-3 text-muted">
                <Loader2 size={14} className="inline animate-spin mr-2" />
                Writing and checking the draft. This can take a minute…
              </div>
            )}
            <div ref={end} />
          </div>
          <div className="border-t border-line p-3 space-y-2">
            <ErrorNotice error={error} compact />
            <textarea
              value={request}
              onChange={(e) => setRequest(e.target.value)}
              rows={2}
              maxLength={2000}
              aria-label="What to check"
              disabled={!info?.can_draft}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  if (request.trim().length >= 5 && !busy) send();
                }
              }}
              placeholder={
                draft
                  ? "What should change? For example: also fail replies that name a date"
                  : "For example: the reply must never mention an amount of money"
              }
              className={field}
            />
            <div className="flex flex-wrap items-center gap-2">
              {draft ? (
                <span className="text-xs text-muted flex-1">
                  Changes the draft
                  {name ? (
                    ""
                  ) : (
                    <>
                      {" "}
                      ·{" "}
                      <button onClick={restart} disabled={!!busy} className={btn.link}>
                        start a new one
                      </button>
                    </>
                  )}
                </span>
              ) : (
                <label className="text-xs text-muted flex-1">
                  Write a{" "}
                  <select
                    value={kind}
                    onChange={(e) => setKind(e.target.value as any)}
                    aria-label="Kind of prompt scorer"
                    className="rounded-md border border-line bg-bg px-1.5 py-0.5 text-xs text-ink"
                  >
                    <option value="either">prompt scorer of the kind that fits</option>
                    <option value="rubric">rubric criterion</option>
                    <option value="judge">LLM judge</option>
                  </select>
                </label>
              )}
              <button onClick={send} disabled={!!busy || !info?.can_draft || request.trim().length < 5} className={btn.primary}>
                <Send size={14} /> Send
              </button>
            </div>
          </div>
        </section>

        <section className="rounded-xl border border-line" aria-label="Draft">
          <div className="px-3 py-2 border-b border-line flex items-center gap-2 text-sm font-medium">
            Draft
            {draft && <Badge tone="accent">{KIND[draft.fields.kind]}</Badge>}
            {draft && draft.content === written && <Badge>AI-drafted</Badge>}
            {draft && (
              <button
                onClick={() =>
                  file === null
                    ? (setProblems([]), setFile(draft.content))
                    : run("part", async () => {
                        if (await show(file)) setFile(null);
                      })
                }
                disabled={!!busy}
                className={`${btn.link} text-xs font-normal ml-auto`}
              >
                {file === null ? "Edit as file" : "Back to parts"}
              </button>
            )}
          </div>
          <div className="p-3 space-y-3 max-h-[38vh] overflow-y-auto scrollbar-thin">
            {!draft && <div className="text-sm text-muted py-10 text-center">The draft appears here.</div>}
            {draft &&
              (file !== null ? (
                <textarea
                  value={file}
                  onChange={(e) => setFile(e.target.value)}
                  rows={20}
                  spellCheck={false}
                  aria-label="Prompt scorer file"
                  className="w-full rounded-lg border border-line bg-bg p-3 font-mono text-xs"
                />
              ) : (
                <DraftParts
                  fields={draft.fields}
                  fixedName={!!name}
                  onChange={(next) =>
                    run("part", async () => {
                      await show(JSON.stringify(next));
                    })
                  }
                />
              ))}
            {problems.length > 0 && (
              <div role="alert" className="rounded-lg bg-bad/10 text-bad px-3 py-2 text-sm">
                This change was not applied. Please correct:
                <ul className="list-disc ml-5">
                  {problems.map((p) => (
                    <li key={p}>{p}</li>
                  ))}
                </ul>
              </div>
            )}
          </div>
          {draft && (
            <div className="border-t border-line p-3 space-y-2">
              {trial && <TrialResult trial={trial} />}
              <input
                value={note}
                maxLength={500}
                onChange={(e) => setNote(e.target.value)}
                placeholder="Change note (optional)"
                aria-label="Change note"
                className={field}
              />
              <div className="flex items-center gap-2">
                <div className="text-xs text-muted flex-1">Not saved yet. After saving, run the check; then a person approves it.</div>
                <button onClick={save} disabled={!!busy || (!!name && draft.content === initial && file === null)} className={btn.primary}>
                  {busy === "save" && <Loader2 size={14} className="animate-spin" />} Save draft
                </button>
              </div>
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
