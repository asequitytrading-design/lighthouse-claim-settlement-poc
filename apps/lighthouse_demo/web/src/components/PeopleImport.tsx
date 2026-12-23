// Add people from a CSV file (item UM3): download the template, choose the file, see what each row would do, add the
// rows without a fault, download the result. The server checks every row with the rules of "Add person" and keeps
// nothing of the file; the person never picks an organization (UM-D1).
import { Download, FileUp, Loader2, UserPlus } from "lucide-react";
import { useId, useState } from "react";
import { access, ImportResult, ImportRow, Org, RoleInfo } from "../api";
import { announce } from "./a11y";
import { RunningInBackground, useJob } from "./Activity";
import { Badge, btn, ErrorNotice, Modal, usePagination } from "./ui";

const th = "text-left font-medium px-3 py-2";
const td = "px-3 py-2 align-top";
const TONE: Record<string, string> = {
  add: "ok",
  "update roles": "accent",
  unchanged: "muted",
  fault: "bad",
  added: "ok",
  "roles added": "accent",
  "not added": "bad",
};

const summaryLine = (r: ImportResult) => {
  const { add, update, unchanged, faults } = r.summary;
  const parts = [
    add && `${add} to add`,
    update && `${update} to get more roles`,
    unchanged && `${unchanged} unchanged`,
    faults && `${faults} with a fault`,
  ].filter(Boolean);
  return parts.length ? parts.join(", ") : "Nothing in the file";
};
const doneLine = (r: ImportResult) => {
  const n = (what: ImportRow["applied"]) => r.rows.filter((x) => x.applied === what).length;
  const parts = [
    n("added") && `${n("added")} added`,
    n("roles added") && `${n("roles added")} with more roles`,
    n("unchanged") && `${n("unchanged")} unchanged`,
    n("not added") && `${n("not added")} not added`,
  ].filter(Boolean);
  return parts.join(", ") || "Nothing was added";
};

function download(name: string, text: string) {
  const url = URL.createObjectURL(new Blob([text], { type: "text/csv;charset=utf-8" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function Rows({ rows, applied }: { rows: ImportRow[]; applied: boolean }) {
  const { visible, control } = usePagination(rows);
  return (
    <div className="rounded-lg border border-line overflow-x-auto">
      <table className="w-full text-sm">
        <caption className="sr-only">
          {applied ? "What happened to each row of the file" : "What would happen to each row of the file"}
        </caption>
        <thead className="text-xs text-muted border-b border-line">
          <tr>
            <th scope="col" className={th}>
              Row
            </th>
            <th scope="col" className={th}>
              E-mail
            </th>
            <th scope="col" className={th}>
              Name
            </th>
            <th scope="col" className={th}>
              Roles
            </th>
            <th scope="col" className={th}>
              {applied ? "Result" : "Outcome"}
            </th>
          </tr>
        </thead>
        <tbody>
          {visible.map((r) => {
            const label = applied ? (r.applied ?? r.outcome) : r.outcome;
            return (
              <tr key={r.row} className="border-b border-line last:border-0">
                <td className={`${td} tabular-nums text-muted`}>{r.row}</td>
                <td className={`${td} break-all`}>{r.email || "–"}</td>
                <td className={td}>{r.display_name || "–"}</td>
                <td className={`${td} text-muted`}>{r.roles.split(";").join(", ") || "–"}</td>
                <td className={td}>
                  <Badge tone={TONE[label] ?? "muted"}>{label}</Badge>
                  {r.fault && <span className="ml-2 text-xs text-muted">{r.fault}</span>}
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

export function PeopleImport({
  org,
  roles,
  onClose,
  onDone,
}: {
  org: Org;
  roles: RoleInfo[];
  onClose: () => void;
  onDone: (text: string) => void;
}) {
  const ids = { file: useId(), hint: useId() };
  const [file, setFile] = useState<File | null>(null);
  const [result, setResult] = useState<ImportResult | null>(null);
  const [applied, setApplied] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [jobId, setJobId] = useState<string | null>(null); // a large file applied in the background (Q9)
  const { job } = useJob(busy ? jobId : null);
  const step = applied ? 3 : result ? 2 : 1;
  const allowed = roles.map((r) => r.name).join(", ");

  const choose = async (f: File) => {
    setBusy(true);
    setError(null);
    setFile(f);
    try {
      const checked = await access.importPeople(org.org_id, f, true);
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
      setJobId(null);
      const done = await access.importPeople(org.org_id, file, false, setJobId);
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
  const todo = result ? result.summary.add + result.summary.update : 0;
  const finish = () => (applied && result ? onDone(`People added from a file: ${doneLine(result)}`) : onClose());

  return (
    <Modal
      wide
      title="Add people from a file"
      subtitle={`${org.name}. Step ${step} of 3: ${["choose the file", "check what will happen", "the result"][step - 1]}.`}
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
              {busy ? <Loader2 size={14} className="animate-spin" /> : <UserPlus size={14} />}{" "}
              {todo === 1 ? "Add 1 person" : `Add ${todo} people`}
            </button>
          </>
        ) : (
          <>
            <button onClick={() => download("people-result.csv", result!.csv)} className={btn.secondary}>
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
          <>
            <ol className="list-decimal pl-5 space-y-3">
              <li>
                <a href="/api/access/people/template.csv" download="people-template.csv" className={`${btn.secondary} !inline-flex`}>
                  <Download size={14} /> Download template
                </a>
                <p className="text-xs text-muted mt-1">
                  Columns: e-mail, name and roles. Put several roles in one cell with a semicolon, for example <b>developer;reviewer</b>.
                  Roles you can use: {allowed}. Up to 500 people and 256 KB, saved as CSV UTF-8.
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
                  Nothing is added yet: you see what each row would do first. People join {org.name} and can sign in with single sign-on
                  right away; a file cannot give platform roles or add people of another organization.
                </p>
              </li>
            </ol>
          </>
        )}
        {step >= 2 && result && (
          <>
            <p role="status" className="font-medium">
              {step === 2 ? `${file?.name ?? "The file"}: ${summaryLine(result)}` : doneLine(result)}
            </p>
            {step === 2 && result.summary.faults > 0 && (
              <p className="text-xs text-muted">
                Rows with a fault are skipped. Correct them in the file and upload it again, or add the rest now.
              </p>
            )}
            <Rows rows={result.rows} applied={applied} />
          </>
        )}
        <RunningInBackground job={job && job.job_id === jobId ? job : null} />
        <ErrorNotice error={error} compact />
      </div>
    </Modal>
  );
}
