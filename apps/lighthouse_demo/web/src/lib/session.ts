// When a session ends while a page is open (X-69): it expired, or the person signed out in another tab. Every
// refused call reports here (api.ts); the first one makes AccessProvider ask /api/me once and, if the session is
// really gone, open the sign-in page with a way back. Signing out or in in one tab tells the app's other tabs.

type Listener = (why: SessionEnd) => void;
export type SessionEnd = "refused" | "changed_elsewhere";

const CHANNEL = "nebula-session";
const STORAGE_KEY = "nebula-session-changed"; // the fallback where BroadcastChannel is missing

const listeners = new Set<Listener>();
let pending = false; // one check at a time: a page that fires ten calls at once checks the session once

/** Listen for a possible end of the session; returns the unsubscribe. */
export function onSessionEnd(listener: Listener): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

function emit(why: SessionEnd) {
  if (pending) return;
  pending = true;
  for (const listener of [...listeners]) listener(why);
}

/** The listener checked the session and it is still there (a refusal for another reason): report again later. */
export function sessionChecked() {
  pending = false;
}

/** A call came back 401 with the notice `not_signed_in`: the server no longer knows this browser. */
export function reportRefused(status: number, code: string | undefined) {
  if (status === 401 && code === "not_signed_in") emit("refused");
}

let channel: BroadcastChannel | null = null;
function openChannel(): BroadcastChannel | null {
  if (channel || typeof BroadcastChannel === "undefined") return channel;
  channel = new BroadcastChannel(CHANNEL);
  channel.onmessage = (e) => e.data === "session_changed" && emit("changed_elsewhere");
  return channel;
}

/** Start listening to the app's other tabs (once, from AccessProvider). */
export function listenToOtherTabs(): () => void {
  const ch = openChannel();
  const onStorage = (e: StorageEvent) => e.key === STORAGE_KEY && e.newValue && emit("changed_elsewhere");
  if (!ch) window.addEventListener("storage", onStorage);
  return () => {
    if (!ch) window.removeEventListener("storage", onStorage);
  };
}

/** This tab signed out, or started signed in (perhaps as another person): the others check whom they show. */
export function announceSessionChange() {
  const ch = openChannel();
  if (ch) ch.postMessage("session_changed");
  else {
    try {
      localStorage.setItem(STORAGE_KEY, String(Date.now()));
    } catch {
      /* storage blocked: the other tabs find out at their next call */
    }
  }
}

/** Only a path on this app may be returned to (as the server's `safe_next`): no scheme, host, `//` or backslash. */
export function safeNext(path: string | null | undefined): string {
  if (!path || !path.startsWith("/") || path.startsWith("//") || path.includes("\\")) return "/";
  return path.slice(0, 512);
}

/** Where to send a person whose session ended: the sign-in page with the reason and the page they were on. */
export function signInUrl(here: { pathname: string; search: string; hash: string }): string {
  const back = safeNext(here.pathname === "/signin" ? "/" : `${here.pathname}${here.search}${here.hash}`);
  return `/signin?error=not_signed_in&next=${encodeURIComponent(back)}`;
}

type Who = { signed_in: boolean; access_mode?: string; principal?: { principal_id?: string } | null } | null;
export type AfterCheck = "sign_in" | "reload" | "stay";

/** What to do once /api/me answered after a possible end of the session:
 *  - `sign_in`: the session is gone and access control is enforced (never while already on the sign-in page);
 *  - `reload`: someone else is signed in now (another tab signed in as another person): the page holds the previous
 *    person's data, so it starts again;
 *  - `stay`: still the same person (refused for another reason), or audit mode, which never sends anyone away. */
export function afterCheck(before: Who, now: Who, onSignInPage: boolean): AfterCheck {
  if (onSignInPage) return "stay";
  if (!now?.signed_in) return now?.access_mode === "enforce" ? "sign_in" : "stay";
  const was = before?.signed_in ? before.principal?.principal_id : undefined;
  return was && was !== now.principal?.principal_id ? "reload" : "stay";
}

/** For tests: forget what was reported. */
export function resetSessionForTests() {
  pending = false;
  listeners.clear();
}
