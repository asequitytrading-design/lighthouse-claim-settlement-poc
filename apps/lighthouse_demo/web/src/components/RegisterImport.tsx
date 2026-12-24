// Model Management, Register: import a CSV file (MM9, MG-D7). Download the template, choose the file, see what each row
// would do, import the rows without a fault in one step, download the result. The server checks every row with the rules
// of the form; a row marked allowed waits for the model council unless a council member imports it. A file never
// rejects, withdraws or deletes.
import { Download, FileUp, Loader2, Upload } from "lucide-react";
import { useId, useState } from "react";
import { api, RegisterImportResult, RegisterImportRow } from "../api";
import { announce } from "./a11y";
import { Badge, btn, ErrorNotice, Modal, usePagination } from "./ui";

const th = "text-left font-medium px-3 py-2";
const td = "px-3 py-2 align-top";
const TONE: Record<string, string> = {
  add: "ok",
  update: "accent",
  unchanged: "muted",
  "approval to confirm": "warn",
  fault: "bad",
  added: "ok",
  updated: "accent",
  "waits for confirmation": "warn",
  "not imported": "bad",
};

export const summaryLine = (r: RegisterImportResult) => {
  const { add, update, unchanged, to_confirm, faults } = r.summary;
  const parts = [
    add && `${add} to add`,
    update && `${update} to update`,
    to_confirm && `${to_confirm} ${to_confirm === 1 ? "approval" : "approvals"} for the council to confirm`,
    unchanged && `${unchanged} unchanged`,
    faults && `${faults} with a fault`,
  ].filter(Boolean);
  return parts.length ? parts.join(", ") : "Nothing in the file";
};
export const doneLine = (r: RegisterImportResult) => {
  const n = (what: RegisterImportRow["applied"]) => r.rows.filter((x) => x.applied === what).length;
  const parts = [
    n("added") && `${n("added")} added`,
    n("updated") && `${n("updated")} updated`,
    n("waits for confirmation") && `${n("waits for confirmation")} waiting for the council to confirm`,
    n("unchanged") && `${n("unchanged")} unchanged`,
    n("not imported") && `${n("not imported")} not imported`,
  ].filter(Boolean);
  return parts.join(", ") || "Nothing was imported";
};

