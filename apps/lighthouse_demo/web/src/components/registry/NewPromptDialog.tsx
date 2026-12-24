import { useEffect, useState } from "react";
import { useAccess } from "../Access";
import { Loader2, Plus } from "lucide-react";
import { api, PromptUseCase, PromptVersion } from "../../api";
import { btn, Empty, ErrorNotice, Modal, usePagination } from "../ui";
import { useJobs } from "../EvalJobs";
import { Next, NextChoice } from "./Review";

// First version of a new prompt. A prompt belongs to a use case: the evaluation spec that says
// how it is scored (gates, rubric, judges) and the golden set it is evaluated on.
function skeleton(u: PromptUseCase): string {
  const decision = u.decision_field ?? "benefit_determination";
  const fields =
    u.output_fields
      .map((f) => (f === decision ? `- "${f}": always "Not determined"` : `- "${f}": ${u.field_meanings?.[f] ?? `<what belongs in ${f}>`}`))
      .join("\n") || '- "<key>": <what belongs in it>';
  const vars = u.adapter === "chat_prompt" ? u.input_variables.map((v) => `${v.replace(/_/g, " ")}: {{${v}}}`).join("\n") : "";
  return `You help <team> with <task> for a life or medical insurance company.

Never make or predict a decision that belongs to a person: coverage, eligibility, underwriting, medical necessity, claim validity, amounts, diagnosis or fraud, and never promise an outcome.

Return only one JSON object, with no Markdown, using exactly these keys:
${fields}
${vars ? `\n${vars}\n` : ""}`;
}

// Starter text nobody replaced yet; the API refuses it too (guidance.py).
const starterTextLeft = (text: string) =>
  Array.from(
    new Set([
      ...(text.match(/<(?:team|task|key|what belongs in [^<>\n]+)>/g) ?? []),
      ...(text.match(/^.*:\s*(?:\.\.\.|…)\s*$/gm) ?? []).map((l) => l.trim()),
    ]),
  );

// Variables the use case does not provide. A use case made in the app may have declared no inputs: nothing to check.
export function unknownVariables(u: PromptUseCase | null | undefined, used: string[]): string[] {
  if (u?.adapter !== "chat_prompt" || (!u.seed && !u.input_variables.length)) return [];
  return Array.from(new Set(used.filter((v) => !u.input_variables.includes(v))));
}

