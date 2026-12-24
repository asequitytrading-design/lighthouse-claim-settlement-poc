import { head } from "../a11y";
import { ReactNode, useState } from "react";
import { ExternalLink, Loader2, Pencil, Search } from "lucide-react";
import { api, Experiment, ExperimentList, fmt } from "../../api";
import { Card } from "../Page";
import { Badge, btn, Empty, ErrorNotice, IconButton, InfoButton, Modal, Pagination, usePageState } from "../ui";
import { KIND } from "./shared";
import { useExperiments } from "./useData";

const ExperimentLink = ({ url, children }: { url?: string | null; children: ReactNode }) =>
  url ? (
    <a
      href={url}
      target="_blank"
      rel="noreferrer"
      onClick={(e) => e.stopPropagation()}
      className="inline-flex items-center gap-1 text-accent underline underline-offset-2 hover:no-underline"
    >
      {children} <ExternalLink size={12} />
    </a>
  ) : (
    <>{children}</>
  );

// Every experiment of the workspace, for superadmins and Platform Team org admins: give one a label,
// or assign it to an organization, where it becomes a use case. Paged and searched on the server.
export function ExperimentsTable({ onChanged }: { onChanged: () => void }) {
  const [q, setQ] = useState("");
  const pager = usePageState([q]);
  const [editing, setEditing] = useState<Experiment | null>(null);
  const [round, setRound] = useState(0);
  const { data, error } = useExperiments(q, pager, round);
  const orgName = (id: string) => data?.orgs.find((o) => o.org_id === id)?.name ?? id;
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative max-w-full">
          <Search size={14} className="absolute left-2.5 top-2.5 text-muted" />
          <input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Search experiments"
            aria-label="Search experiments"
            className="rounded-lg border border-line bg-bg pl-8 pr-3 py-1.5 text-sm w-64"
          />
        </div>
        <InfoButton label="About experiments">
          Every MLflow experiment in the workspace. Assign one to an organization to make it a use case there.
        </InfoButton>
      </div>
      <ErrorNotice error={error} />
      <Card className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="text-xs text-muted">
            <tr>
              {["Experiment", "Type", "Organization", "Last change", "Actions"].map((h) => (
                <th key={h} className="text-left font-medium px-3 py-2 whitespace-nowrap">
                  {head(h)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {data == null && !error && (
              <tr>
                <td colSpan={5} className="px-3 py-3 text-muted">
                  <Loader2 size={14} className="inline animate-spin mr-2" />
                  Loading experiments…
                </td>
              </tr>
            )}
            {data?.experiments.map((e) => (
              <tr key={e.experiment_id} className="border-t border-line">
                <td className="px-3 py-2">
                  <div className="font-medium">{e.label ?? e.name}</div>
                  <div className="text-xs text-muted">
                    <ExperimentLink url={e.url}>{e.label ? e.name : `ID ${e.experiment_id}`}</ExperimentLink>
                  </div>
                </td>
                <td className="px-3 py-2">
                  <Badge tone={e.kind === "spec" || e.managed ? "accent" : "muted"}>{e.managed ? "use case" : KIND[e.kind]}</Badge>
                </td>
                <td className="px-3 py-2 whitespace-nowrap">
                  {e.managed ? (
                    orgName(e.org_id)
                  ) : (
                    <span className="text-xs text-muted">{e.kind === "external" ? "not assigned" : "–"}</span>
                  )}
                </td>
                <td className="px-3 py-2 whitespace-nowrap text-xs text-muted">
                  {e.updated_ms ? fmt.when(new Date(e.updated_ms).toISOString()) : "–"}
                </td>
                <td className="px-3 py-2 text-right">
                  {e.assignable && (
                    <IconButton
                      icon={Pencil}
                      label={`Edit the label or organization of ${e.label ?? e.name}`}
                      tip="Edit label or organization"
                      onClick={() => setEditing(e)}
                    />
                  )}
                </td>
              </tr>
            ))}
            {data && data.total === 0 && (
              <tr>
                <td colSpan={5}>
                  <Empty>No experiments match.</Empty>
                </td>
              </tr>
            )}
          </tbody>
        </table>
        <Pagination total={data?.total ?? 0} page={pager.page} size={pager.size} onPage={pager.setPage} onSize={pager.setSize} />
      </Card>
      {data?.truncated && (
        <div className="text-xs text-muted">Only the most recently changed experiments are listed; this workspace has more.</div>
      )}
      {editing && data && (
        <AssignExperiment
          experiment={editing}
          orgs={data.orgs}
          onClose={() => setEditing(null)}
          onDone={() => {
            setEditing(null);
            setRound((n) => n + 1);
            onChanged();
          }}
        />
      )}
    </div>
  );
}

function AssignExperiment({
  experiment: e,
  orgs,
  onClose,
  onDone,
}: {
  experiment: Experiment;
  orgs: ExperimentList["orgs"];
  onClose: () => void;
  onDone: () => void;
}) {
  const before = e.managed ? e.org_id : "";
  const [label, setLabel] = useState(e.label ?? "");
  const [org, setOrg] = useState(before);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const changed = label.trim() !== (e.label ?? "") || org !== before;
  const save = async () => {
    setBusy(true);
    setError(null);
    try {
      if (label.trim() !== (e.label ?? "")) await api.labelExperiment(e.experiment_id, label.trim());
      if (org !== before) await (org ? api.assignExperiment(e.experiment_id, org) : api.unassignExperiment(e.experiment_id));
      onDone();
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  };
  return (
    <Modal
      title="Label or assign experiment"
      subtitle={e.name}
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose} className={btn.secondary}>
            Cancel
          </button>
          <button onClick={save} disabled={busy || !changed} className={btn.primary}>
            {busy && <Loader2 size={14} className="animate-spin" />} Save changes
          </button>
        </>
      }
    >
      <div className="space-y-4 text-sm">
        <ErrorNotice error={error} compact />
        <label className="block">
          <span className="text-xs text-muted">Label (shown instead of the experiment name)</span>
          <input
            value={label}
            maxLength={100}
            onChange={(x) => setLabel(x.target.value)}
            className="mt-1 w-full rounded-lg border border-line bg-bg px-3 py-1.5"
          />
        </label>
        <label className="block">
          <span className="text-xs text-muted">Organization</span>
          <select
            value={org}
            onChange={(x) => setOrg(x.target.value)}
            className="mt-1 w-full rounded-lg border border-line bg-bg px-3 py-1.5"
          >
            <option value="">Not assigned (administrators only)</option>
            {orgs.map((o) => (
              <option key={o.org_id} value={o.org_id}>
                {o.name}
              </option>
            ))}
          </select>
        </label>
        <div className="text-xs text-muted">
          Members of the organization see the experiment on their Use cases page. The experiment itself is not changed in MLflow.
        </div>
      </div>
    </Modal>
  );
}
