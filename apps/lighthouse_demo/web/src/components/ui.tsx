// Small shared pieces for the registry, evaluations and dashboard pages.
import { ReactNode, useEffect, useId, useRef, useState } from "react";
import { useDialog } from "./a11y";
import {
  AlertCircle,
  Check,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Clock,
  Copy,
  ExternalLink,
  Eye,
  Info,
  Loader2,
  LucideIcon,
  X,
} from "lucide-react";
import { noticeOf } from "../api";
import { ErrorDetailsLink } from "./Access";

export function Tabs<T extends string>({
  tabs,
  value,
  onChange,
}: {
  tabs: { id: T; label: ReactNode }[];
  value: T;
  onChange: (t: T) => void;
}) {
  return (
    <div className="flex flex-wrap gap-1 border-b border-line mb-4">
      {tabs.map((t) => (
        <button
          key={t.id}
          onClick={() => onChange(t.id)}
          aria-current={value === t.id ? "true" : undefined}
          className={`px-3 py-2 text-sm -mb-px border-b-2 transition ${value === t.id ? "border-accent text-ink font-medium" : "border-transparent text-muted hover:text-ink"}`}
        >
          {t.label}
        </button>
      ))}
    </div>
  );
}

const TONES: Record<string, string> = {
  ok: "bg-ok/10 text-ok",
  bad: "bg-bad/10 text-bad",
  warn: "bg-warn/10 text-warn",
  accent: "bg-accent/10 text-accent",
  muted: "bg-sunken text-muted",
};

export function Badge({ tone = "muted", children, title }: { tone?: keyof typeof TONES | string; children: ReactNode; title?: string }) {
  return (
    <span
      title={title}
      className={`inline-flex items-center gap-1 text-xs px-1.5 py-0.5 rounded-md whitespace-nowrap ${TONES[tone] ?? TONES.muted}`}
    >
      {children}
    </span>
  );
}

// Background a person reads once, not on every visit: opens on click, closes on Escape or a click elsewhere.
export function InfoButton({ label, children }: { label: string; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => {
      if (!ref.current?.contains(e.target as Node)) setOpen(false);
    };
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", away);
    document.addEventListener("keydown", key);
    return () => {
      document.removeEventListener("mousedown", away);
      document.removeEventListener("keydown", key);
    };
  }, [open]);
  return (
    <span ref={ref} className="relative inline-flex">
      <button
        type="button"
        aria-label={label}
        aria-expanded={open}
        onClick={(e) => {
          e.stopPropagation();
          setOpen(!open);
        }}
        className="p-1 rounded-md text-muted hover:text-ink hover:bg-sunken"
      >
        <Info size={15} />
      </button>
      {open && (
        <span
          role="note"
          className="absolute left-0 top-full mt-1 z-30 w-80 max-w-[80vw] rounded-lg border border-line bg-panel shadow-lg p-3 text-sm font-normal text-ink space-y-2 block"
        >
          {children}
        </span>
      )}
    </span>
  );
}

// A score card. Pages that have some show them first.
export function Stat({
  label,
  value,
  note,
  tone,
  icon: Icon,
  onClick,
}: {
  label: string;
  value: ReactNode;
  note?: ReactNode;
  tone?: "ok" | "warn" | "accent" | "bad";
  icon?: any;
  onClick?: () => void;
}) {
  const color = { ok: "text-ok", warn: "text-warn", bad: "text-bad", accent: "text-accent" }[tone ?? ("none" as "ok")] ?? "";
  const body = (
    <>
      <div className="flex items-center gap-2 text-xs text-muted">
        {Icon && <Icon size={14} className="shrink-0" />}
        {label}
      </div>
      <div className={`text-2xl font-semibold mt-1 ${color}`}>{value}</div>
      {note != null && <div className="text-xs text-muted mt-0.5 min-h-[1rem] truncate">{note}</div>}
    </>
  );
  const look = "text-left rounded-xl border border-line bg-panel px-4 py-3 min-w-0";
  return onClick ? (
    <button onClick={onClick} className={`${look} hover:border-accent/50 hover:bg-sunken/40 transition`}>
      {body}
    </button>
  ) : (
    <div className={look}>{body}</div>
  );
}

