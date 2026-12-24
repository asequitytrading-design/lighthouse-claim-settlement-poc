import { useEffect, useState } from "react";
import { FilePlus2, Loader2 } from "lucide-react";
import { api, PromptUseCase, PromptVersion } from "../../api";
import { btn, CodeBlock, ErrorNotice, Modal } from "../ui";
import { Next, NextChoice } from "./Review";
import { unknownVariables } from "./NewPromptDialog";
import { Diff } from "./Diff";

export function NewVersionDialog({
  name,
  versions,
  base,
  onClose,
  onRegistered,
}: {
  name: string;
  versions: PromptVersion[];
  base: string;
  onClose: () => void;
  onRegistered: (version: string, next: Next) => void;
}) {
  const [baseVersion, setBaseVersion] = useState(base);
  const baseV = versions.find((v) => v.version === baseVersion);
  const [text, setText] = useState(baseV?.template ?? "");
  const [note, setNote] = useState("");
  const [next, setNext] = useState<Next>("test");
  const [view, setView] = useState<"edit" | "diff">("edit");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const changed = text !== (baseV?.template ?? "");
  const identical = versions.find((v) => v.template === text);
  const [useCase, setUseCase] = useState<PromptUseCase | null>(null);
  useEffect(() => {
    api
      .promptUseCases()
      .then((r) => setUseCase(r.use_cases.find((x) => x.prompt_name === name) ?? null))
      .catch(() => {});
  }, [name]);
  const used = Array.from(new Set(Array.from(text.matchAll(/{{\s*(\w+)\s*}}/g)).map((m) => m[1])));
  const unknownVars = unknownVariables(useCase, used);
  const unusedInputs = useCase?.adapter === "chat_prompt" && used.length ? useCase.input_variables.filter((v) => !used.includes(v)) : [];
  const missingFields = useCase ? useCase.output_fields.filter((f) => !text.includes(f)) : [];
  const draft: PromptVersion = {
    version: "new",
    status: "pending review",
    aliases: [],
    created_ms: null,
    commit_message: note || "(change note)",
    template: text,
    is_chat: false,
    variables: [],
    tags: {},
    review: null,
  };

  async function submit() {
    setBusy(true);
    setError(null);
    try {
      const r = await api.registerVersion(name, { template: text, change_note: note, base_version: baseVersion });
      onRegistered(String(r.version), next);
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      wide
      title="Edit prompt"
      subtitle={`${name.split(".").pop()} · saving registers the next version (pending review); this one stays as it is.`}
      onClose={onClose}
      footer={
        <>
          <ErrorNotice error={error} className="mr-auto" compact />
          {!error && identical && (
            <span className="text-sm text-warn mr-auto">
              Same text as version {identical.version}: change something, or evaluate that version.
            </span>
          )}
          {!error && !identical && unknownVars.length > 0 && (
            <span className="text-sm text-bad mr-auto">
              Unknown variables {unknownVars.map((v) => `{{${v}}}`).join(", ")}: they are not inputs of the use case.
            </span>
          )}
          <NextChoice value={next} onChange={setNext} />
          <button onClick={onClose} className={btn.secondary}>
            Cancel
          </button>
          <button
            onClick={submit}
            disabled={busy || !changed || !!identical || note.trim().length < 5 || unknownVars.length > 0}
            className={btn.primary}
          >
            {busy ? <Loader2 size={14} className="animate-spin" /> : <FilePlus2 size={14} />} Register version
          </button>
        </>
      }
    >
      <div className="flex flex-wrap items-center gap-3 mb-3">
        <label className="text-sm flex items-center gap-2">
          <span className="text-muted">Start from</span>
          <select
            value={baseVersion}
            onChange={(e) => {
              setBaseVersion(e.target.value);
              setText(versions.find((v) => v.version === e.target.value)?.template ?? "");
            }}
            className="rounded-lg border border-line bg-bg px-2 py-1 text-sm"
          >
            {versions.map((v) => (
              <option key={v.version} value={v.version}>
                version {v.version} ({v.status})
              </option>
            ))}
          </select>
        </label>
        <div className="flex rounded-lg border border-line overflow-hidden ml-auto">
          {(["edit", "diff"] as const).map((v) => (
            <button
              key={v}
              onClick={() => setView(v)}
              className={`px-3 py-1.5 text-sm ${view === v ? "bg-sunken font-medium" : "text-muted hover:bg-sunken"}`}
            >
              {v === "edit" ? "Edit" : `Changes vs v${baseVersion}`}
            </button>
          ))}
        </div>
      </div>
      {view === "edit" ? (
        <textarea
          value={text}
          onChange={(e) => setText(e.target.value)}
          rows={14}
          spellCheck
          className="w-full rounded-lg border border-line bg-bg px-3 py-2 text-[13px] leading-6 font-mono outline-none focus:border-accent/60"
        />
      ) : (
        <Diff left={{ version: baseV }} right={{ version: draft }} />
      )}
      {(missingFields.length > 0 || unusedInputs.length > 0) && (
        <div className="text-xs rounded-md bg-warn/10 text-warn px-2 py-1 mt-1 space-y-0.5">
          {missingFields.length > 0 && (
            <div>Not mentioned in the text: {missingFields.join(", ")}. The required-fields gate will block outputs without them.</div>
          )}
          {unusedInputs.length > 0 && (
            <div>Inputs of the use case this version does not use: {unusedInputs.map((v) => `{{${v}}}`).join(", ")}.</div>
          )}
        </div>
      )}
      <div className="text-xs text-muted mt-1">
        {text.length} characters{changed ? "" : " · no changes yet"}. Keep the rule that a person makes the decision; the evaluation checks
        it.
      </div>
      <label className="block mt-3">
        <div className="text-xs text-muted mb-1">What changed? (at least 5 characters)</div>
        <input
          value={note}
          onChange={(e) => setNote(e.target.value)}
          placeholder="e.g. Ask for the employer statement date when the last day worked is missing"
          className="w-full rounded-lg border border-line bg-bg px-3 py-2 text-sm outline-none focus:border-accent/60"
        />
      </label>
      <details className="mt-3 text-xs text-muted">
        <summary className="cursor-pointer">Same from the CLI</summary>
        <div className="mt-2 space-y-2">
          <CodeBlock
            code={`# save the text to a file, try it as a draft (no version is created), then register it
lighthouse --profile databricks prompt show ${baseVersion} --template-only > draft.txt
lighthouse --profile databricks eval --prompt file:draft.txt --no-judges   # quick check of the draft
python scripts/register_prompt.py --profile databricks --template draft.txt --change-note "${note || "<what changed>"}"`}
          />
        </div>
      </details>
    </Modal>
  );
}
