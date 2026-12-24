import { fmt, PromptVersion } from "../../api";
import { Badge, statusTone } from "../ui";
import { Side } from "./NewPromptDialog";

export function Diff({ left, right }: { left: Side; right: Side }) {
  const split = (t: string) =>
    t
      .split(/(?<=[.!?])\s+|\n+/)
      .map((x) => x.trim())
      .filter(Boolean);
  const a = split(left.version?.template ?? ""),
    b = split(right.version?.template ?? "");
  const dp = Array.from({ length: a.length + 1 }, () => new Array(b.length + 1).fill(0));
  for (let i = a.length - 1; i >= 0; i--)
    for (let j = b.length - 1; j >= 0; j--) dp[i][j] = a[i] === b[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1]);
  const ops: { kind: " " | "-" | "+"; text: string }[] = [];
  let i = 0,
    j = 0;
  while (i < a.length && j < b.length) {
    if (a[i] === b[j]) {
      ops.push({ kind: " ", text: a[i] });
      i++;
      j++;
    } else if (dp[i + 1][j] >= dp[i][j + 1]) ops.push({ kind: "-", text: a[i++] });
    else ops.push({ kind: "+", text: b[j++] });
  }
  while (i < a.length) ops.push({ kind: "-", text: a[i++] });
  while (j < b.length) ops.push({ kind: "+", text: b[j++] });
  // pair runs of removals with the additions that follow them into side-by-side rows
  const rows: { l?: string; r?: string; kind: "same" | "changed" | "removed" | "added" }[] = [];
  for (let k = 0; k < ops.length;) {
    if (ops[k].kind === " ") {
      rows.push({ l: ops[k].text, r: ops[k].text, kind: "same" });
      k++;
      continue;
    }
    const removed: string[] = [],
      added: string[] = [];
    while (k < ops.length && ops[k].kind === "-") removed.push(ops[k++].text);
    while (k < ops.length && ops[k].kind === "+") added.push(ops[k++].text);
    for (let n = 0; n < Math.max(removed.length, added.length); n++)
      rows.push({ l: removed[n], r: added[n], kind: removed[n] && added[n] ? "changed" : removed[n] ? "removed" : "added" });
  }
  const counts = { added: ops.filter((o) => o.kind === "+").length, removed: ops.filter((o) => o.kind === "-").length };
  const caption = (v: PromptVersion | undefined, tone: string) =>
    v && (
      <div className={`px-3 py-2 border-b border-line ${tone}`}>
        <div className="flex items-center gap-2 flex-wrap">
          <span className="font-medium text-sm">Version {v.version}</span>
          <Badge tone={statusTone(v.status)}>{v.status}</Badge>
          {v.aliases.map((x) => (
            <span key={x} className="text-xs text-accent">
              @{x}
            </span>
          ))}
          {v.latest && <span className="text-xs text-muted">latest</span>}
        </div>
        <div className="text-xs text-muted mt-0.5 truncate" title={v.commit_message ?? ""}>
          {fmt.when(v.created_ms)} · {v.commit_message ?? "–"}
        </div>
      </div>
    );
  const cell = (text: string | undefined, kind: string, side: "l" | "r") => {
    const bg = kind === "same" ? "" : side === "l" ? (text ? "bg-bad/10" : "bg-sunken/60") : text ? "bg-ok/10" : "bg-sunken/60";
    return (
      <div className={`px-3 py-1 border-t border-line min-w-0 break-words ${bg}`}>
        {text && kind !== "same" && (
          <span className={`font-mono mr-1.5 ${side === "l" ? "text-bad" : "text-ok"}`}>{side === "l" ? "−" : "+"}</span>
        )}
        {text ?? ""}
      </div>
    );
  };
  return (
    <div>
      <div className="text-xs text-muted mb-2">
        {counts.added || counts.removed
          ? `${counts.removed} sentence${counts.removed === 1 ? "" : "s"} removed, ${counts.added} added (version ${left.version?.version} → version ${right.version?.version})`
          : "No differences: the two versions have the same text."}
      </div>
      <div className="rounded-lg border border-line overflow-hidden text-[13px] leading-6">
        <div className="grid grid-cols-2 divide-x divide-line sticky top-0 bg-panel z-10">
          {caption(left.version, "bg-bad/5")}
          {caption(right.version, "bg-ok/5")}
        </div>
        <div className="max-h-[36rem] overflow-y-auto scrollbar-thin">
          {rows.map((row, k) => (
            <div key={k} className="grid grid-cols-2 divide-x divide-line">
              {cell(row.l, row.kind, "l")}
              {cell(row.r, row.kind, "r")}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
