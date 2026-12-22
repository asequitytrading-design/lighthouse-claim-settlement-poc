// Job limits (X-68, ADR-051): superadmins change how many background jobs run and wait at once, for every
// organization. An empty value is the deployment's; a save applies in the app at once and in every worker within
// seconds; a worker's size when it next starts. The API checks jobs.limits.manage; this page only offers it.
import { useCallback, useEffect, useState } from "react";
import { Gauge, Layers, Loader2, Pencil, RotateCcw, Save, Server } from "lucide-react";
import { ApiError, JobLimitRow, JobLimitValues, jobs } from "../api";
import Page, { Card } from "./Page";
import { Badge, btn, Empty, ErrorNotice, IconButton, Modal, Stat, usePagination } from "./ui";

const th = "text-left font-medium px-3 py-2 whitespace-nowrap";
const td = "px-3 py-2 align-top";
const input = "mt-1 w-full rounded-lg border border-line bg-bg px-3 py-1.5 text-sm";

type Field = keyof JobLimitValues;
const FIELDS: { key: Field; label: string; help: string }[] = [
  { key: "per_person", label: "Running at once per person", help: "1 to 100" },
  { key: "per_org", label: "Running at once per organization", help: "1 to 1000" },
  { key: "queued_per_person", label: "Waiting per person", help: "1 to 1000" },
];
const WORKER: { key: Field; label: string; help: string } = {
  key: "max_concurrent",
  label: "Jobs one worker runs at once",
  help: "1 to 256; applies when a worker next starts",
};

/** The value that counts now, and whether it was set in the app. */
function shown(row: JobLimitRow, key: Field): { value: number | null | undefined; saved: boolean } {
  const saved = row.saved[key];
  if (saved != null) return { value: saved, saved: true };
  return { value: (row.in_force ?? row.deployment)[key] ?? row.deployment[key], saved: false };
}

function Cell({ row, field }: { row: JobLimitRow; field: Field }) {
  const { value, saved } = shown(row, field);
  return (
    <td className={td}>
      <span className="tabular-nums">{value ?? "–"}</span>
      {saved && (
        <span className="ml-2" title={`Set in the app; the deployment's value is ${row.deployment[field] ?? "–"}`}>
          <Badge tone="accent">set here</Badge>
        </span>
      )}
    </td>
  );
}

