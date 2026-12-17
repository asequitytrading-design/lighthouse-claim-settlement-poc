// The top of Home (X-32): one headline with the most urgent thing for this person, its button, and the way
// work goes through the platform. Shown open on the first visit, behind "How it works" afterwards.
import { useState } from "react";
import { ArrowRight, BadgeCheck, FlaskConical, PencilLine, Rocket } from "lucide-react";
import { Mark, PRODUCT } from "../brand";
import { usePageTitle } from "./a11y";
import { btn } from "./ui";

export type Persona = "developer" | "reviewer" | "admin";
export type Focus = Persona | "all";
export type Next = { key: string; title: string; detail: string; action: string; open: () => void };

const NAMES: Record<Focus, string> = { all: "Everything", developer: "Developer", reviewer: "Reviewer", admin: "Admin" };
const STEPS = [
  { icon: PencilLine, name: "Describe", text: "Say what the assistant should do and add example records." },
  { icon: FlaskConical, name: "Test", text: "Run prompts and models on the same records and compare." },
  { icon: BadgeCheck, name: "Approve", text: "A person reads the evidence and decides." },
  { icon: Rocket, name: "Publish", text: "The approved version goes live; the history stays." },
];
const SEEN = "lh-home-intro";
const seen = () => { try { return localStorage.getItem(SEEN) === "seen"; } catch { return false; } };

export default function HomeHero({ name, org, personas, focus, onFocus, loading, next }: {
  name?: string | null; org?: string | null; personas: Persona[]; focus: Focus; onFocus: (f: Focus) => void;
  loading: boolean; next: Next[];
}) {
  usePageTitle("Home");
  const [intro, setIntro] = useState(() => !seen());
  const toggle = () => { setIntro(!intro); try { localStorage.setItem(SEEN, "seen"); } catch { /* ignore */ } };
  const [first, ...rest] = next;
  return (
    <section aria-label="Welcome" className="hero bg-bg text-ink">
      <div className="relative overflow-hidden max-w-[1680px] mx-auto px-3 sm:px-6 lg:px-8 py-8">
        <div aria-hidden className="absolute right-14 top-20 max-xl:hidden"><Mark className="h-40 w-40" /></div>
        <div className="relative">
          <div className="flex flex-wrap items-center gap-3 mb-6">
            <p className="text-sm text-muted">{name ? `Welcome, ${name}` : `Welcome to ${PRODUCT}`}{org && ` · ${org}`}</p>
            {personas.length > 1 && (
              <div role="group" aria-label="Show Home as" className="ml-auto flex flex-wrap rounded-lg border border-line p-0.5 text-sm">
                {(["all", ...personas] as Focus[]).map((f) => (
                  <button key={f} onClick={() => onFocus(f)} aria-pressed={focus === f}
                          className={`px-3 py-1 rounded-md ${focus === f ? "bg-accent text-on-accent font-medium" : "hover:bg-sunken"}`}>{NAMES[f]}</button>
                ))}
              </div>
            )}
          </div>
          <div className="max-w-3xl min-h-[8.5rem]" aria-live="polite" aria-busy={loading}>
            <div aria-hidden className="h-0.5 w-12 rounded bg-rule mb-3" />
            <h1 className="text-3xl sm:text-4xl font-light leading-tight break-words">{loading ? "Looking at what needs you…" : first.title}</h1>
            {!loading && <p className="text-base text-muted mt-2">{first.detail}</p>}
            <div className="flex flex-wrap items-center gap-3 mt-5">
              {!loading && <button onClick={first.open} className={btn.primary}>{first.action} <ArrowRight size={14} /></button>}
              <button onClick={toggle} aria-expanded={intro} className={btn.secondary}>{intro ? "Hide how it works" : "How it works"}</button>
            </div>
          </div>
          {!loading && rest.length > 0 && (
            <ul aria-label="Also waiting" className="flex flex-wrap gap-x-6 gap-y-2 mt-6 text-sm">
              {rest.slice(0, 2).map((n) => <li key={n.key}><button onClick={n.open} className={`${btn.link} text-left`}>{n.title}</button></li>)}
            </ul>
          )}
          {intro && (
            <ol className="grid sm:grid-cols-2 xl:grid-cols-4 gap-3 mt-8">
              {STEPS.map(({ icon: Icon, name: step, text }, i) => (
                <li key={step} className="rounded-xl border border-line bg-sunken p-4">
                  <div className="flex items-center gap-2 font-medium"><Icon size={18} aria-hidden className="text-rule shrink-0" />{i + 1}. {step}</div>
                  <p className="text-sm text-muted mt-1">{text}</p>
                </li>
              ))}
            </ol>
          )}
        </div>
      </div>
    </section>
  );
}
