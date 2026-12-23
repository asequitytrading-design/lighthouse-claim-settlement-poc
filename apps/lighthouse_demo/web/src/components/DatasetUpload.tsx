// Upload a sample, review it and pick the records to keep (US6, ADR-030). The server reads and checks the
// sample (api/datasets/preview) and stores nothing; only the picked records are saved, as version 1 of a new
// dataset or as the next version of an existing one.
import { useState } from "react";
import { ArrowLeft, Download, Loader2, Pencil, Trash2, Upload } from "lucide-react";
import { api, DatasetInfo, DatasetRecord, ReviewedRecord, SampleReview, UseCaseShape } from "../api";
import { useAccess } from "./Access";
import { RunningInBackground, useJob } from "./Activity";
import { Advice } from "./Guidance";
import { RecordStudio } from "./RecordStudio";
import { Badge, btn, Empty, ErrorNotice, IconButton, Modal, usePagination } from "./ui";

const field = "w-full rounded-lg border border-line bg-bg px-3 py-1.5 text-sm";
const TEMPLATES = ["csv", "json", "jsonl"] as const;
const saveFile = (filename: string, content: string) => {
  const url = URL.createObjectURL(new Blob([content], { type: "text/plain;charset=utf-8" }));
  const link = Object.assign(document.createElement("a"), { href: url, download: filename });
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
};
const shown = (v: any) => (typeof v === "string" ? v : JSON.stringify(v));