// First version of a use case's prompt. ``useCase``: opened from that use case, so it is chosen already.
// ``inline``: a step of the use case's page, which also says what comes next.
export function NewPromptDialog({
  useCase,
  inline = false,
  onClose,
  onCreated,
}: {
  useCase?: string;
  inline?: boolean;
  onClose: () => void;
  onCreated: (name: string, version: string) => void;
}) {
  const [useCases, setUseCases] = useState<PromptUseCase[] | null>(null);
  const [selected, setSelected] = useState<string>("");
  const [filter, setFilter] = useState("");
  const [text, setText] = useState("");
  const [note, setNote] = useState("First version");
  const [next, setNext] = useState<Next>("test");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<unknown>(null);
  const [error, setError] = useState<unknown>(null);
  const { openDialog } = useJobs();
  const { can } = useAccess();
  const free = (u: PromptUseCase) => !u.registered && !u.retired;
  const choose = (u: PromptUseCase) => {
    setSelected(u.name);
    setText(skeleton(u));
  };
  // ``pick``: the use case just created here, chosen once the list has it
  const load = (pick?: string) =>
    api
      .promptUseCases()
      .then((r) => {
        setUseCases(r.use_cases);
        setNotice(r.notice);
        const wanted = pick ?? useCase;
        const first = wanted ? r.use_cases.find((u) => u.name === wanted) : r.use_cases.find(free);
        if (first && free(first)) choose(first);
      })
      .catch((e) => setError(e));
  useEffect(() => {
    load();
  }, []);
  const uc = useCases?.find((u) => u.name === selected);
  const listed = (useCases ?? []).filter((u) => `${u.name} ${u.label ?? ""}`.toLowerCase().includes(filter.toLowerCase()));
  const page = usePagination(listed, [filter]);
  const used = Array.from(text.matchAll(/{{\s*(\w+)\s*}}/g)).map((m) => m[1]);
  const unknownVars = unknownVariables(uc, used);
  const left = starterTextLeft(text);
  const missingFields = uc ? uc.output_fields.filter((f) => !text.includes(f)) : [];

  async function submit() {
    setBusy(true);
    setError(null);
    try {
      const r = await api.createPrompt({ use_case: selected, template: text, change_note: note });
      onCreated(r.name, String(r.version));
      if (inline) return;
      if (next === "evaluate")
        openDialog({
          promptName: r.name,
          version: String(r.version),
          note: `${r.name.split(".").pop()} v${r.version} created. Run its evaluation to create evidence for review.`,
        });
      if (next === "test") window.location.hash = `#playground/${encodeURIComponent(r.name)}/${r.version}`;
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      wide
      inline={inline}
      title="Create prompt"
      subtitle="The use case decides how the prompt is tested."
      onClose={onClose}
      footer={
        <>
          <ErrorNotice error={error} className="mr-auto" compact />
          {!inline && <NextChoice value={next} onChange={setNext} />}
          {!inline && (
            <button onClick={onClose} className={btn.secondary}>
              Cancel
            </button>
          )}
          <button
            onClick={submit}
            disabled={busy || !uc || !free(uc) || !text.trim() || note.trim().length < 5 || unknownVars.length > 0 || left.length > 0}
            className={btn.primary}
          >
            {busy ? <Loader2 size={14} className="animate-spin" /> : <Plus size={14} />} Create prompt (v1)
          </button>
        </>
      }
    >
      {!useCases && !error && (
        <div className="text-sm text-muted">
          <Loader2 size={14} className="inline animate-spin mr-2" />
          Loading use cases…
        </div>
      )}
      <ErrorNotice error={notice} className="mb-3" compact />
      {useCases && (
        <div className="grid lg:grid-cols-[18rem_minmax(0,1fr)] gap-4">
          <div className="space-y-2">
            {!useCase && (
              <>
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs text-muted">Use case</span>
                  {can("usecase.create") && !inline && (
                    <button
                      onClick={() => {
                        onClose();
                        window.location.hash = "#usecases/~new";
                      }}
                      title="Opens the same five steps as the Use cases page"
                      className={btn.secondary}
                    >
                      <Plus size={14} /> Create use case
                    </button>
                  )}
                </div>
                {useCases.length > 5 && (
                  <input
                    value={filter}
                    onChange={(e) => setFilter(e.target.value)}
                    placeholder="Search use cases"
                    aria-label="Search use cases"
                    className="w-full rounded-lg border border-line bg-bg px-3 py-1.5 text-sm outline-none focus:border-accent/60"
                  />
                )}
                {page.visible.map((u) => (
                  <button
                    key={u.name}
                    disabled={!free(u)}
                    onClick={() => choose(u)}
                    className={`w-full text-left rounded-lg border px-3 py-2 ${selected === u.name ? "border-accent bg-accent/5" : "border-line hover:bg-sunken"} disabled:opacity-50 disabled:hover:bg-transparent`}
                  >
                    <div className="text-sm font-medium">{u.label ?? u.name}</div>
                    <div className="text-xs text-muted">
                      {u.retired
                        ? "retired: no new prompts"
                        : u.name_taken
                          ? "its prompt name is already in use"
                          : u.prompt_hidden
                            ? "has a prompt that is not shared with you"
                            : u.registered
                              ? `has a prompt (${u.versions} versions): add a version instead`
                              : `${u.input_variables.length} inputs · ${u.output_fields.length} output fields · ${u.gates.length} gates`}
                    </div>
                  </button>
                ))}
                {page.control}
                {!useCases.length && (
                  <Empty>
                    {can("usecase.create")
                      ? "No use case yet. Create one to start."
                      : "No use case yet. A developer or org admin can create one."}
                  </Empty>
                )}
              </>
            )}
            {uc && (
              <div className="rounded-lg bg-sunken p-3 text-xs space-y-2">
                <div>
                  <span className="text-muted">Prompt name</span>
                  <div className="font-mono break-all">{uc.prompt_name}</div>
                </div>
                {uc.adapter === "chat_prompt" ? (
                  <div>
                    <span className="text-muted">Inputs the prompt can use</span>
                    <div className="font-mono break-words">
                      {uc.input_variables.map((v) => `{{${v}}}`).join(" ") || "none declared: use the column names of your golden dataset"}
                    </div>
                  </div>
                ) : (
                  <div className="text-muted">The claims assistant sends the case as the user message; no variables.</div>
                )}
                <div>
                  <span className="text-muted">Output must contain (hard gate)</span>
                  <div className="font-mono break-words">{uc.output_fields.join(", ") || "one JSON object"}</div>
                </div>
                <div>
                  <span className="text-muted">Blocking gates</span>
                  <div className="break-words">{uc.gates.join(", ")}</div>
                </div>
              </div>
            )}
          </div>
          <div className="min-w-0">
            <div className="text-xs text-muted mb-1">Prompt text</div>
            <textarea
              value={text}
              onChange={(e) => setText(e.target.value)}
              rows={18}
              spellCheck
              className="w-full rounded-lg border border-line bg-bg px-3 py-2 text-[13px] leading-6 font-mono outline-none focus:border-accent/60"
            />
            <div className="text-xs mt-1 space-y-0.5">
              {left.length > 0 && <div className="text-warn">Say it in your own words before you create the prompt: {left.join(", ")}</div>}
              {unknownVars.length > 0 && (
                <div className="text-bad">
                  Unknown variables {unknownVars.map((v) => `{{${v}}}`).join(", ")}: they are not inputs of the use case.
                </div>
              )}
              {missingFields.length > 0 && (
                <div className="text-warn">
                  Not mentioned in the template: {missingFields.join(", ")}. The required-fields gate will block outputs without them.
                </div>
              )}
              {!left.length && unknownVars.length === 0 && missingFields.length === 0 && uc && (
                <div className="text-muted">Variables and required keys look complete. The evaluation decides the rest.</div>
              )}
            </div>
            <label className="block mt-3">
              <div className="text-xs text-muted mb-1">Change note</div>
              <input
                value={note}
                onChange={(e) => setNote(e.target.value)}
                className="w-full rounded-lg border border-line bg-bg px-3 py-2 text-sm outline-none focus:border-accent/60"
              />
            </label>
          </div>
        </div>
      )}
    </Modal>
  );
}

// Side-by-side sentence diff (longest common subsequence), like `lighthouse prompt diff`:
// unchanged sentences on both sides, removed on the left (red), added on the right (green);
// a removal directly followed by an addition is shown on one row as a change.
export type Side = { version: PromptVersion | undefined };