export function JobLimitsPage() {
  const [data, setData] = useState<{ editable: boolean; kinds: JobLimitRow[] } | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [editing, setEditing] = useState<JobLimitRow | null>(null);
  const load = useCallback(() => {
    jobs
      .limits()
      .then(setData)
      .catch((e) => {
        setError(e);
        setData({ editable: false, kinds: [] });
      });
  }, []);
  useEffect(load, [load]);
  const rows = data?.kinds ?? [];
  const pager = usePagination(rows);
  const every = rows.find((r) => r.kind === "*");
  const changed = rows.filter((r) => Object.values(r.saved).some((v) => v != null)).length;
  return (
    <Page
      title="Job limits"
      subtitle="How many background jobs run and wait at once"
      info={
        <>
          <p>These limits hold for every organization. A job type takes its own value first, then the value for every job type.</p>
          <p className="mt-2">
            An empty value uses the deployment's. A change applies at once here and in every worker within seconds; the size of a worker
            applies when it next starts.
          </p>
        </>
      }
    >
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 mb-4">
        <Stat label="Job types" value={Math.max(0, rows.length - 1)} icon={Layers} />
        <Stat
          label="Set here"
          value={changed}
          note={changed ? "the others use the deployment's" : "all use the deployment's"}
          icon={Gauge}
        />
        <Stat
          label="Worker size"
          value={every ? (every.saved.max_concurrent ?? every.deployment.max_concurrent ?? "–") : "–"}
          note="jobs one worker runs at once"
          icon={Server}
        />
      </div>
      <Card>
        <ErrorNotice error={error} className="m-3" compact />
        {data && !data.editable && !error && (
          <p className="m-3 text-sm text-muted">This environment's job limits come from its deployment and cannot be changed here.</p>
        )}
        {data === null ? (
          <div className="p-6 grid place-items-center text-muted">
            <Loader2 size={16} className="animate-spin" />
          </div>
        ) : rows.length === 0 ? (
          <Empty>No job types.</Empty>
        ) : (
          <>
            <table className="w-full text-sm">
              <thead className="text-xs text-muted border-b border-line">
                <tr>
                  <th className={th}>Job type</th>
                  <th className={th}>Running per person</th>
                  <th className={th}>Running per organization</th>
                  <th className={th}>Waiting per person</th>
                  <th className={th}>Actions</th>
                </tr>
              </thead>
              <tbody>
                {pager.visible.map((row) => (
                  <tr key={row.kind} className="border-b border-line last:border-0">
                    <td className={td}>
                      <div className="font-medium">{row.label}</div>
                      <div className="text-xs text-muted">{row.kind === "*" ? "the value when a job type has none" : row.kind}</div>
                    </td>
                    <Cell row={row} field="per_person" />
                    <Cell row={row} field="per_org" />
                    <Cell row={row} field="queued_per_person" />
                    <td className={td}>
                      <IconButton
                        icon={Pencil}
                        label={`Edit limits of ${row.label}`}
                        disabled={!data.editable}
                        blocked={data.editable ? undefined : "Set by the deployment in this environment"}
                        onClick={() => setEditing(row)}
                      />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            {pager.control}
          </>
        )}
      </Card>
      {editing && (
        <EditLimits
          row={editing}
          onClose={() => setEditing(null)}
          onSaved={(next) => {
            setData(next);
            setEditing(null);
          }}
        />
      )}
    </Page>
  );
}

function EditLimits({
  row,
  onClose,
  onSaved,
}: {
  row: JobLimitRow;
  onClose: () => void;
  onSaved: (next: { editable: boolean; kinds: JobLimitRow[] }) => void;
}) {
  const fields = row.kind === "*" ? [...FIELDS, WORKER] : FIELDS;
  const [values, setValues] = useState<Record<string, string>>(() =>
    Object.fromEntries(fields.map((f) => [f.key, row.saved[f.key] != null ? String(row.saved[f.key]) : ""])),
  );
  const [busy, setBusy] = useState<"save" | "reset" | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [wrong, setWrong] = useState<Record<string, string>>({});
  const send = async (which: "save" | "reset") => {
    setBusy(which);
    setError(null);
    setWrong({});
    const body: JobLimitValues = Object.fromEntries(
      fields.map((f) => [f.key, which === "reset" || values[f.key].trim() === "" ? null : Number(values[f.key])]),
    );
    try {
      onSaved(await jobs.saveLimits(row.kind, body));
    } catch (e) {
      if (e instanceof ApiError && e.status === 422) {
        try {
          const d = JSON.parse(e.detail); // the values to correct, by field; nothing was changed
          if (d.fields) {
            setWrong(d.fields);
            setBusy(null);
            return;
          }
        } catch {
          /* a notice */
        }
      }
      setError(e);
      setBusy(null);
    }
  };
  return (
    <Modal
      title={`Edit limits of ${row.label}`}
      subtitle="Leave a value empty to use the deployment's"
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose} className={btn.secondary}>
            Cancel
          </button>
          <button onClick={() => send("reset")} disabled={!!busy} className={btn.secondary}>
            {busy === "reset" ? <Loader2 size={14} className="animate-spin" /> : <RotateCcw size={14} />} Use deployment values
          </button>
          <button onClick={() => send("save")} disabled={!!busy} className={btn.primary}>
            {busy === "save" ? <Loader2 size={14} className="animate-spin" /> : <Save size={14} />} Save limits
          </button>
        </>
      }
    >
      <div className="space-y-3">
        <ErrorNotice error={error} compact />
        {Object.keys(wrong).length > 0 && (
          <p role="alert" className="text-sm text-bad">
            Some values need attention. Nothing was changed.
          </p>
        )}
        {fields.map((f) => {
          const id = `limit-${f.key}`;
          const hint = `${f.help}; the deployment's is ${row.deployment[f.key] ?? "–"}`;
          return (
            <label key={f.key} htmlFor={id} className="block text-sm">
              {f.label}
              <input
                id={id}
                className={input}
                inputMode="numeric"
                value={values[f.key]}
                placeholder={String(row.deployment[f.key] ?? "")}
                aria-invalid={!!wrong[f.key]}
                aria-describedby={`${id}-hint`}
                onChange={(e) => setValues({ ...values, [f.key]: e.target.value })}
              />
              <span id={`${id}-hint`} className={`block text-xs mt-1 ${wrong[f.key] ? "text-bad" : "text-muted"}`}>
                {wrong[f.key] ? `Needs attention: ${wrong[f.key]}` : hint}
              </span>
            </label>
          );
        })}
      </div>
    </Modal>
  );
}
