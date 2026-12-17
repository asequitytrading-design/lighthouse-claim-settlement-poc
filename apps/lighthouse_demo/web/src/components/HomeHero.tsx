// The top of Home (X-32): a greeting, the most urgent thing for this person and its button. The drawing beside
// it is decoration only and leaves when there is no room for it.
import { ArrowRight } from "lucide-react";
import { PRODUCT } from "../brand";
import { usePageTitle } from "./a11y";
import { btn } from "./ui";

export type Persona = "developer" | "reviewer" | "admin";
export type Focus = Persona | "all";
export type Next = { key: string; title: string; detail: string; action: string; open: () => void };
export type Counts = { attention: number; watch: number; healthy: number };

const NAMES: Record<Focus, string> = { all: "Everything", developer: "Developer", reviewer: "Reviewer", admin: "Admin" };
const greeting = () => { const h = new Date().getHours(); return h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening"; };

// Stars around one centre; the same sky on every visit.
const SKY = Array.from({ length: 84 }, (_, i) => {
  const rnd = (n: number) => { const v = Math.sin(i * 127.1 + n * 311.7) * 43758.5453; return v - Math.floor(v); };
  const angle = i * 2.39996, far = 22 + 250 * rnd(1) ** 0.75;
  return { x: 300 + Math.cos(angle) * far, y: 120 + Math.sin(angle) * far * 0.48, r: 0.9 + 2.6 * rnd(2) ** 3, tone: ["--accent", "--rule", "--control"][i % 3], o: 0.45 + 0.55 * rnd(3) };
});
function Sky() {
  return (
    <svg viewBox="30 -20 530 290" aria-hidden="true" className="absolute right-0 bottom-0 h-full w-[42%] max-xl:hidden" preserveAspectRatio="xMidYMid slice">
      <g fill="none" stroke="rgb(var(--line))">
        {[110, 165, 225, 290, 360].map((r) => <ellipse key={r} cx="300" cy={150 + r * 0.1} rx={r} ry={r * 0.42} transform={`rotate(-8 300 ${150 + r * 0.1})`} strokeDasharray={`${r * 2.4} ${r * 4}`} strokeDashoffset={-r * 2.35} />)}
      </g>
      {SKY.map((s, i) => <circle key={i} cx={s.x} cy={s.y} r={s.r} fill={`rgb(var(${s.tone}))`} opacity={s.o} />)}
      <circle cx="300" cy="120" r="6" fill="rgb(var(--accent))" /><circle cx="316" cy="135" r="4" fill="rgb(var(--rule))" />
    </svg>
  );
}

export default function HomeHero({ name, org, personas, focus, onFocus, loading, next, counts }: {
  name?: string | null; org?: string | null; personas: Persona[]; focus: Focus; onFocus: (f: Focus) => void;
  loading: boolean; next: Next[]; counts: Counts | null;
}) {
  usePageTitle("Home");
  const [first, ...rest] = next;
  const dot = (tone: string, n: number, text: string) => <li className="flex items-center gap-2"><span aria-hidden className={`h-2 w-2 rounded-full ${tone}`} /><span><strong>{n}</strong> {text}</span></li>;
  return (
    <section aria-label="Welcome" className="relative overflow-hidden rounded-xl border border-line bg-panel">
      <Sky />
      <div className="relative px-5 sm:px-10 py-8">
        <div className="flex flex-wrap items-center gap-3 mb-3">
          <p className="text-xs font-semibold uppercase tracking-widest text-accent">{[PRODUCT, org].filter(Boolean).join(" · ")}</p>
          {personas.length > 1 && (
            <div role="group" aria-label="Show Home as" className="ml-auto flex flex-wrap rounded-lg border border-line bg-panel p-0.5 text-sm">
              {(["all", ...personas] as Focus[]).map((f) => (
                <button key={f} onClick={() => onFocus(f)} aria-pressed={focus === f}
                        className={`px-3 py-1 rounded-md ${focus === f ? "bg-accent text-on-accent font-medium" : "hover:bg-sunken"}`}>{NAMES[f]}</button>
              ))}
            </div>
          )}
        </div>
        <h1 className="max-w-3xl xl:max-w-[60%] text-3xl sm:text-[2.75rem] font-light leading-tight break-words">{greeting()}{name && <>, <span className="inline-block text-accent">{name}.</span></>}{!name && "."}</h1>
        <div className="max-w-2xl xl:max-w-[58%] min-h-[7.5rem] mt-4" aria-live="polite" aria-busy={loading}>
          {loading ? <p className="text-lg text-muted">Looking at what needs you…</p> : <>
            <p className="text-xl font-medium break-words">{first.title}</p>
            <p className="text-sm text-muted mt-1">{first.detail}</p>
            <div className="flex flex-wrap items-center gap-x-5 gap-y-3 mt-4 text-sm">
              <button onClick={first.open} className={btn.primary}>{first.action} <ArrowRight size={14} /></button>
              {rest.slice(0, 2).map((n) => <button key={n.key} onClick={n.open} className={`${btn.link} text-left`}>{n.title}</button>)}
            </div>
          </>}
        </div>
        {counts && !loading && (
          <ul aria-label="Platform at a glance" className="inline-flex flex-wrap gap-x-6 gap-y-1 mt-5 rounded-3xl border border-line bg-panel px-5 py-2.5 text-sm">
            {dot("bg-warn", counts.attention, counts.attention === 1 ? "needs attention" : "need attention")}
            {dot("bg-rule", counts.watch, "to watch")}
            {dot("bg-ok", counts.healthy, "healthy")}
          </ul>
        )}
      </div>
    </section>
  );
}
