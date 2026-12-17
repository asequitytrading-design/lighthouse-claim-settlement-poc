// Model catalog (ADR-040): every model with the alias it is chosen by. Role, status, route and price come from the
// catalog and rate card (read-only here); the alias, display name and description are edited by admins, saved as a
// new version in <mkt>.model_alias (who and when) and in config/model_aliases.yaml. Agents, the Playground and
// evaluations accept the alias wherever they take a model.
import { useEffect, useState } from "react";
import { History, Loader2, Pencil, Search } from "lucide-react";
import { AliasVersion, api, ApiError, CatalogModel, fmt } from "../api";
import Page, { Card } from "./Page";
import { STATUS_TONE, useUsage } from "./PlatformPages";
import { Badge, btn, Empty, ErrorNotice, Modal, Stat, usePagination } from "./ui";

const th = "text-left font-medium px-3 py-2 whitespace-nowrap";
const td = "px-3 py-2 align-top";

export default function ModelCatalogPage() {
  const [data, setData] = useState<Awaited<ReturnType<typeof api.modelCatalog>> | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [query, setQuery] = useState("");
  const [editing, setEditing] = useState<CatalogModel | null>(null);
  const [history, setHistory] = useState<CatalogModel | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const usage = useUsage();
  const load = () => api.modelCatalog().then((d) => { setData(d); setError(null); }).catch(setError);
  useEffect(() => { load(); }, []);
  const q = query.trim().toLowerCase();
  const rows = (data?.models ?? []).filter((m) => !q || [m.key, m.alias, m.display_name, m.family, m.provider]
    .filter(Boolean).join(" ").toLowerCase().includes(q));
  const { visible, control } = usePagination(rows, [query]);
  const models = data?.models ?? [];
  return (
    <Page title="Model catalog" subtitle="Every model and the alias it is chosen by"
          info={<><span className="block">Agents, the Playground and evaluations accept a model's alias wherever they take a model.</span>
            <span className="block">Role, status, route and price come from the platform administrators' catalog; admins set the alias, name and description.</span></>}>
      <ErrorNotice error={error ?? data?.notice} className="mb-3" />
      <ErrorNotice error={usage.error} compact className="mb-3" />
      {notice && <div className="rounded-xl border border-ok/40 bg-ok/10 px-4 py-2.5 mb-4 text-sm">{notice}</div>}
      {data == null && error == null && <Card className="p-4 text-sm text-muted">Loading models…</Card>}
      {data && (
        <>
          <div className="grid grid-cols-3 gap-3 mb-4">
            <Stat label="Models" value={models.length} />
            <Stat label="With an alias" value={models.filter((m) => m.alias).length} />
            <Stat label="Routed here" value={models.filter((m) => m.routed).length} />
          </div>
          <div className="flex flex-wrap items-center gap-3 mb-3">
            <div className="relative w-full max-w-sm">
              <Search size={14} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-muted" />
              <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search by alias, model or provider" aria-label="Search by alias, model or provider"
                     className="w-full rounded-lg border border-line bg-panel pl-8 pr-3 py-1.5 text-sm outline-none focus:border-accent/60" />
            </div>
          </div>
          <Card className="overflow-hidden">
            {rows.length === 0 ? <Empty>No model matches the search.</Empty> : (
              <div className="overflow-x-auto scrollbar-thin"><table className="w-full text-sm">
                <thead className="text-xs text-muted"><tr>
                  <th className={th}>Alias</th><th className={th}>Model</th><th className={th}>Role</th><th className={th}>Status</th>
                  <th className={th}>Gateway route</th><th className={th}>Price per 1M tokens (in · out)</th><th className={th}>Calls, 7 d</th>
                  <th className={th}>Last change</th><th className={`${th} text-right`}><span className="sr-only">Actions</span></th></tr></thead>
                <tbody>{visible.map((m) => {
                  const u = usage.byModel[m.key];
                  return (
                    <tr key={m.key} className="border-t border-line">
                      <td className={`${td} whitespace-nowrap`}>{m.alias ? <span className="font-medium">{m.alias}</span> : <span className="text-muted">–</span>}
                        {m.description && <div className="text-xs text-muted max-w-[16rem] truncate" title={m.description}>{m.description}</div>}</td>
                      <td className={`${td} whitespace-nowrap`}>
                        <div className="font-medium flex items-center gap-1.5">{m.display_name ?? m.key}
                          {m.default_app && <Badge tone="accent">app default</Badge>}{m.default_judge && <Badge tone="accent">judge default</Badge>}</div>
                        <div className="text-xs text-muted">{[m.display_name ? m.key : null, m.family, m.provider].filter(Boolean).join(" · ") || m.task}</div>
                      </td>
                      <td className={td}>{m.roles.length ? m.roles.join(", ") : m.task}</td>
                      <td className={td}><Badge tone={STATUS_TONE[m.status] ?? "warn"}>{m.status}</Badge></td>
                      <td className={`${td} whitespace-nowrap`}>{m.route ?? <span className="text-muted">not routed here</span>}
                        {m.upstream_model && <div className="text-xs text-muted">pinned: {m.upstream_model}</div>}</td>
                      <td className={`${td} whitespace-nowrap`}>{m.input_usd_per_1m == null ? <span className="text-muted">no rate</span>
                        : <span title={`${m.price_source ?? ""} from ${m.price_from ?? "–"}`}>${m.input_usd_per_1m} · ${m.output_usd_per_1m}</span>}</td>
                      <td className={`${td} whitespace-nowrap`}>{u ? <>{fmt.int(u.calls)}{u.errors > 0 && <span className="text-bad"> · {u.errors} err</span>}</> : <span className="text-muted">{usage.loaded ? "0" : "–"}</span>}</td>
                      <td className={`${td} whitespace-nowrap text-xs text-muted`}>{m.updated_at ? <>{fmt.when(m.updated_at)}<div>by {m.updated_by}</div></> : "–"}</td>
                      <td className={`${td} text-right whitespace-nowrap`}>
                        <div className="inline-flex gap-2">
                          {m.updated_at && <button onClick={() => setHistory(m)} className={btn.secondary}><History size={14} /> History</button>}
                          {data.can_edit && <button onClick={() => setEditing(m)} className={btn.secondary}><Pencil size={14} /> Edit</button>}
                        </div>
                      </td>
                    </tr>
                  );
                })}</tbody>
              </table></div>
            )}
            {rows.length > 0 && <div className="px-3 pb-2">{control}</div>}
          </Card>
        </>
      )}
      {editing && <EditAlias model={editing} onClose={() => setEditing(null)}
                             onSaved={(file) => { setEditing(null); load();
                               setNotice(file === "written" || file === "unchanged" ? `Saved ${editing.key}.`
                                 : `Saved ${editing.key}. The configuration file could not be written here (${file}); ask a platform administrator to export it.`); }} />}
      {history && <AliasHistory model={history} onClose={() => setHistory(null)} />}
    </Page>
  );
}

function EditAlias({ model, onClose, onSaved }: { model: CatalogModel; onClose: () => void; onSaved: (file: string) => void }) {
  const [alias, setAlias] = useState(model.alias ?? "");
  const [name, setName] = useState(model.display_name ?? "");
  const [description, setDescription] = useState(model.description ?? "");
  const [fields, setFields] = useState<Record<string, string>>({});
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true); setError(null); setFields({});
    try {
      const r = await api.editModelAlias(model.key, { alias: alias.trim() || null, display_name: name.trim() || null, description: description.trim() || null });
      onSaved(r.file);
    } catch (e) {
      if (e instanceof ApiError) { try { const d = JSON.parse(e.detail); if (d.fields) { setFields(d.fields); setBusy(false); return; } } catch { /* plain */ } }
      setError(e); setBusy(false);
    }
  };
  const input = "mt-1 w-full rounded-lg border border-line bg-bg px-3 py-1.5 text-sm outline-none focus:border-accent/60";
  const field = (label: string, key: string, el: JSX.Element, hint?: string) => (
    <label className="block"><span className="text-xs text-muted">{label}</span>{el}
      {fields[key] ? <span className="text-xs text-bad">{label} {fields[key]}</span> : hint && <span className="text-xs text-muted">{hint}</span>}</label>);
  return (
    <Modal title={`Edit ${model.key}`} subtitle={[model.family, model.provider].filter(Boolean).join(" · ")} onClose={onClose}
           footer={<><button onClick={onClose} className={btn.secondary}>Cancel</button>
             <button onClick={save} disabled={busy} className={btn.primary}>{busy && <Loader2 size={14} className="animate-spin" />} Save changes</button></>}>
      <div className="space-y-4 text-sm">
        <ErrorNotice error={error} compact />
        {field("Alias", "alias", <input value={alias} maxLength={60} onChange={(e) => setAlias(e.target.value)} className={`${input} font-mono`} />,
               "Lower-case letters, digits and _. Agents and evaluations can use it in place of the model.")}
        {field("Display name", "display_name", <input value={name} maxLength={120} onChange={(e) => setName(e.target.value)} className={input} />)}
        {field("Description", "description", <textarea value={description} maxLength={1000} rows={3} onChange={(e) => setDescription(e.target.value)} className={input} />)}
        <p className="text-xs text-muted">Each save is kept as a new version with who changed it and when. Role, status, route and price are set by the platform administrators.</p>
      </div>
    </Modal>
  );
}