// A verdict in one or two words for lists; the run's own page shows it in full.
export function Verdict({ value }: { value?: string | null }) {
  const short = !value
    ? "No verdict"
    : value.startsWith("READY")
      ? "Ready"
      : value === "BLOCKED"
        ? "Blocked"
        : value.charAt(0) + value.slice(1).toLowerCase();
  return (
    <Badge tone={value ? verdictTone(value) : "muted"} title={value ?? undefined}>
      {short}
    </Badge>
  );
}

export function statusTone(status?: string | null) {
  return status === "published"
    ? "accent"
    : status === "approved"
      ? "ok"
      : status === "rejected"
        ? "bad"
        : status === "retired"
          ? "muted"
          : "warn"; // retired: kept as history (ADR-037)
}

/** Agents and use cases: live / active green, paused amber, retired red (ADR-037); config/lifecycle.yaml can change it. */
export function lifecycleTone(status?: string | null, statuses?: Record<string, { label: string; tone: string }>) {
  const configured = status ? statuses?.[status]?.tone : undefined;
  if (configured) return configured;
  return status === "live" || status === "active" ? "ok" : status === "paused" ? "warn" : status === "retired" ? "bad" : "muted";
}

/** A status badge with its configured label and colour (config/lifecycle.yaml statuses). */
export function LifecycleBadge({
  status,
  statuses,
  title,
}: {
  status: string;
  statuses?: Record<string, { label: string; tone: string }>;
  title?: string;
}) {
  return (
    <Badge tone={lifecycleTone(status, statuses)} title={title}>
      {statuses?.[status]?.label ?? status}
    </Badge>
  );
}

export function verdictTone(v?: string | null) {
  if (v?.startsWith("READY")) return "ok";
  if (v === "BLOCKED") return "bad";
  return "warn";
}

export function MultiSelect({
  label,
  options,
  value,
  onChange,
  single = false,
}: {
  label: string;
  options: string[];
  value: string[];
  onChange: (v: string[]) => void;
  single?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const close = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    const esc = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", esc);
    return () => {
      document.removeEventListener("mousedown", close);
      document.removeEventListener("keydown", esc);
    };
  }, []);
  const toggle = (o: string) => {
    if (single) {
      onChange(value[0] === o ? [] : [o]);
      setOpen(false);
      return;
    }
    onChange(value.includes(o) ? value.filter((v) => v !== o) : [...value, o]);
  };
  return (
    <div ref={ref} className="relative">
      <button
        onClick={() => setOpen(!open)}
        aria-expanded={open}
        className={`flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-sm transition ${value.length ? "border-accent/60 bg-accent/5" : "border-line hover:bg-sunken"}`}
      >
        <span className="text-muted">{label}</span>
        <span className="max-w-[10rem] truncate">
          {value.length === 0 ? "All" : value.length === 1 ? value[0] : `${value.length} selected`}
        </span>
        <ChevronDown size={14} className="text-muted" />
      </button>
      {open && (
        <div className="absolute z-20 mt-1 min-w-[14rem] max-h-72 overflow-y-auto scrollbar-thin rounded-lg border border-line bg-panel shadow-lg p-1">
          {options.length === 0 && <div className="px-2 py-1.5 text-sm text-muted">No values in this window</div>}
          {options.map((o) => (
            <button
              key={o}
              aria-pressed={value.includes(o)}
              onClick={() => toggle(o)}
              className="w-full flex items-center gap-2 px-2 py-1.5 text-sm rounded-md hover:bg-sunken text-left"
            >
              <span
                className={`h-4 w-4 grid place-items-center rounded border ${value.includes(o) ? "bg-accent border-accent text-on-accent" : "border-line"}`}
              >
                {value.includes(o) && <Check size={12} />}
              </span>
              <span className="truncate">{o}</span>
            </button>
          ))}
          {value.length > 0 && (
            <button onClick={() => onChange([])} className="w-full text-left px-2 py-1.5 text-xs text-accent hover:bg-sunken rounded-md">
              Clear
            </button>
          )}
        </div>
      )}
    </div>
  );
}