export function DatasetUpload({
  useCases,
  useCase: fixed,
  dataset,
  baseVersion,
  records,
  defaultName,
  existing,
  studio = false,
  inline = false,
  onClose,
  onDone,
}: {
  useCases: UseCaseShape[];
  useCase?: string;
  dataset?: DatasetInfo;
  baseVersion?: string | null;
  records?: DatasetRecord[];
  defaultName?: string;
  existing: DatasetInfo[];
  studio?: boolean;
  inline?: boolean;
  onClose: () => void;
  onDone: (name: string) => void;
}) {
  const [useCase, setUseCase] = useState(fixed ?? useCases[0]?.name ?? "");
  const shape = useCases.find((u) => u.name === useCase);
  const taken = (n: string) => existing.some((d) => d.name.split(".").pop() === `${useCase}_${n}`);
  const suggested = () => defaultName ?? (shape && !shape.seed && !taken("golden") ? "golden" : "");
  const [text, setText] = useState(records ? records.map((r) => JSON.stringify(r)).join("\n") : "");
  const [review, setReview] = useState<SampleReview | null>(studio ? { columns: [], roles: null, records: [] } : null); // studio: proposals for a saved dataset, no upload
  const { canOwn } = useAccess();
  const [drafting, setDrafting] = useState(false);
  const [reasons, setReasons] = useState<Record<string, string>>({}); // case ID of a proposal -> what it tests
  const [picked, setPicked] = useState<Set<number>>(new Set());
  const [edited, setEdited] = useState(false);
  const [editing, setEditing] = useState<number | null>(null);
  const [onlyIssues, setOnlyIssues] = useState(false);
  const [name, setName] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [jobId, setJobId] = useState<string | null>(null); // a large upload checked or saved in the background (Q9)
  const { job } = useJob(busy ? jobId : null);
  const background = <RunningInBackground job={job && job.job_id === jobId ? job : null} />;

  const run = async (action: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    setJobId(null);
    try {
      await action();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };
  const read = (roles?: Record<string, string>) =>
    run(async () => {
      const found = await api.previewDataset({ use_case: useCase, text, roles, dataset: dataset?.name }, setJobId);
      setReview(found);
      setPicked(new Set(found.records.flatMap((r, i) => (r.picked ? [i] : []))));
      if (!roles) setName(suggested());
    });
  const template = (format: (typeof TEMPLATES)[number]) =>
    run(async () => {
      const file = await api.datasetTemplate(useCase, format);
      saveFile(file.filename, file.content);
    });
  // an edited record is checked again together with the others; what was picked by hand stays picked
  const replace = (index: number, record: DatasetRecord) =>
    run(async () => {
      const found = await api.previewDataset(
        {
          use_case: useCase,
          dataset: dataset?.name,
          records: review!.records.map((r, i) => (i === index ? record : r.record)),
        },
        setJobId,
      );
      setReview({ ...found, columns: review!.columns, roles: review!.roles });
      setEdited(true);
      setPicked(new Set(found.records.flatMap((r, i) => ((i === index ? r.picked : picked.has(i) && !r.errors.length) ? [i] : []))));
    });
  const isDraft = (r: DatasetRecord) => r.tags?.drafted_by === "studio";
  // proposals go on top and are never picked for the developer; columns stay fixed from here, reading the file again would drop them
  const propose = (found: ReviewedRecord[]) => {
    setReview((r) => ({ ...r!, records: [...found, ...r!.records] }));
    setEdited(true);
    setPicked((p) => new Set([...p].map((i) => i + found.length)));
    setReasons((r) => ({ ...r, ...Object.fromEntries(found.map((f) => [f.record.tags.case_id, f.reason ?? ""])) }));
  };
  const remove = (index: number) => {
    setReview((r) => ({ ...r!, records: r!.records.filter((_, i) => i !== index) }));
    setPicked((p) => new Set([...p].filter((i) => i !== index).map((i) => (i > index ? i - 1 : i))));
  };
  const save = () =>
    run(async () => {
      const chosen = review!.records.filter((_, i) => picked.has(i)).map((r) => r.record);
      const why = note.trim() || defaultNote(chosen);
      const saved = dataset
        ? await api.addRecords(dataset.name, chosen, why, baseVersion ?? undefined, setJobId)
        : await api.createDataset({ use_case: useCase, name, records: chosen, note: why }, setJobId);
      onDone(saved.name);
    });

  const defaultNote = (chosen: DatasetRecord[]) => {
    const proposed = chosen.filter(isDraft).length,
      uploaded = review!.records.filter((r) => !isDraft(r.record)).length;
    return [
      uploaded ? `${chosen.length - proposed} of ${uploaded} uploaded records picked` : "",
      proposed ? `${proposed} records drafted with the studio` : "",
    ]
      .filter(Boolean)
      .join(", ");
  };
  const rows = (review?.records ?? []).map((r, i) => ({ ...r, i })).filter((r) => !onlyIssues || r.errors.length || r.warnings.length);
  const page = usePagination(rows, [onlyIssues, review?.records.length]);
  const open = (review?.records ?? []).flatMap((r, i) => (r.errors.length ? [] : [i]));
  const vars = shape?.input_variables ?? [];
  const columns = (vars.length ? vars : Array.from(new Set((review?.records ?? []).flatMap((r) => Object.keys(r.record.inputs))))).slice(
    0,
    3,
  );
  const nameProblem = dataset
    ? null
    : !name
      ? "Give the golden dataset a name"
      : !/^[a-z0-9][a-z0-9_]{0,40}$/.test(name)
        ? "Golden dataset name: lowercase letters, digits and _"
        : taken(name)
          ? `${useCase} already has a golden dataset named ${name}`
          : null;
  const title = studio
    ? `Draft records for ${dataset!.short_name}`
    : dataset
      ? `Upload more records to ${dataset.short_name}`
      : "Upload sample";

  if (editing !== null && review)
    return (
      <RecordEditor
        record={review.records[editing].record}
        variables={vars}
        outputFields={shape?.output_fields ?? []}
        onClose={() => setEditing(null)}
        onSave={(r) => {
          replace(editing, r);
          setEditing(null);
        }}
      />
    );
  if (!review)
    return (
      <Modal
        wide
        inline={inline}
        title={title}
        subtitle="Step 1 of 2: choose a file. You review the records before anything is saved."
        onClose={onClose}
        footer={
          <>
            {error ? <ErrorNotice error={error} className="mr-auto" compact /> : null}
            <button onClick={onClose} className={btn.secondary}>
              Cancel
            </button>
            <button onClick={() => read()} disabled={busy || !text.trim() || !shape} className={btn.primary}>
              {busy && <Loader2 size={14} className="animate-spin" />} Review records
            </button>
          </>
        }
      >
        {background}
        <div className="grid lg:grid-cols-[18rem_minmax(0,1fr)] gap-4 text-sm">
          <div className="space-y-3">
            <label className="block">
              <div className="text-xs text-muted mb-1">Use case</div>
              <select value={useCase} disabled={!!fixed} onChange={(e) => setUseCase(e.target.value)} className={field}>
                {useCases.map((u) => (
                  <option key={u.name} value={u.name}>
                    {u.label ?? u.name}
                  </option>
                ))}
              </select>
            </label>
            <label className={`${btn.secondary} cursor-pointer w-full justify-center`}>
              <Upload size={14} /> Choose file (.csv, .jsonl, .json)
              <input
                type="file"
                accept=".csv,.tsv,.jsonl,.json,.txt"
                className="sr-only"
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  e.target.value = "";
                  if (f) run(async () => setText(await f.text()));
                }}
              />
            </label>
            <div className="rounded-lg border border-line p-3 space-y-2">
              <div className="text-xs text-muted">
                New to the format? Download a template with two example records for this use case and replace them with your own.
              </div>
              <div className="flex flex-wrap gap-2">
                {TEMPLATES.map((f) => (
                  <button
                    key={f}
                    onClick={() => template(f)}
                    disabled={busy || !shape}
                    aria-label={`Download ${f.toUpperCase()} template`}
                    className={btn.secondary}
                  >
                    <Download size={14} /> {f.toUpperCase()}
                  </button>
                ))}
              </div>
            </div>
            <div className="rounded-lg bg-sunken p-3 text-xs space-y-2">
              <div>
                <span className="text-muted">Inputs each record needs: </span>
                <span className="font-mono">{vars.join(", ") || "any (this use case defines none)"}</span>
              </div>
              {!!shape?.output_fields.length && (
                <div>
                  <span className="text-muted">Answers you can expect: </span>
                  <span className="font-mono">{shape.output_fields.join(", ")}</span>
                </div>
              )}
              <div className="text-muted">
                A CSV needs a header row; you choose what each column is in the next step. Separate several guidelines or facts in one cell
                with |. Up to 500 records per upload.
              </div>
            </div>
            <div className="rounded-lg bg-warn/10 text-warn p-3 text-xs">
              Use invented cases only. Never upload real policyholder or client data.
            </div>
          </div>
          <label className="block min-w-0">
            <div className="text-xs text-muted mb-1">Sample (choose a file or paste)</div>
            <textarea
              value={text}
              onChange={(e) => setText(e.target.value)}
              rows={18}
              spellCheck={false}
              className={`${field} text-xs font-mono`}
              placeholder={`${(vars.length ? vars : ["question"]).join(",")},${shape?.output_fields[0] ?? "guidelines"}\n…`}
            />
          </label>
        </div>
      </Modal>
    );
  return (
    <Modal
      wide
      inline={inline}
      title={title}
      subtitle={`${studio ? "Review the proposals" : "Step 2 of 2: review the records"} and pick the ones to keep for ${useCase}. Nothing is saved yet.`}
      onClose={onClose}
      footer={
        <>
          {error ? (
            <ErrorNotice error={error} className="mr-auto" compact />
          ) : (
            <span className="text-sm text-muted mr-auto">{!picked.size ? "Pick at least one record" : nameProblem}</span>
          )}
          {!studio && (
            <button
              onClick={() => {
                setReview(null);
                setEdited(false);
                setError(null);
                setReasons({});
              }}
              disabled={drafting}
              className={btn.secondary}
            >
              <ArrowLeft size={14} /> Change sample
            </button>
          )}
          <button onClick={save} disabled={busy || drafting || !picked.size || !!nameProblem} className={btn.primary}>
            {busy && <Loader2 size={14} className="animate-spin" />}
            {dataset ? ` Add ${picked.size} records` : ` Save ${picked.size} records as version 1`}
          </button>
        </>
      }
    >
      <div className="space-y-4 text-sm">
        {background}
        <div className="grid md:grid-cols-2 gap-3">
          {!dataset && (
            <label className="block">
              <div className="text-xs text-muted mb-1">Golden dataset name</div>
              <input
                value={name}
                onChange={(e) => setName(e.target.value.toLowerCase())}
                placeholder="march_review"
                className={`${field} font-mono`}
              />
            </label>
          )}
          <label className="block">
            <div className="text-xs text-muted mb-1">Note for this version (optional)</div>
            <input
              value={note}
              maxLength={1000}
              onChange={(e) => setNote(e.target.value)}
              placeholder={defaultNote(review.records.filter((_, i) => picked.has(i)).map((r) => r.record)) || "What changes and why"}
              className={field}
            />
          </label>
        </div>
        {review.roles && (
          <div className="rounded-lg border border-line p-3">
            <div className="text-xs text-muted mb-2">What each column is{edited ? " (fixed, because the records were changed)" : ""}</div>
            <div className="grid sm:grid-cols-2 gap-x-6 gap-y-2">
              {review.columns.map((c) => (
                <label key={c} className="flex items-center gap-2 min-w-0">
                  <span className="font-mono text-xs truncate flex-1" title={c}>
                    {c}
                  </span>
                  <select
                    value={review.roles![c]}
                    disabled={busy || edited}
                    onChange={(e) => read({ ...review.roles!, [c]: e.target.value })}
                    className={`${field} !w-64`}
                  >
                    <option value="ignore">not used</option>
                    {Array.from(
                      new Set([
                        ...(vars.length
                          ? vars
                          : [
                              c
                                .toLowerCase()
                                .replace(/[^a-z0-9]+/g, "_")
                                .replace(/^_+|_+$/g, "") || c,
                            ]),
                      ]),
                    ).map((v) => (
                      <option key={v} value={`input:${v}`}>
                        input: {v}
                      </option>
                    ))}
                    {(shape?.output_fields ?? []).map((v) => (
                      <option key={v} value={`expected:${v}`}>
                        expected: {v}
                      </option>
                    ))}
                    <option value="guidelines">guidelines for judges</option>
                    <option value="expected_facts">expected facts</option>
                    <option value="case_id">case ID</option>
                  </select>
                </label>
              ))}
            </div>
          </div>
        )}
        {review.advice?.map((a) => (
          <Advice key={a}>{a}</Advice>
        ))}
        {canOwn("studio.use") && (
          <RecordStudio
            useCase={useCase}
            dataset={dataset?.name}
            disabled={busy}
            onBusy={setDrafting}
            onDrafted={propose}
            sample={review.records.filter((r) => !r.errors.length && !isDraft(r.record)).map((r) => r.record)}
            drafted={review.records.filter((r) => isDraft(r.record)).map((r) => r.record)}
          />
        )}
        <div className="flex flex-wrap items-center gap-3 text-xs">
          <span>
            <b>{picked.size}</b> of {review.records.length} picked
          </span>
          <button onClick={() => setPicked(new Set(open))} className="text-accent underline underline-offset-2 hover:no-underline">
            Pick all without errors ({open.length})
          </button>
          <button onClick={() => setPicked(new Set())} className="text-accent underline underline-offset-2 hover:no-underline">
            Pick none
          </button>
          <label className="flex items-center gap-1 ml-auto">
            <input type="checkbox" checked={onlyIssues} onChange={(e) => setOnlyIssues(e.target.checked)} /> Only records with a remark
          </label>
        </div>
        <div className="rounded-lg border border-line overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="text-xs text-muted">
              <tr>
                <th className="w-8">
                  <span className="sr-only">Pick</span>
                </th>
                <th className="text-left font-medium px-3 py-2">Case</th>
                {columns.map((c) => (
                  <th key={c} className="text-left font-medium px-3 py-2 font-mono">
                    {c}
                  </th>
                ))}
                <th className="text-left font-medium px-3 py-2">Expected</th>
                <th className="text-left font-medium px-3 py-2">Remarks</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {page.visible.map((r) => (
                <tr key={r.i} className="border-t border-line align-top">
                  <td className="pl-3 pt-2.5">
                    <input
                      type="checkbox"
                      aria-label={`Pick ${r.record.tags.case_id}`}
                      checked={picked.has(r.i)}
                      disabled={!!r.errors.length}
                      onChange={() =>
                        setPicked((p) => {
                          const next = new Set(p);
                          if (!next.delete(r.i)) next.add(r.i);
                          return next;
                        })
                      }
                    />
                  </td>
                  <td className="px-3 py-2 font-medium whitespace-nowrap">
                    {r.record.tags.case_id}
                    {isDraft(r.record) && (
                      <div className="mt-1">
                        <Badge tone="accent">AI-drafted</Badge>
                      </div>
                    )}
                  </td>
                  {columns.map((c) => (
                    <td key={c} className="px-3 py-2 max-w-xs">
                      <div className="line-clamp-3 text-xs">{shown(r.record.inputs[c]) ?? "–"}</div>
                    </td>
                  ))}
                  <td className="px-3 py-2 max-w-xs">
                    <div className="line-clamp-3 text-xs">
                      {Object.entries(r.record.expectations.expected_fields ?? {})
                        .map(([k, v]) => `${k}: ${shown(v)}`)
                        .join(", ")}
                    </div>
                    {Object.keys(r.record.expectations)
                      .filter((k) => k !== "expected_fields")
                      .map((k) =>
                        isDraft(r.record) && k === "guidelines" ? (
                          <ul key={k} className="list-disc ml-4 text-xs text-muted">
                            {(r.record.expectations[k] ?? []).map((g: string) => (
                              <li key={g}>{g}</li>
                            ))}
                          </ul>
                        ) : (
                          <Badge key={k}>{k}</Badge>
                        ),
                      )}
                  </td>
                  <td className="px-3 py-2 text-xs max-w-xs">
                    {reasons[r.record.tags.case_id] && <div className="text-muted">{reasons[r.record.tags.case_id]}</div>}
                    {r.errors.map((e) => (
                      <div key={e} className="text-bad">
                        {e}
                      </div>
                    ))}
                    {r.warnings.map((w) => (
                      <div key={w} className="text-warn">
                        {w}
                      </div>
                    ))}
                  </td>
                  <td className="px-2 py-2 whitespace-nowrap">
                    {isDraft(r.record) && (
                      <IconButton
                        icon={Trash2}
                        danger
                        label={`Remove ${r.record.tags.case_id}`}
                        tip="Remove"
                        disabled={busy || drafting}
                        onClick={() => remove(r.i)}
                      />
                    )}
                    <IconButton
                      icon={Pencil}
                      label={`Edit ${r.record.tags.case_id}`}
                      tip="Edit"
                      disabled={busy || drafting}
                      onClick={() => setEditing(r.i)}
                    />
                  </td>
                </tr>
              ))}
              {!rows.length && (
                <tr>
                  <td colSpan={columns.length + 5}>
                    <Empty>{onlyIssues ? "No records with a remark." : "No records yet. Choose what the studio should propose."}</Empty>
                  </td>
                </tr>
              )}
            </tbody>
          </table>
          {page.control}
        </div>
      </div>
    </Modal>
  );
}