function AliasHistory({ model, onClose }: { model: CatalogModel; onClose: () => void }) {
  const [versions, setVersions] = useState<AliasVersion[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => { api.modelAliasHistory(model.key).then((r) => setVersions(r.versions)).catch(setError); }, [model.key]);
  const { visible, control } = usePagination(versions ?? []);
  return (
    <Modal wide title={`History of ${model.key}`} subtitle="Every version, newest first" onClose={onClose}
           footer={<button onClick={onClose} className={btn.secondary}>Close</button>}>
      <ErrorNotice error={error} compact />
      {versions == null && !error && <div className="text-sm text-muted"><Loader2 size={14} className="inline animate-spin mr-2" />Loading history…</div>}
      {versions && (
        <div className="overflow-x-auto"><table className="w-full text-sm">
          <thead className="text-xs text-muted"><tr><th className={th}>Alias</th><th className={th}>Display name</th><th className={th}>Description</th>
            <th className={th}>Changed by</th><th className={th}>From</th><th className={th}>Until</th></tr></thead>
          <tbody>{visible.map((v) => (
            <tr key={v.valid_from ?? ""} className="border-t border-line">
              <td className={`${td} whitespace-nowrap`}>{v.alias ?? "–"}{(v.is_current === "True" || v.is_current === "true") && <> <Badge tone="ok">current</Badge></>}</td>
              <td className={td}>{v.display_name ?? "–"}</td>
              <td className={`${td} max-w-[18rem]`}>{v.description ?? "–"}</td>
              <td className={`${td} whitespace-nowrap`}>{v.updated_by ?? "–"}</td>
              <td className={`${td} whitespace-nowrap text-xs text-muted`}>{fmt.when(v.valid_from)}</td>
              <td className={`${td} whitespace-nowrap text-xs text-muted`}>{v.valid_to ? fmt.when(v.valid_to) : "–"}</td>
            </tr>))}</tbody>
        </table>{control}</div>
      )}
    </Modal>
  );
}