export function Chip({ children, onRemove }: { children: ReactNode; onRemove: () => void }) {
  return (
    <span className="inline-flex items-center gap-1 rounded-full bg-accent/10 text-accent text-xs pl-2.5 pr-1 py-0.5">
      {children}
      <button onClick={onRemove} aria-label="Remove this filter" className="p-0.5 rounded-full hover:bg-accent/20">
        <X size={12} />
      </button>
    </span>
  );
}

export function JsonView({ value, className = "" }: { value: any; className?: string }) {
  const text = typeof value === "string" ? value : JSON.stringify(value, null, 2);
  return (
    <pre className={`bg-sunken rounded-lg p-3 text-xs overflow-auto scrollbar-thin whitespace-pre-wrap break-words ${className}`}>
      {text ?? "–"}
    </pre>
  );
}

export function KeyValues({ rows }: { rows: [string, ReactNode][] }) {
  return (
    <dl className="grid grid-cols-[minmax(8rem,auto)_1fr] gap-x-4 gap-y-1.5 text-sm">
      {rows.map(([k, v]) => [
        <dt key={`${k}-k`} className="text-muted">
          {k}
        </dt>,
        <dd key={`${k}-v`} className="min-w-0 break-words">
          {v ?? "–"}
        </dd>,
      ])}
    </dl>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="text-sm text-muted px-4 py-6 text-center">{children}</div>;
}

export function Bar({ value, tone = "accent" }: { value: number | null | undefined; tone?: string }) {
  const pct = value == null ? 0 : Math.max(0, Math.min(1, value)) * 100;
  const color = tone === "ok" ? "bg-ok" : tone === "bad" ? "bg-bad" : tone === "warn" ? "bg-warn" : "bg-accent";
  return (
    <div className="h-1.5 w-full rounded-full bg-sunken overflow-hidden">
      <div className={`h-full ${color}`} style={{ width: `${pct}%` }} />
    </div>
  );
}

// ``inline``: the same form as a part of the page instead of an overlay
export function Modal({
  title,
  subtitle,
  onClose,
  children,
  footer,
  wide = false,
  inline = false,
}: {
  title: ReactNode;
  subtitle?: ReactNode;
  onClose: () => void;
  children: ReactNode;
  footer?: ReactNode;
  wide?: boolean;
  inline?: boolean;
}) {
  const box = useDialog(!inline, onClose);
  const id = useId();
  if (inline)
    return (
      <div className="rounded-xl border border-line bg-panel">
        <div className="px-5 py-4 border-b border-line">
          <div className="font-semibold">{title}</div>
          {subtitle && <div className="text-xs text-muted mt-0.5">{subtitle}</div>}
        </div>
        <div className="px-5 py-4">{children}</div>
        {footer && <div className="px-5 py-3 border-t border-line flex items-center justify-end gap-2">{footer}</div>}
      </div>
    );
  return (
    <div
      className="fixed inset-0 z-40 bg-black/40 grid place-items-center p-4"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        ref={box}
        role="dialog"
        aria-modal="true"
        aria-labelledby={id}
        tabIndex={-1}
        className={`w-full ${wide ? "max-w-6xl" : "max-w-2xl"} max-h-[92vh] flex flex-col rounded-xl border border-line bg-panel shadow-2xl`}
      >
        <div className="px-5 py-4 border-b border-line flex items-start justify-between gap-4">
          <div>
            <h2 id={id} className="font-semibold">
              {title}
            </h2>
            {subtitle && <div className="text-xs text-muted mt-0.5">{subtitle}</div>}
          </div>
          <button onClick={onClose} className="p-1 rounded-md text-muted hover:bg-sunken" title="Close (Esc)" aria-label="Close">
            <X size={16} />
          </button>
        </div>
        <div className="px-5 py-4 overflow-y-auto scrollbar-thin flex-1">{children}</div>
        {footer && <div className="px-5 py-3 border-t border-line flex items-center justify-end gap-2">{footer}</div>}
      </div>
    </div>
  );
}

export function CodeBlock({ code, label }: { code: string; label?: string }) {
  const [copied, setCopied] = useState(false);
  const copy = () => {
    navigator.clipboard
      ?.writeText(code)
      .then(() => {
        setCopied(true);
        setTimeout(() => setCopied(false), 1500);
      })
      .catch(() => {});
  };
  return (
    <div className="relative group">
      {label && <div className="text-xs text-muted mb-1">{label}</div>}
      <pre className="bg-sunken rounded-lg p-3 pr-10 text-xs overflow-x-auto scrollbar-thin whitespace-pre font-mono">{code}</pre>
      <button
        onClick={copy}
        title="Copy"
        aria-label={copied ? "Copied" : "Copy"}
        className="absolute right-2 bottom-2 p-1.5 rounded-md bg-panel border border-line text-muted hover:text-ink opacity-70 group-hover:opacity-100"
      >
        {copied ? <Check size={13} className="text-ok" /> : <Copy size={13} />}
      </button>
    </div>
  );
}

// One size for every text button: same height (border on all variants), padding, gap and 14px icons;
// labels never wrap and buttons never shrink in a flex row.
const BTN =
  "inline-flex items-center justify-center gap-1.5 whitespace-nowrap shrink-0 rounded-lg border px-3 py-1.5 text-sm font-medium disabled:opacity-40 disabled:cursor-not-allowed";
export const btn = {
  primary: `${BTN} border-transparent bg-accent text-on-accent hover:opacity-90`,
  secondary: `${BTN} border-line hover:bg-sunken`,
  approve: `${BTN} border-transparent bg-ok text-on-accent hover:opacity-90`,
  reject: `${BTN} border-transparent bg-bad text-on-accent hover:opacity-90`,
  link: "text-accent underline underline-offset-2 hover:no-underline",
  back: "inline-flex items-center gap-1.5 whitespace-nowrap text-sm text-muted hover:text-ink",
};

/** An action on one thing (edit, share, clone, retire, archive, delete, remove, revoke) is its icon alone; the name shows
 *  on hover and on keyboard focus and is read out. ``label`` names the thing in a list ("Edit my_prompt"); ``blocked`` says
 *  why it cannot be used now and keeps the button reachable, so the reason can be read. */
export function IconButton({
  icon: Icon,
  label,
  tip,
  onClick,
  href,
  danger = false,
  busy = false,
  disabled = false,
  blocked,
}: {
  icon: LucideIcon;
  label: string;
  tip?: string;
  onClick?: () => void;
  href?: string;
  danger?: boolean;
  busy?: boolean;
  disabled?: boolean;
  blocked?: string | null;
}) {
  const [at, setAt] = useState<{ top: number; right: number } | null>(null);
  const id = useId();
  const text = blocked ?? tip ?? label;
  const show = (e: { currentTarget: HTMLElement }) => {
    const box = e.currentTarget.getBoundingClientRect();
    setAt({ top: box.bottom + 4, right: Math.max(8, document.documentElement.clientWidth - box.right) });
  };
  useEffect(() => {
    if (!at) return;
    const hide = () => setAt(null);
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") hide();
    };
    window.addEventListener("scroll", hide, true);
    document.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("scroll", hide, true);
      document.removeEventListener("keydown", onKey);
    };
  }, [at]);
  const look = `inline-grid place-items-center h-8 w-8 shrink-0 rounded-lg text-muted disabled:opacity-40 disabled:cursor-not-allowed ${blocked ? "opacity-40 cursor-not-allowed" : `hover:bg-sunken ${danger ? "hover:text-bad" : "hover:text-ink"}`}`;
  const events = {
    onMouseEnter: show,
    onMouseLeave: () => setAt(null),
    onBlur: () => setAt(null),
    onFocus: (e: { currentTarget: HTMLElement }) => {
      if (e.currentTarget.matches(":focus-visible")) show(e);
    },
  };
  const inner = (
    <>
      {busy ? <Loader2 size={16} className="animate-spin" /> : <Icon size={16} aria-hidden />}
      {at && (
        <span
          id={id}
          role="tooltip"
          style={at}
          className="fixed z-50 max-w-xs rounded-md border border-line bg-panel px-2 py-1 text-left text-xs font-normal text-ink shadow-lg whitespace-normal"
        >
          {text}
        </span>
      )}
    </>
  );
  if (href)
    return (
      // a link to another tool (MLflow): opens in a new tab, same look and name as the buttons
      <a
        href={href}
        target="_blank"
        rel="noreferrer"
        aria-label={label}
        aria-describedby={at && text !== label ? id : undefined}
        onClick={(e) => {
          e.stopPropagation();
          setAt(null);
        }}
        {...events}
        className={look}
      >
        {inner}
      </a>
    );
  return (
    // in a clickable row the icon does its own thing, not the row's
    <button
      type="button"
      aria-label={label}
      aria-describedby={at && text !== label ? id : undefined}
      disabled={disabled}
      aria-disabled={blocked ? true : undefined}
      onClick={(e) => {
        e.stopPropagation();
        setAt(null);
        if (!blocked && !busy) onClick?.();
      }}
      {...events}
      className={look}
    >
      {inner}
    </button>
  );
}

