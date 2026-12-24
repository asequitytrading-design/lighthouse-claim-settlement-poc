import { useState } from "react";
import { Archive, Loader2 } from "lucide-react";
import { api, PromptVersion } from "../../api";
import { Badge, btn, ErrorNotice, Modal, statusTone } from "../ui";
import { ImpactView, useImpact } from "../Confirm";

// Retire one, several or all remaining versions; all of them retires the prompt itself (ADR-037). Nothing is deleted.
export function RetireVersionsDialog({
  name,
  versions,
  evalRuns,
  initial,
  canRetirePrompt,
  usedByAgents = [],
  onClose,
  onRetired,
}: {
  name: string;
  versions: PromptVersion[];
  evalRuns: any[];
  initial?: string;
  canRetirePrompt: boolean;
  usedByAgents?: string[];
  onClose: () => void;
  onRetired: (whole: boolean) => void;
}) {
  const active = versions.filter((v) => v.status !== "retired");
  const [picked, setPicked] = useState<string[]>(
    initial && active.some((v) => v.version === initial) ? [initial] : active.length === 1 ? [active[0].version] : [],
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const whole = picked.length > 0 && picked.length === active.length;
  const impact = useImpact(
    picked.length && !(whole && !canRetirePrompt) ? () => api.promptImpact(name, whole ? undefined : picked) : undefined,
    whole ? "all" : picked.join(),
  );
  const published = active.filter((v) => picked.includes(v.version) && v.aliases.length);
  const runs = evalRuns.filter((r) => picked.includes(String(r.prompt_version))).length;
  const blocked = !picked.length
    ? "Choose the versions to retire."
    : whole && !canRetirePrompt
      ? "Your role does not allow retiring the whole prompt; leave at least one version."
      : "";
  const toggle = (v: string) => setPicked((p) => (p.includes(v) ? p.filter((x) => x !== v) : [...p, v]));
  async function retire() {
    setBusy(true);
    setError(null);
    try {
      if (whole) await api.retirePrompt(name);
      else await api.retireVersions(name, picked);
      onRetired(whole);
    } catch (e) {
      setError(e);
      setBusy(false);
    }
  }
  const short = name.split(".").pop();
  return (
    <Modal
      title={whole ? `Retire the prompt ${short}?` : "Retire versions"}
      subtitle={short}
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose} className={btn.secondary}>
            Cancel
          </button>
          <button onClick={retire} disabled={busy || !!blocked || !impact.clear} className={btn.reject}>
            {busy ? <Loader2 size={14} className="animate-spin" /> : <Archive size={14} />}
            {whole ? " Retire prompt" : picked.length > 1 ? ` Retire ${picked.length} versions` : " Retire version"}
          </button>
        </>
      }
    >
      <div className="space-y-3 text-sm">
        <ErrorNotice error={error} compact />
        <div className="rounded-lg border border-line divide-y divide-line">
          {active.length > 1 && (
            <label className="flex items-center gap-3 px-3 py-2 cursor-pointer hover:bg-sunken">
              <input type="checkbox" checked={whole} onChange={() => setPicked(whole ? [] : active.map((v) => v.version))} />
              <span className="font-medium">All versions</span>
              <span className="text-xs text-muted">retires the prompt itself</span>
            </label>
          )}
          {versions.map((v) => {
            const done = v.status === "retired";
            return (
              <label
                key={v.version}
                className={`flex items-center gap-3 px-3 py-2 ${done ? "text-muted" : "cursor-pointer hover:bg-sunken"}`}
              >
                <input type="checkbox" disabled={done} checked={done || picked.includes(v.version)} onChange={() => toggle(v.version)} />
                <span className="font-medium">Version {v.version}</span>
                <Badge tone={statusTone(v.status)}>{v.status}</Badge>
                <span className="text-xs text-muted truncate flex-1">
                  {v.commit_message ?? ""}
                  {v.tags.lighthouse_registered_by ? ` · by ${v.tags.lighthouse_registered_by}` : ""}
                </span>
              </label>
            );
          })}
        </div>
        {blocked && picked.length > 0 && <div className="text-warn">{blocked}</div>}
        {!whole && usedByAgents.length > 0 && (
          <div className="text-xs text-muted">
            Attached to {usedByAgents.join(", ")}: versions it does not run can be retired; the whole prompt only after{" "}
            {usedByAgents.length === 1 ? "that agent is" : "those agents are"} retired or moved to another prompt.
          </div>
        )}
        {!blocked && (
          <ImpactView check={impact}>
            {whole ? (
              <p>
                The prompt <b>{short}</b> and its {active.length} remaining version{active.length === 1 ? "" : "s"} get the status{" "}
                <b>retired</b>
                {active.some((v) => v.aliases.length) ? ", and it is no longer published" : ""}. It stays in the registry, but nobody can
                edit, evaluate, test or publish it again. Retiring is final.
              </p>
            ) : (
              <p>
                Version{picked.length > 1 ? "s" : ""} {picked.join(", ")} {picked.length > 1 ? "get" : "gets"} the status <b>retired</b>
                {published.length ? "; the prompt is then no longer published" : ""}. {picked.length > 1 ? "They stay" : "It stays"} in the
                registry but {picked.length > 1 ? "are" : "is"} never offered again. Retiring is final.
              </p>
            )}
            <p className="text-muted">
              Nothing is deleted: {runs ? `${runs} evaluation run${runs === 1 ? "" : "s"}, ` : "evaluation runs, "}review decisions and
              usage stay as history.
            </p>
          </ImpactView>
        )}
      </div>
    </Modal>
  );
}
