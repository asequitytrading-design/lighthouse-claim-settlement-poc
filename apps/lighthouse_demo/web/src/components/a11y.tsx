// What every page needs for WCAG 2.1 AA, in one place (docs/brand-guidelines.md, section 6; X-30).
import { ReactNode, useEffect, useRef, useState } from "react";
import { PRODUCT } from "../brand";

/** Read out by screen readers without moving the focus. */
export function announce(message: string) {
  const live = document.getElementById("announcer");
  if (live) live.textContent = message;
}

/** The browser tab names the page, and a change of page is announced (2.4.2, 4.1.3). */
export function usePageTitle(title: string) {
  useEffect(() => {
    document.title = `${title} · ${PRODUCT}`;
    announce(title);
  }, [title]);
}

/** First stop of the keyboard on every page (2.4.1). A button, because the address after # is the app's own route. */
export function SkipLink() {
  return (
    <button
      onClick={() => document.getElementById("main")?.focus()}
      className="sr-only focus:not-sr-only focus:absolute focus:z-50 focus:left-3 focus:top-3 focus:rounded-lg focus:bg-accent focus:text-on-accent focus:px-3 focus:py-2 focus:text-sm"
    >
      Skip to the content
    </button>
  );
}

const SCROLLERS = ".overflow-x-auto, .overflow-y-auto, .overflow-auto";
const FOCUSABLE =
  "a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex='0']";

/** The app frame: announcements, full text fields and scroll areas. */
export function FrameA11y() {
  const [full, setFull] = useState<string | null>(null);
  useEffect(() => {
    // A field stops taking characters at its maximum without a word: say so.
    const onInput = (e: Event) => {
      const f = e.target as HTMLInputElement;
      setFull(f.maxLength > 0 && f.value.length >= f.maxLength ? `This field is full: ${f.maxLength} characters at most.` : null);
    };
    const clear = () => setFull(null);
    document.addEventListener("input", onInput);
    document.addEventListener("focusout", clear);
    return () => {
      document.removeEventListener("input", onInput);
      document.removeEventListener("focusout", clear);
    };
  }, []);
  useEffect(() => {
    // An area that scrolls and holds nothing to focus must itself be reachable, or the keyboard cannot scroll it (2.1.1).
    let timer = 0;
    const mark = () =>
      document.querySelectorAll<HTMLElement>(SCROLLERS).forEach((el) => {
        const needs = (el.scrollWidth > el.clientWidth + 1 || el.scrollHeight > el.clientHeight + 1) && !el.querySelector(FOCUSABLE);
        if (needs && !el.hasAttribute("tabindex")) {
          el.tabIndex = 0;
          el.dataset.scrollStop = "";
        } else if (!needs && "scrollStop" in el.dataset) {
          el.removeAttribute("tabindex");
          delete el.dataset.scrollStop;
        }
      });
    const later = () => {
      window.clearTimeout(timer);
      timer = window.setTimeout(mark, 200);
    };
    const watch = new MutationObserver(later);
    watch.observe(document.body, { childList: true, subtree: true });
    window.addEventListener("resize", later);
    later();
    return () => {
      window.clearTimeout(timer);
      watch.disconnect();
      window.removeEventListener("resize", later);
    };
  }, []);
  return (
    <>
      <div id="announcer" role="status" className="sr-only" />
      <div
        role="status"
        className={
          full
            ? "fixed bottom-4 left-1/2 -translate-x-1/2 z-50 rounded-lg border border-warn bg-panel px-4 py-2 text-sm shadow-lg"
            : "sr-only"
        }
      >
        {full}
      </div>
    </>
  );
}

/** Keeps the focus inside an open dialog, closes it with Escape and gives the focus back (2.1.2, 2.4.3). */
export function useDialog(active: boolean, onClose: () => void) {
  const ref = useRef<HTMLDivElement>(null);
  const close = useRef(onClose);
  useEffect(() => {
    close.current = onClose;
  });
  useEffect(() => {
    const box = ref.current;
    if (!active || !box) return;
    const before = document.activeElement as HTMLElement | null;
    if (!box.contains(before)) box.focus();
    const onKey = (e: KeyboardEvent) => {
      const open = document.querySelectorAll("[role='dialog'][aria-modal='true']");
      if (open[open.length - 1] !== box) return; // a dialog above this one answers first
      if (e.key === "Escape") {
        close.current();
        return;
      }
      if (e.key !== "Tab") return;
      const stops = Array.from(box.querySelectorAll<HTMLElement>(FOCUSABLE)).filter((el) => el.offsetParent !== null);
      if (!stops.length) {
        e.preventDefault();
        return;
      }
      const at = document.activeElement,
        first = stops[0],
        last = stops[stops.length - 1];
      if (!box.contains(at) || (e.shiftKey && (at === first || at === box))) {
        e.preventDefault();
        (e.shiftKey ? last : first).focus();
      } else if (!e.shiftKey && at === last) {
        e.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
      if (before?.isConnected) before.focus();
    };
  }, [active]);
  return ref;
}

/** The name in a table row that opens something. The row stays clickable for the mouse; the click passes on to it. */
export function RowButton({ children, expanded, label }: { children: ReactNode; expanded?: boolean; label?: string }) {
  return (
    <button
      type="button"
      aria-expanded={expanded}
      aria-label={label}
      className="text-left text-accent underline underline-offset-2 hover:no-underline"
    >
      {children}
    </button>
  );
}

/** Column heads; a column without a visible name still says what it holds. */
export const head = (name: string, hidden = "Actions") => name || <span className="sr-only">{hidden}</span>;
