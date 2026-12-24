import { RowButton } from "../a11y";
import { head } from "../a11y";
import { useState } from "react";
import { Loader2, Upload } from "lucide-react";
import { fmt } from "../../api";
import { useAccess } from "../Access";
import { Card } from "../Page";
import { DatasetUpload } from "../DatasetUpload";
import { btn, Empty, ErrorNotice, OpenButton, usePagination } from "../ui";
import { useUseCaseDatasets } from "./useData";

// The datasets of one use case: upload a sample, or open one to see its records and versions.
export function DatasetsPanel({ useCase, onOpen, onChanged }: { useCase: string; onOpen: (name: string) => void; onChanged?: () => void }) {
  const { can } = useAccess();
  const { listing, error, load } = useUseCaseDatasets(useCase);
  const [uploading, setUploading] = useState(false);
  const mine = (listing?.datasets ?? []).filter((d) => d.use_case === useCase);
  const page = usePagination(mine, [useCase]);
  if (uploading && listing)
    return (
      <DatasetUpload
        inline
        useCases={listing.use_cases}
        useCase={useCase}
        existing={listing.datasets}
        onClose={() => setUploading(false)}
        onDone={() => {
          setUploading(false);
          load();
          onChanged?.();
        }}
      />
    );
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-3">
        <div className="text-sm text-muted flex-1">The cases evaluations run on.</div>
        {can("dataset.create") && (
          <button onClick={() => setUploading(true)} disabled={!listing?.use_cases.some((u) => u.name === useCase)} className={btn.primary}>
            <Upload size={14} /> Upload sample
          </button>
        )}
      </div>
      <ErrorNotice error={error} />
      <Card className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="text-xs text-muted">
            <tr>
              {["Golden dataset", "Version", "Records", "Last change", "Actions"].map((h) => (
                <th key={h} className="text-left font-medium px-3 py-2">
                  {head(h)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {!listing && !error && (
              <tr>
                <td colSpan={5} className="px-3 py-3 text-muted">
                  <Loader2 size={14} className="inline animate-spin mr-2" />
                  Loading golden datasets…
                </td>
              </tr>
            )}
            {page.visible.map((d) => (
              <tr key={d.name} onClick={() => onOpen(d.name)} className="border-t border-line cursor-pointer hover:bg-sunken">
                <td className="px-3 py-2 font-medium">
                  <RowButton>
                    {d.source === "golden_set"
                      ? "golden set seed file"
                      : d.golden
                        ? "golden set"
                        : d.short_name.slice(d.use_case.length + 1)}
                  </RowButton>
                </td>
                <td className="px-3 py-2">{d.source === "golden_set" ? "seed" : (d.version ?? "–")}</td>
                <td className="px-3 py-2">{d.records ?? "–"}</td>
                <td className="px-3 py-2 text-xs text-muted">{d.updated ? fmt.when(d.updated) : "–"}</td>
                <td className="px-3 py-1.5 text-right">
                  <OpenButton name={d.short_name} onClick={() => onOpen(d.name)} />
                </td>
              </tr>
            ))}
            {listing && !mine.length && (
              <tr>
                <td colSpan={5}>
                  <Empty>No golden dataset yet. Upload a sample to create the first one.</Empty>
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
