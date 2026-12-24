import { RowButton } from "../a11y";
import { head } from "../a11y";
import { useState } from "react";
import { Database, Loader2, Search, Upload } from "lucide-react";
import { DatasetInfo, fmt, UseCaseShape } from "../../api";
import { Card } from "../Page";
import { Badge, btn, Empty, ErrorNotice, MultiSelect, OpenButton, usePagination } from "../ui";

// All datasets as one table: search, filter by use case and kind, sort by recent change. Scales to
// many use cases and datasets; a row opens the dataset full width.
export function DatasetList({
  datasets,
  shapes,
  error,
  onOpen,
  onNew,
}: {
  datasets: DatasetInfo[] | null;
  shapes: UseCaseShape[];
  error: unknown;
  onOpen: (name: string) => void;
  onNew?: () => void;
}) {
  const [q, setQ] = useState("");
  const [cases, setCases] = useState<string[]>([]);
  const [kinds, setKinds] = useState<string[]>([]);
  const [sort, setSort] = useState<"use_case" | "updated">("use_case");
  const groupOf = (spec: string) => shapes.find((s) => s.name === spec)?.use_case ?? spec;
  const kind = (d: DatasetInfo) => (d.source === "golden_set" ? "Seed file" : d.golden ? "Main" : "Additional");
  const label = (d: DatasetInfo) =>
    d.source === "golden_set" ? "golden set" : d.golden ? "golden set" : d.short_name.slice(d.use_case.length + 1);
  const rows = (datasets ?? [])
    .filter((d) => (!cases.length || cases.includes(groupOf(d.use_case))) && (!kinds.length || kinds.includes(kind(d))))
    .filter((d) => !q || `${d.name} ${d.use_case} ${groupOf(d.use_case)} ${kind(d)}`.toLowerCase().includes(q.toLowerCase()))
    .sort((a, b) =>
      sort === "updated"
        ? String(b.updated ?? "").localeCompare(String(a.updated ?? ""))
        : `${groupOf(a.use_case)}${a.use_case}${a.source}${a.short_name}`.localeCompare(
            `${groupOf(b.use_case)}${b.use_case}${b.source}${b.short_name}`,
          ),
    );
  const useCaseNames = Array.from(new Set([...(datasets ?? []).map((d) => d.use_case), ...shapes.map((u) => u.name)].map(groupOf))).sort();
  const page = usePagination(rows, [q, cases, kinds, sort]);
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative max-w-full">
          <Search size={14} className="absolute left-2.5 top-2.5 text-muted" />
          <input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Search golden datasets"
            aria-label="Search golden datasets"
            className="rounded-lg border border-line bg-bg pl-8 pr-3 py-1.5 text-sm w-64"
          />
        </div>
        <MultiSelect label="Use case" options={useCaseNames} value={cases} onChange={setCases} />
        <MultiSelect label="Kind" options={["Main", "Additional", "Seed file"]} value={kinds} onChange={setKinds} />
        <select
          aria-label="Sort"
          value={sort}
          onChange={(e) => setSort(e.target.value as any)}
          className="rounded-lg border border-line bg-bg px-2 py-1.5 text-sm"
        >
          <option value="use_case">Sort: use case</option>
          <option value="updated">Sort: last changed</option>
        </select>
        <div className="flex-1" />
        {onNew && (
          <button onClick={onNew} className={btn.primary}>
            <Upload size={14} /> Upload sample
          </button>
        )}
      </div>
      <ErrorNotice error={error} />
      <Card className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="text-xs text-muted">
            <tr>
              {["Golden dataset", "Use case", "Kind", "Records", "Version", "Last change", "Actions"].map((h) => (
                <th key={h} className="text-left font-medium px-3 py-2 whitespace-nowrap">
                  {head(h)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {datasets == null && (
              <tr>
                <td colSpan={7} className="px-3 py-3 text-muted">
                  <Loader2 size={14} className="inline animate-spin mr-2" />
                  Loading golden datasets…
                </td>
              </tr>
            )}
            {page.visible.map((d) => (
              <tr key={d.name} onClick={() => onOpen(d.name)} className="border-t border-line cursor-pointer hover:bg-sunken">
                <td className="px-3 py-2">
                  <div className="flex items-center gap-2 font-medium">
                    <Database size={13} className="text-muted" />
                    <RowButton>{label(d)}</RowButton>
                  </div>
                  {d.source !== "golden_set" && d.name !== d.short_name && (
                    <div className="text-xs text-muted truncate max-w-xs">{d.name}</div>
                  )}
                </td>
                <td className="px-3 py-2 whitespace-nowrap">
                  {groupOf(d.use_case)}
                  {groupOf(d.use_case) !== d.use_case && <div className="text-xs text-muted">for {d.use_case}</div>}
                </td>
                <td className="px-3 py-2">
                  <Badge tone={d.golden && d.adopted ? "accent" : d.source === "golden_set" || d.golden ? "warn" : "ok"}>
                    {d.source === "golden_set" || (d.golden && !d.adopted) ? "Seed file" : kind(d)}
                  </Badge>
                </td>
                <td className="px-3 py-2">{d.records ?? "–"}</td>
                <td className="px-3 py-2 whitespace-nowrap">{d.source === "golden_set" ? "–" : (d.version ?? "–")}</td>
                <td className="px-3 py-2 text-xs text-muted whitespace-nowrap">
                  {d.source === "golden_set" ? "–" : `${fmt.when(d.updated)}${d.changed_by ? ` · ${d.changed_by}` : ""}`}
                </td>
                <td className="px-3 py-1.5">
                  <OpenButton name={label(d)} onClick={() => onOpen(d.name)} />
                </td>
              </tr>
            ))}
            {datasets && rows.length === 0 && (
              <tr>
                <td colSpan={7}>
                  <Empty>
                    No golden datasets match. {cases.length || kinds.length || q ? "Clear the filters, or " : ""}create one with Upload
                    sample.
                  </Empty>
                </td>
              </tr>
            )}
          </tbody>
        </table>
        {page.control}
      </Card>
    </div>
  );
}