export function downloadCsv(name: string, text: string) {
  const url = URL.createObjectURL(new Blob([text], { type: "text/csv;charset=utf-8" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function Rows({ rows, applied }: { rows: RegisterImportRow[]; applied: boolean }) {
  const { visible, control } = usePagination(rows);
  return (
    <div className="rounded-lg border border-line overflow-x-auto">
      <table className="w-full text-sm">
        <caption className="sr-only">
          {applied ? "What happened to each row of the file" : "What would happen to each row of the file"}
        </caption>
        <thead className="text-xs text-muted border-b border-line">
          <tr>
            {["Row", "Model", "Versions", applied ? "Result" : "Outcome", "Status after"].map((h) => (
              <th key={h} scope="col" className={th}>
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {visible.map((r) => {
            const label = applied ? (r.applied ?? r.outcome) : r.outcome;
            return (
              <tr key={r.row} className="border-b border-line last:border-0">
                <td className={`${td} tabular-nums text-muted`}>{r.row}</td>
                <td className={td}>
                  <div className="font-medium">{r.model || "–"}</div>
                  <div className="text-xs text-muted">{r.provider || "–"}</div>
                </td>
                <td className={`${td} whitespace-nowrap`}>{r.versions || <span className="text-muted">no version</span>}</td>
                <td className={td}>
                  <Badge tone={TONE[label] ?? "muted"}>{label}</Badge>
                  {r.fault && <p className="mt-1 text-xs text-muted">{r.fault}</p>}
                </td>
                <td className={`${td} whitespace-nowrap`}>
                  {r.status ? r.status === "to_confirm" ? "approval to confirm" : r.status : <span className="text-muted">–</span>}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      {control}
    </div>
  );
}

export function RegisterImport({ onClose, onDone }: { onClose: () => void; onDone: (text: string) => void }) {
  const ids = { file: useId(), hint: useId() };
  const [file, setFile] = useState<File | null>(null);
  const [result, setResult] = useState<RegisterImportResult | null>(null);
  const [applied, setApplied] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const step = applied ? 3 : result ? 2 : 1;

  const choose = async (f: File) => {
    setBusy(true);
    setError(null);
    setFile(f);
    try {
      const checked = await api.importRegister(f, true);
      setResult(checked);
      announce(`${f.name} checked: ${summaryLine(checked)}`);
    } catch (e) {
      setError(e);
      setFile(null);
    }
    setBusy(false);
  };
  const apply = async () => {
    if (!file) return;
    setBusy(true);
    setError(null);
    try {
      const done = await api.importRegister(file, false);
      setResult(done);
      setApplied(true);
      announce(doneLine(done));
    } catch (e) {
      setError(e);
    }
    setBusy(false);
  };
  const back = () => {
    setResult(null);
    setFile(null);
    setError(null);
  };
  const todo = result ? result.summary.add + result.summary.update + result.summary.to_confirm : 0;
  const finish = () => (applied && result ? onDone(`Register imported from a file: ${doneLine(result)}`) : onClose());

  return (
    <Modal
      wide
      title="Import models from a file"
      subtitle={`Step ${step} of 3: ${["choose the file", "check what will happen", "the result"][step - 1]}.`}
      onClose={finish}
      footer={
        step === 1 ? (
          <button onClick={onClose} className={btn.secondary}>
            Cancel
          </button>
        ) : step === 2 ? (
          <>
            <button onClick={back} className={btn.back}>
              Choose another file
            </button>
            <button onClick={apply} disabled={busy || todo === 0} className={btn.primary}>
              {busy ? <Loader2 size={14} className="animate-spin" /> : <Upload size={14} />}{" "}
              {todo === 1 ? "Import 1 row" : `Import ${todo} rows`}
            </button>
          </>
        ) : (
          <>
            <button onClick={() => downloadCsv("model-register-result.csv", result!.csv)} className={btn.secondary}>
              <Download size={14} /> Download result
            </button>
            <button onClick={finish} className={btn.primary}>
              Done
            </button>
          </>
        )
      }
    >
      <div className="space-y-3 text-sm">
        {step === 1 && (
          <ol className="list-decimal pl-5 space-y-3">
            <li>
              <a
                href="/api/platform/model-register/template"
                download="model-register-template.csv"
                className={`${btn.secondary} !inline-flex`}
              >
                <Download size={14} /> Download template
              </a>
              <p className="text-xs text-muted mt-1">
                One model per row. Put several platforms or uses in one cell with a semicolon, for example <b>app;judge</b>. Dates as
                2027-03-31; leave a date empty, or write Not announced or Not listed, when it is unknown. Status is proposed, or allowed
                with the approval&apos;s reference. Up to 500 models and 256 KB, saved as CSV UTF-8.
              </p>
            </li>
            <li>
              <label htmlFor={ids.file} className={`${btn.primary} cursor-pointer`}>
                {busy ? <Loader2 size={14} className="animate-spin" /> : <FileUp size={14} />} Choose file
              </label>
              <input
                id={ids.file}
                type="file"
                accept=".csv,text/csv"
                className="sr-only"
                aria-describedby={ids.hint}
                disabled={busy}
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  e.target.value = "";
                  if (f) choose(f);
                }}
              />
              <p id={ids.hint} className="text-xs text-muted mt-1">
                Nothing is imported yet: you see what each row would do first. A file adds and updates models; it never rejects, withdraws
                or deletes one, and models missing from it stay as they are.
              </p>
            </li>
          </ol>
        )}
        {step >= 2 && result && (
          <>
            <p role="status" className="font-medium">
              {step === 2 ? `${file?.name ?? "The file"}: ${summaryLine(result)}` : doneLine(result)}
            </p>
            {step === 2 && result.summary.to_confirm > 0 && (
              <p className="text-xs text-muted">
                Rows marked allowed wait for the model council to confirm them; until then the model is not allowed.
              </p>
            )}
            {step === 2 && result.summary.faults > 0 && (
              <p className="text-xs text-muted">
                Rows with a fault are skipped. Correct them in the file and choose it again, or import the rest now.
              </p>
            )}
            <Rows rows={result.rows} applied={applied} />
          </>
        )}
        <ErrorNotice error={error} compact />
      </div>
    </Modal>
  );
}