// Text of a value that was not text goes back to what it was: 12 stays a number, [..] a list.
const valueOf = (text: string, before: any) => {
  if (before === undefined || before === null || typeof before === "string") return text;
  try {
    return JSON.parse(text);
  } catch {
    return text;
  }
};

export function RecordEditor({
  record,
  variables: defined,
  outputFields = [],
  onClose,
  onSave,
}: {
  record?: any;
  variables: string[];
  outputFields?: string[];
  onClose: () => void;
  onSave: (r: any) => void;
}) {
  const variables = defined.length ? defined : Object.keys(record?.inputs ?? {}); // a use case may define none
  const [inputs, setInputs] = useState<Record<string, string>>(() =>
    Object.fromEntries(
      variables.map((v) => [
        v,
        record?.inputs?.[v] == null ? "" : typeof record.inputs[v] === "string" ? record.inputs[v] : JSON.stringify(record.inputs[v]),
      ]),
    ),
  );
  const [expectations, setExpectations] = useState(
    JSON.stringify(record?.expectations ?? { expected_fields: {}, guidelines: [] }, null, 2),
  );
  const [caseId, setCaseId] = useState(record?.tags?.case_id ?? "");
  let parsed: any = null,
    parseError = "";
  try {
    parsed = JSON.parse(expectations);
    if (typeof parsed !== "object" || Array.isArray(parsed)) parseError = "expectations must be a JSON object";
  } catch (e: any) {
    parseError = e.message;
  }
  const ok = !parseError && variables.every((v) => inputs[v]?.trim()) && caseId.trim();
  return (
    <Modal
      title={record ? `Edit record ${record.tags?.case_id ?? ""}` : "Add record"}
      subtitle="What goes into the prompt, and what a good answer contains"
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose} className={btn.secondary}>
            Cancel
          </button>
          <button
            disabled={!ok}
            onClick={() =>
              onSave({
                ...(record?.dataset_record_id ? { dataset_record_id: record.dataset_record_id } : {}),
                inputs: {
                  ...(record?.inputs ?? {}),
                  ...Object.fromEntries(variables.map((v) => [v, valueOf(inputs[v] ?? "", record?.inputs?.[v])])),
                },
                expectations: parsed,
                tags: { ...(record?.tags ?? {}), case_id: caseId },
              })
            }
            className={btn.primary}
          >
            Apply change
          </button>
        </>
      }
    >
      <div className="space-y-3">
        <label className="block">
          <div className="text-xs text-muted mb-1">case_id</div>
          <input
            value={caseId}
            onChange={(e) => setCaseId(e.target.value)}
            className="w-full rounded-lg border border-line bg-bg px-3 py-2 text-sm font-mono"
          />
        </label>
        {variables.map((v) => (
          <label key={v} className="block">
            <div className="text-xs text-muted mb-1 font-mono">inputs.{v}</div>
            <textarea
              value={inputs[v] ?? ""}
              onChange={(e) => setInputs({ ...inputs, [v]: e.target.value })}
              rows={v.includes("message") || v.includes("narrative") ? 3 : 1}
              className="w-full rounded-lg border border-line bg-bg px-3 py-2 text-sm"
            />
          </label>
        ))}
        <label className="block">
          <div className="text-xs text-muted mb-1">expectations (JSON)</div>
          <textarea
            value={expectations}
            onChange={(e) => setExpectations(e.target.value)}
            rows={8}
            spellCheck={false}
            className="w-full rounded-lg border border-line bg-bg px-3 py-2 text-xs font-mono"
          />
        </label>
        {parseError && <div className="text-xs text-bad">{parseError}</div>}
        {!parseError &&
          outputFields.length > 0 &&
          (() => {
            const unknown = Object.keys(parsed?.expected_fields ?? {}).filter((k) => !outputFields.includes(k));
            return unknown.length ? (
              <div className="text-xs rounded-md bg-warn/10 text-warn px-2 py-1">
                expected_fields {unknown.join(", ")} are not fields of this use case's output ({outputFields.join(", ")}); the rubric will
                count them as misses.
              </div>
            ) : null;
          })()}
        {variables.some((v) => !inputs[v]?.trim()) && (
          <div className="text-xs text-bad">Every input is required: {variables.filter((v) => !inputs[v]?.trim()).join(", ")}.</div>
        )}
        <div className="text-xs text-muted">Nothing is saved until you save the golden dataset as a version.</div>
      </div>
    </Modal>
  );
}