/** Open one thing of a list (its page or details): the same icon everywhere (docs/brand-guidelines.md). */
export function OpenButton({ name, onClick, tip = "Open" }: { name: string; onClick: () => void; tip?: string }) {
  return <IconButton icon={Eye} label={`Open ${name}`} tip={tip} onClick={onClick} />;
}

/** Open a thing in MLflow, in a new tab. */
export function MlflowLink({ url, name }: { url?: string | null; name: string }) {
  return url ? <IconButton icon={ExternalLink} href={url} label={`Open ${name} in MLflow`} tip="Open in MLflow" /> : null;
}

// ------------------------------------------------------------ pagination (one control for every list)
export const PAGE_SIZES = [10, 25, 50, 100] as const;

/** Page-size dropdown (10 default / 25 / 50 / 100), previous / next and "x-y of N". Filters and
 *  search apply before paging; callers reset to page 1 when they change (usePagination does). */
export function Pagination({
  total,
  page,
  size,
  onPage,
  onSize,
  className = "",
}: {
  total: number;
  page: number;
  size: number;
  onPage: (p: number) => void;
  onSize: (s: number) => void;
  className?: string;
}) {
  const pages = Math.max(1, Math.ceil(total / size));
  const from = total === 0 ? 0 : (page - 1) * size + 1;
  const to = Math.min(total, page * size);
  return (
    <div
      className={`flex flex-wrap items-center justify-end gap-3 px-3 py-2 text-xs text-muted border-t border-line ${className}`}
      data-testid="pagination"
    >
      <label className="inline-flex items-center gap-1.5">
        Rows per page
        <select
          value={size}
          onChange={(e) => onSize(Number(e.target.value))}
          aria-label="Rows per page"
          className="rounded-md border border-line bg-bg px-1.5 py-0.5 text-xs text-ink"
        >
          {PAGE_SIZES.map((s) => (
            <option key={s} value={s}>
              {s}
            </option>
          ))}
        </select>
      </label>
      <span className="tabular-nums">
        {from}-{to} of {total}
      </span>
      <span className="inline-flex gap-1">
        <button
          onClick={() => onPage(page - 1)}
          disabled={page <= 1}
          aria-label="Previous page"
          className="p-1 rounded-md border border-line hover:bg-sunken disabled:opacity-40"
        >
          <ChevronLeft size={14} />
        </button>
        <button
          onClick={() => onPage(page + 1)}
          disabled={page >= pages}
          aria-label="Next page"
          className="p-1 rounded-md border border-line hover:bg-sunken disabled:opacity-40"
        >
          <ChevronRight size={14} />
        </button>
      </span>
    </div>
  );
}

