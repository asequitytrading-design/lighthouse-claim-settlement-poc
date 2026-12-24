import { RowButton } from "../a11y";
import { Fragment, useEffect, useState } from "react";
import {
  ArrowLeft,
  ChevronDown,
  ChevronRight,
  Copy,
  FlaskConical,
  History,
  Loader2,
  Pencil,
  Plus,
  RotateCcw,
  Sparkles,
  Trash2,
  Upload,
} from "lucide-react";
import { api, DatasetInfo, DatasetRecord, errorText } from "../../api";
import { RunningInBackground, useJob } from "../Activity";
import { useAccess } from "../Access";
import { Card } from "../Page";
import { DatasetUpload, RecordEditor } from "../DatasetUpload";
import { Badge, btn, Empty, ErrorNotice, IconButton, JsonView, Tabs, usePagination } from "../ui";
import { DatasetVersions } from "./DatasetVersions";
import { DatasetList } from "./DatasetList";
import { useAllDatasets } from "./useData";

export function DatasetView({
  selected,
  onPick,
  onRunEval,
}: {
  selected?: string;
  onPick: (name: string) => void;
  onRunEval: (promptName: string, dataset: string) => void;
}) {
  const { datasets, useCases, shapes, error, setError, load } = useAllDatasets();
  const [data, setData] = useState<any>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [dialog, setDialog] = useState<null | {
    dataset?: DatasetInfo;
    records?: DatasetRecord[];
    useCase?: string;
    name?: string;
    studio?: boolean;
  }>(null);
  const { can, canOwn } = useAccess();
  const [tab, setTab] = useState<"records" | "versions">("records");
  const [editing, setEditing] = useState(false);
  const [staged, setStaged] = useState<{ add: any[]; update: Record<string, any>; delete: string[] }>({ add: [], update: {}, delete: [] });
  const [recordEditor, setRecordEditor] = useState<null | { record?: any }>(null);
  const [note, setNote] = useState("");
  const [saving, setSaving] = useState(false);
  const [saveMsg, setSaveMsg] = useState<{ tone: string; text: string } | null>(null);
  const current = selected ? datasets?.find((d) => d.name === selected) : undefined;
  const reload = () => {
    if (!current) return;
    setData(null);
    setError(null);
    api
      .datasetRecords(current.name)
      .then(setData)
      .catch((e) => setError(e));
  };
  useEffect(() => {
    reload();
    setEditing(false);
    setTab("records");
    setStaged({ add: [], update: {}, delete: [] });
    setSaveMsg(null);
  }, [current?.name]);
  const saved = !!current && current.source !== "golden_set";
  const editable = saved && canOwn("dataset.record.edit") && (!current.golden || !!current.adopted);
  const needsAdoption = !!current && (current.source === "golden_set" || (current.golden && !current.adopted));
  const [adopting, setAdopting] = useState(false);
  const [adoptJob, setAdoptJob] = useState<string | null>(null); // adopted in the background (Q9)
  const { job: adoptRun } = useJob(adopting ? adoptJob : null);
  async function adopt() {
    setAdopting(true);
    setAdoptJob(null);
    setSaveMsg(null);
    try {
      const r = await api.adoptGolden(current!.use_case, setAdoptJob);
      setSaveMsg({
        tone: "ok",
        text: `The golden set of ${current!.use_case} is now owned in the app: v${r.version}, ${r.records} cases. Edit it like any dataset; evaluations default to it.`,
      });
      load();
      onPick(r.name);
    } catch (e) {
      setSaveMsg({ tone: "bad", text: errorText(e) });
    } finally {
      setAdopting(false);
    }
  }
  const pending = staged.add.length + Object.keys(staged.update).length + staged.delete.length;
  async function save() {
    setSaving(true);
    setSaveMsg(null);
    try {
      const r = await api.datasetChange(current!.name, {
        note,
        add: staged.add,
        update: Object.values(staged.update),
        delete: staged.delete,
        base_version: data?.version,
      });
      setSaveMsg({ tone: "ok", text: `Saved as version ${r.version}: +${r.added} added, ${r.updated} changed, −${r.removed} removed.` });
      setStaged({ add: [], update: {}, delete: [] });
      setNote("");
      setEditing(false);
      reload();
    } catch (e) {
      setSaveMsg({ tone: "bad", text: errorText(e) });
    } finally {
      setSaving(false);
    }
  }
  const rows = (data?.records ?? []).filter((r: any) => !q || JSON.stringify(r).toLowerCase().includes(q.toLowerCase()));
  // records stay loaded in full (editing, copy and consistency checks need them all); the table pages them
  const recordPage = usePagination(rows, [q, current?.name]);
  const inputKeys: string[] = data ? (Array.from(new Set(data.records.flatMap((r: any) => Object.keys(r.inputs)))) as string[]) : [];
  const uc = useCases.find((u) => u.name === current?.use_case);
  const shape = shapes.find((s) => s.name === current?.use_case);
  function copyGolden() {
    if (!current || !data) return;
    const records = data.records.map((r: any) => ({
      inputs: r.inputs,
      expectations: r.expectations,
      tags: { ...(r.tags ?? {}), case_id: r.tags?.case_id ?? r.case_id },
    }));
    setDialog({ records, useCase: current.use_case, name: "golden_copy" });
  }

  const dialogEl = dialog && (
    <DatasetUpload
      useCases={shapes}
      useCase={dialog.useCase ?? dialog.dataset?.use_case}
      dataset={dialog.dataset}
      baseVersion={dialog.dataset && data?.version}
      records={dialog.records}
      studio={dialog.studio}
      defaultName={dialog.name}
      existing={datasets ?? []}
      onClose={() => setDialog(null)}
      onDone={(name) => {
        setDialog(null);
        load();
        if (name === current?.name) reload();
        else onPick(name);
      }}
    />
  );
  if (!current)
    return (
      <>
        <DatasetList
          datasets={datasets}
          shapes={shapes}
          error={error}
          onOpen={onPick}
          onNew={can("dataset.create") ? () => setDialog({}) : undefined}
        />
        {dialogEl}
      </>
    );

  return (
    <div className="space-y-3">
      <button onClick={() => onPick("")} className={btn.back}>
        <ArrowLeft size={15} /> All golden datasets
      </button>
      <div className="min-w-0 space-y-3">
        {current && (
          <Card className="p-4">
            <div className="flex flex-wrap items-start gap-3">
              <div className="flex-1 min-w-[14rem]">
                <div className="font-medium flex items-center gap-2">
                  {current.source === "golden_set"
                    ? `${current.use_case} · golden set seed file`
                    : current.golden
                      ? `${current.use_case} · golden set`
                      : current.short_name}
                  {current.golden && current.adopted && <Badge tone="accent">Golden set · default evidence</Badge>}
                </div>
                <div className="text-xs text-muted font-mono break-all">
                  {current.source === "golden_set" ? current.path : current.name}
                </div>
                <div className="text-xs text-muted mt-1">
                  {current.source === "golden_set"
                    ? "The seed file the golden set starts from. Adopt it to own the golden set in the app: it becomes version 1 of a dataset you edit here, and evaluations default to it."
                    : current.golden && !current.adopted
                      ? "The golden set's table in Unity Catalog, kept by evaluation runs. Adopt it to own it: it becomes v1, editable and versioned, and evaluations stop overwriting it."
                      : current.golden
                        ? "Owned in the app and versioned: the default dataset for evaluations, and the evidence approvals rest on. Each run records which version it used."
                        : "Created from the app and versioned. Evaluations can run on it, and a configuration can fix one of its versions."}
                </div>
              </div>
              {needsAdoption && can("usecase.edit") && (
                <button onClick={adopt} disabled={adopting} className={btn.primary}>
                  {adopting ? <Loader2 size={14} className="animate-spin" /> : null} Adopt as owned golden set
                </button>
              )}
              {current.source === "golden_set" && can("dataset.create") && (
                <IconButton icon={Copy} label="Copy to a new golden dataset" onClick={copyGolden} disabled={!data} />
              )}
              {editable && !editing && (
                <IconButton
                  icon={Pencil}
                  label="Edit records"
                  onClick={() => {
                    setEditing(true);
                    setTab("records");
                  }}
                />
              )}
              {editable && (
                <button onClick={() => setDialog({ dataset: current })} className={btn.secondary}>
                  <Upload size={14} /> Upload more records
                </button>
              )}
              {editable && canOwn("studio.use") && (
                <button onClick={() => setDialog({ dataset: current, studio: true })} className={btn.secondary}>
                  <Sparkles size={14} /> Draft records with the studio
                </button>
              )}
              {uc?.prompt.registered && uc.can_evaluate !== false && can("eval.run") && (
                <button onClick={() => onRunEval(uc.prompt_name, saved && !current.golden ? current.name : "")} className={btn.secondary}>
                  <FlaskConical size={14} /> Evaluate on this golden dataset
                </button>
              )}
            </div>
          </Card>
        )}
        {saved && (!current.golden || !!current.adopted) && (
          <Tabs
            value={tab}
            onChange={(t) => setTab(t)}
            tabs={[
              { id: "records", label: `Records${data ? ` (${data.records.length})` : ""}` },
              {
                id: "versions",
                label: (
                  <span className="inline-flex items-center gap-1">
                    <History size={13} /> Versions{data?.version && data.version !== "unversioned" ? ` · current ${data.version}` : ""}
                  </span>
                ),
              },
            ]}
          />
        )}
        <RunningInBackground job={adoptRun && adoptRun.job_id === adoptJob ? adoptRun : null} />
        {saveMsg && (
          <div className={`text-sm rounded-lg px-3 py-2 ${saveMsg.tone === "ok" ? "bg-ok/10 text-ok" : "bg-bad/10 text-bad"}`}>
            {saveMsg.text}
          </div>
        )}
        {editing && (
          <Card className="p-3 border-accent/40 bg-accent/5 sticky top-0 z-10">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-sm font-medium">Editing</span>
              <Badge tone="ok">+{staged.add.length} new</Badge>
              <Badge tone="accent">~{Object.keys(staged.update).length} changed</Badge>
              <Badge tone="bad">−{staged.delete.length} deleted</Badge>
              <button onClick={() => setRecordEditor({})} className={btn.secondary}>
                <Plus size={14} /> Add record
              </button>
              <input
                aria-label="Change note"
                value={note}
                onChange={(e) => setNote(e.target.value)}
                placeholder="Change note (required): what changed and why"
                className="flex-1 min-w-[16rem] rounded-lg border border-line bg-bg px-3 py-1.5 text-sm"
              />
              <button onClick={save} disabled={saving || !pending || note.trim().length < 5} className={btn.primary}>
                {saving ? <Loader2 size={14} className="animate-spin" /> : null} Save as new version
              </button>
              <button
                onClick={() => {
                  setEditing(false);
                  setStaged({ add: [], update: {}, delete: [] });
                  setNote("");
                }}
                className={btn.secondary}
              >
                Discard
              </button>
            </div>
            {staged.add.length > 0 && (
              <div className="text-xs text-muted mt-2">New: {staged.add.map((r) => r.tags?.case_id ?? "(no case_id)").join(", ")}</div>
            )}
          </Card>
        )}
        {tab === "versions" && saved && current ? (
          <DatasetVersions name={current.name} />
        ) : (
          <>
            <div className="flex items-center gap-2">
              {data && <span className="text-xs text-muted">{data.records.length} cases</span>}
              <input
                value={q}
                onChange={(e) => setQ(e.target.value)}
                placeholder="Search cases"
                aria-label="Search cases"
                className="ml-auto rounded-lg border border-line bg-bg px-3 py-1.5 text-sm w-56"
              />
            </div>
            <ErrorNotice error={error} />
            {current && !data && !error && (
              <div className="text-sm text-muted">
                <Loader2 size={14} className="inline animate-spin mr-2" />
                Loading records{current.source === "unity_catalog" ? " from Unity Catalog (first load ~20 s)" : ""}…
              </div>
            )}
            {data && (
              <Card className="overflow-x-auto">
                <table className="w-full text-sm">
                  <thead className="text-xs text-muted">
                    <tr>
                      <th className="w-6">
                        <span className="sr-only">Open</span>
                      </th>
                      <th className="text-left font-medium px-3 py-2">Case</th>
                      {inputKeys.slice(0, 3).map((k) => (
                        <th key={k} className="text-left font-medium px-3 py-2 font-mono">
                          {k}
                        </th>
                      ))}
                      <th className="text-left font-medium px-3 py-2">Expectations</th>
                      {editing && <th className="px-3 py-2">Actions</th>}
                    </tr>
                  </thead>
                  <tbody>
                    {recordPage.visible.map((r: any, j: number) => {
                      const i = (recordPage.page - 1) * recordPage.size + j;
                      return (
                        <Fragment key={`${r.case_id}-${i}`}>
                          <tr
                            onClick={() => setOpen(open === `${r.case_id}-${i}` ? null : `${r.case_id}-${i}`)}
                            className="border-t border-line cursor-pointer hover:bg-sunken align-top"
                          >
                            <td className="pl-3 pt-2.5 text-muted">
                              {open === `${r.case_id}-${i}` ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                            </td>
                            <td className="px-3 py-2 font-medium whitespace-nowrap">
                              <RowButton expanded={open === `${r.case_id}-${i}`}>{r.case_id}</RowButton>
                            </td>
                            {inputKeys.slice(0, 3).map((k) => (
                              <td key={k} className="px-3 py-2 max-w-xs">
                                <div className="line-clamp-2 text-xs">
                                  {typeof r.inputs[k] === "string" ? r.inputs[k] : JSON.stringify(r.inputs[k])}
                                </div>
                              </td>
                            ))}
                            <td className="px-3 py-2">
                              <div className="flex flex-wrap gap-1">
                                {Object.keys(r.expectations).map((e) => (
                                  <Badge key={e}>
                                    {e}
                                    {Array.isArray(r.expectations[e]) ? ` (${r.expectations[e].length})` : ""}
                                  </Badge>
                                ))}
                                {staged.update[r.dataset_record_id] && <Badge tone="accent">edited</Badge>}
                                {staged.delete.includes(r.dataset_record_id) && <Badge tone="bad">will be deleted</Badge>}
                              </div>
                            </td>
                            {editing && (
                              <td className="px-3 py-2 whitespace-nowrap text-right" onClick={(e) => e.stopPropagation()}>
                                <IconButton
                                  icon={Pencil}
                                  label={`Edit ${r.case_id}`}
                                  tip="Edit"
                                  onClick={() => setRecordEditor({ record: staged.update[r.dataset_record_id] ?? r })}
                                />
                                {staged.delete.includes(r.dataset_record_id) ? (
                                  <IconButton
                                    icon={RotateCcw}
                                    label={`Undo delete of ${r.case_id}`}
                                    tip="Undo delete"
                                    onClick={() => setStaged({ ...staged, delete: staged.delete.filter((x) => x !== r.dataset_record_id) })}
                                  />
                                ) : (
                                  <IconButton
                                    icon={Trash2}
                                    danger
                                    label={`Delete ${r.case_id}`}
                                    tip="Delete: takes effect when you save the new version"
                                    onClick={() => setStaged({ ...staged, delete: [...staged.delete, r.dataset_record_id] })}
                                  />
                                )}
                              </td>
                            )}
                          </tr>
                          {open === `${r.case_id}-${i}` && (
                            <tr className="border-t border-line bg-sunken/40">
                              <td colSpan={inputKeys.slice(0, 3).length + 3} className="p-4">
                                <div className="grid lg:grid-cols-2 gap-4">
                                  <div>
                                    <div className="text-xs text-muted mb-1">Inputs (the prompt variables)</div>
                                    <JsonView value={r.inputs} className="max-h-72" />
                                  </div>
                                  <div>
                                    <div className="text-xs text-muted mb-1">Expectations (used by the rubric and judges)</div>
                                    <JsonView value={r.expectations} className="max-h-72" />
                                  </div>
                                </div>
                              </td>
                            </tr>
                          )}
                        </Fragment>
                      );
                    })}
                    {rows.length === 0 && (
                      <tr>
                        <td colSpan={6}>
                          <Empty>No cases match.</Empty>
                        </td>
                      </tr>
                    )}
                  </tbody>
                </table>
                {recordPage.control}
              </Card>
            )}
          </>
        )}
      </div>
      {recordEditor && (
        <RecordEditor
          record={recordEditor.record}
          variables={shape?.input_variables ?? []}
          outputFields={shape?.output_fields ?? []}
          onClose={() => setRecordEditor(null)}
          onSave={(rec) => {
            if (rec.dataset_record_id) setStaged({ ...staged, update: { ...staged.update, [rec.dataset_record_id]: rec } });
            else setStaged({ ...staged, add: [...staged.add, rec] });
            setRecordEditor(null);
          }}
        />
      )}
      {dialogEl}
    </div>
  );
}