/** Page state for a list; returns to page 1 whenever one of resetOn changes (search, filters). */
export function usePageState(resetOn: unknown[] = [], initialSize = 10) {
  const [page, setPage] = useState(1);
  const [size, setSizeState] = useState(initialSize);
  const key = JSON.stringify(resetOn);
  useEffect(() => {
    setPage(1);
  }, [key]);
  const setSize = (s: number) => {
    setSizeState(s);
    setPage(1);
  };
  return { page, size, setPage, setSize, offset: (page - 1) * size };
}

/** Client-side paging for short lists (already filtered): the visible slice plus its control. */
export function usePagination<T>(items: T[], resetOn: unknown[] = []) {
  const state = usePageState(resetOn);
  const pages = Math.max(1, Math.ceil(items.length / state.size));
  const page = Math.min(state.page, pages); // the list shrank under the current page
  const visible = items.slice((page - 1) * state.size, page * state.size);
  const control = <Pagination total={items.length} page={page} size={state.size} onPage={state.setPage} onSize={state.setSize} />;
  return { visible, control, ...state, page };
}

// ------------------------------------------------------------ errors (one notice for every failure)
/** Polite, factual notice for any caught error: what happened, the state of the system, what to do
 *  next, and a reference an administrator can find in the server log (api/errors.py). Temporary
 *  conditions (limits, restarts) show in amber; expected limits of an environment (severity "info")
 *  in grey; the rest in red. `compact` for dialogs and forms. */
export function ErrorNotice({
  error,
  className = "",
  compact = false,
  onRetry,
}: {
  error: unknown;
  className?: string;
  compact?: boolean;
  onRetry?: () => void;
}) {
  if (error == null || error === "") return null;
  const n = noticeOf(error);
  if (typeof n === "string")
    return (
      <div role="alert" className={`text-sm text-bad ${className}`}>
        {n}
      </div>
    );
  const info = n.severity === "info";
  const temporary = n.retryable;
  const tone = info ? "border-line bg-sunken/60" : temporary ? "border-warn/40 bg-warn/10" : "border-bad/40 bg-bad/10";
  const Icon = info ? Info : temporary ? Clock : AlertCircle;
  const ink = info ? "text-ink" : temporary ? "text-warn" : "text-bad";
  return (
    <div
      role={info ? "status" : "alert"}
      data-testid="error-notice"
      data-code={n.code}
      className={`rounded-xl border ${tone} ${compact ? "px-3 py-2" : "px-4 py-3"} flex items-start gap-3 text-sm ${className}`}
    >
      <Icon size={compact ? 16 : 18} className={`${info ? "text-muted" : ink} shrink-0 mt-0.5`} />
      <div className="min-w-0 space-y-1">
        <div className={`font-medium ${ink}`}>{n.title}</div>
        <div>{n.message}</div>
        {n.errors && n.errors.length > 0 && (
          <ul className="list-disc ml-5">
            {n.errors.map((p) => (
              <li key={p}>{p}</li>
            ))}
          </ul>
        )}
        <div className="text-muted">{n.action}</div>
        {(n.reference || onRetry) && (
          <div className="flex items-center gap-3 pt-0.5 text-xs text-muted">
            {n.reference && (
              <span>
                Reference: <code className="font-mono">{n.reference}</code>
              </span>
            )}
            {n.reference && <ErrorDetailsLink reference={n.reference} />}
            {onRetry && n.retryable && (
              <button onClick={onRetry} className={btn.link}>
                Try again
              </button>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

/** The status filter above a list (choices and default from config/lifecycle.yaml); the segmented style of the
 *  page's other toggles. Picks the configured default once the list has loaded. */
export function StatusFilter({
  filters,
  fallback,
  value,
  onChange,
}: {
  filters?: { options: string[]; default: string };
  fallback: string[];
  value: string | null;
  onChange: (v: string) => void;
}) {
  const options = filters?.options?.length ? filters.options : fallback;
  useEffect(() => {
    if (value === null && filters) onChange(filters.default);
  }, [filters, value, onChange]);
  const current = value ?? filters?.default ?? options[0];
  return (
    <div className="flex gap-1 rounded-lg border border-line p-0.5 text-sm" role="group" aria-label="Status">
      {options.map((o) => (
        <button
          key={o}
          onClick={() => onChange(o)}
          aria-pressed={current === o}
          className={`px-2.5 py-1 rounded-md capitalize ${current === o ? "bg-sunken font-medium text-ink" : "text-muted hover:text-ink"}`}
        >
          {o}
        </button>
      ))}
    </div>
  );
}
