// Sign-in and the signed-in person (ADR-028, item AC6): AccessProvider loads /api/bootstrap once (PF4: the person,
// the sign-in options, the feature switches and the profile in one call, before anything else) and /api/me again
// on refresh; useAccess().can(permission) hides buttons a role does not allow (the API enforces
// the same rules; the UI only avoids offering what would be refused). With access control off,
// or nobody signed in while it only audits, everything is shown as before.
import { Mark, PRODUCT } from "../brand";
import { usePageTitle } from "./a11y";
import { Building2, Check, ChevronDown, Loader2, LogIn, LogOut } from "lucide-react";
import { createContext, ReactNode, useCallback, useContext, useEffect, useRef, useState } from "react";
import { access, ErrorDetail, Me, Providers } from "../api";
import type { Features } from "./Sidebar";
import { btn, ErrorNotice, Modal } from "./ui";
import { afterCheck, announceSessionChange, listenToOtherTabs, onSessionEnd, safeNext, sessionChecked, signInUrl } from "../lib/session";

type AccessState = {
  me: Me | null;
  loading: boolean;
  /** How to sign in here; null when unknown (the start call failed). */
  providers: Providers | null;
  /** The feature switches (config/features.yaml); undefined when unknown: then everything is shown. */
  features?: Features;
  /** The app's profile (local*, databricks*), from the start call. */
  profile?: string;
  /** Why the start call failed (null: it answered); the gate shows its notice instead of opening the app. */
  startError: unknown;
  /** Ask the start call again (the notice's retry). */
  retryStart: () => void;
  /** True when the action is allowed, or when access control does not restrict this session. */
  can: (permission: string) => boolean;
  /** The permission is held only for one's own or shared work (":own" in the role catalogue). */
  canOwn: (permission: string) => boolean;
  switchOrg: (org: string) => Promise<void>;
  signOut: () => Promise<void>;
  refresh: () => Promise<void>;
};

const AccessContext = createContext<AccessState>({
  me: null,
  loading: false,
  providers: null,
  startError: null,
  retryStart: () => undefined,
  can: () => true,
  canOwn: () => true,
  switchOrg: async () => undefined,
  signOut: async () => undefined,
  refresh: async () => undefined,
});

export const useAccess = () => useContext(AccessContext);

export function AccessProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [loading, setLoading] = useState(true);
  const [providers, setProviders] = useState<Providers | null>(null);
  const [shell, setShell] = useState<{ features?: Features; profile?: string }>({});
  const [startError, setStartError] = useState<unknown>(null);
  const start = useCallback(() => {
    setLoading(true);
    setStartError(null);
    access
      .bootstrap()
      .then((b) => {
        setMe(b.me);
        if (b.me?.signed_in) announceSessionChange(); // a tab showing someone else reloads (X-69)
        setProviders(b.providers);
        setShell({ features: b.features, profile: b.profile });
      })
      // the person, the sign-in options and the features are all unknown: say so and offer a retry (ADR-023), rather
      // than open an app whose every call may then be refused
      .catch((e) => {
        setMe(null);
        setStartError(e);
      })
      .finally(() => setLoading(false));
  }, []);
  useEffect(() => {
    start();
  }, [start]);
  const refresh = useCallback(async () => {
    try {
      setMe(await access.me());
    } catch {
      setMe(null);
    } finally {
      setLoading(false);
    }
  }, []);
  // X-69: the session ended while a page was open (it expired, or another tab signed out). Ask once; if it is really
  // gone and access control is enforced, open the sign-in page with a way back. Audit mode never sends anyone away.
  const meRef = useRef<Me | null>(null);
  meRef.current = me;
  useEffect(() => {
    const stopTabs = listenToOtherTabs();
    const stop = onSessionEnd(() => {
      access
        .me()
        .then((now) => {
          const next = afterCheck(meRef.current, now, window.location.pathname === "/signin");
          if (next === "sign_in") window.location.assign(signInUrl(window.location));
          else if (next === "reload")
            window.location.reload(); // another person now: never show them this page's data
          else {
            setMe(now); // the same person (refused for another reason), or audit mode, which sends nobody away
            sessionChecked();
          }
        })
        .catch(() => sessionChecked()); // the app cannot be reached: its own notice says so; check again next time
    });
    return () => {
      stop();
      stopTabs();
    };
  }, []);
  const restricted = !!me?.signed_in && me.access_mode !== "off";
  const can = (p: string) => !restricted || !!me?.permissions?.all.includes(p);
  const canOwn = (p: string) => can(p) || !!me?.permissions?.own.includes(p);
  const switchOrg = async (org: string) => {
    setMe(await access.switchOrg(org));
    window.location.reload();
  };
  const signOut = async () => {
    await access.logout().catch(() => undefined);
    announceSessionChange(); // the app's other tabs follow (X-69)
    window.location.assign("/");
  };
  return (
    <AccessContext.Provider
      value={{ me, loading, providers, ...shell, startError, retryStart: start, can, canOwn, switchOrg, signOut, refresh }}
    >
      {children}
    </AccessContext.Provider>
  );
}

/** Wraps the app: the sign-in page when access control asks for a person and nobody is signed in. */
export function SignInGate({ children }: { children: ReactNode }) {
  const { me, loading, providers, startError, retryStart } = useAccess();
  const onSignInPage = window.location.pathname === "/signin";
  // the person and the sign-in options come in one call: until it answers, nothing opens
  if (loading)
    return (
      <div className="h-full grid place-items-center text-muted">
        <Loader2 className="animate-spin" size={20} />
      </div>
    );
  if (startError != null) return <StartFailed error={startError} onRetry={retryStart} />;
  const needed = !!me && !me.signed_in && !!providers?.available && (me.access_mode === "enforce" || onSignInPage);
  if (needed || onSignInPage) return <SignInPage providers={providers} />;
  return <>{children}</>;
}

/** The start call failed: nothing is known about the person or the app yet, so nothing opens (PF4). */
function StartFailed({ error, onRetry }: { error: unknown; onRetry: () => void }) {
  usePageTitle("Not available");
  return (
    <main className="h-full grid place-items-center bg-bg p-6">
      <div className="w-full max-w-md rounded-2xl border border-line bg-panel p-6 space-y-5">
        <div className="flex items-center gap-2">
          <Mark className="h-9 w-9 shrink-0" />
          <h1 className="text-lg font-semibold">{PRODUCT} could not start</h1>
        </div>
        <ErrorNotice error={error} onRetry={onRetry} />
      </div>
    </main>
  );
}

const SIGN_IN_ERRORS: Record<string, string> = {
  identity_rejected: "Your sign-in could not be confirmed. Please try again.",
  sign_in_refused:
    "You signed in, but no organization has given your account a role yet. Please ask an administrator of your organization to add you.",
  not_signed_in:
    "Your sign-in has ended (it expired, or you signed out in another window). Please sign in again to go back to where you were.",
};

function SignInPage({ providers }: { providers: Providers | null }) {
  const params = new URLSearchParams(window.location.search);
  const code = params.get("error");
  const reference = params.get("reference");
  const next = safeNext(params.get("next")); // the page the person was on when the session ended (X-69)
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  usePageTitle("Sign in");
  const done = () => window.location.assign(next);
  const persona = async (key: string) => {
    setBusy(key);
    setError(null);
    try {
      await access.devLogin(key);
      done();
    } catch (e) {
      setError(e);
      setBusy(null);
    }
  };
  return (
    <main className="h-full grid place-items-center bg-bg p-6">
      <div className="w-full max-w-md rounded-2xl border border-line bg-panel p-6 space-y-5">
        <div className="flex items-center gap-2">
          <Mark className="h-9 w-9 shrink-0" />
          <h1 className="text-lg font-semibold">Sign in to {PRODUCT}</h1>
        </div>
        {code && (
          <div role="alert" className="rounded-xl border border-bad/40 bg-bad/10 px-4 py-3 text-sm">
            {SIGN_IN_ERRORS[code] ?? "The sign-in did not complete. Please try again."}
            {reference && <div className="text-xs text-muted mt-1">Reference {reference}</div>}
          </div>
        )}
        <ErrorNotice error={error} compact />
        {providers?.sso && (
          <a href={`/auth/login?next=${encodeURIComponent(next)}`} className={`${btn.primary} w-full`}>
            <LogIn size={14} /> Sign in with single sign-on
          </a>
        )}
        {providers?.provider === "dev" && (
          <div className="space-y-2">
            <p className="text-sm text-muted">Choose who you are. Each person has the roles their groups give them.</p>
            <div className="grid gap-2">
              {providers.personas.map((p) => (
                <button key={p.key} onClick={() => persona(p.key)} disabled={!!busy} className={`${btn.secondary} justify-between w-full`}>
                  <span className="text-left">
                    {p.name}
                    {p.title && <span className="block text-xs font-normal text-muted">{p.title}</span>}
                  </span>
                  {busy === p.key ? <Loader2 size={14} className="animate-spin" /> : <LogIn size={14} />}
                </button>
              ))}
            </div>
          </div>
        )}
        {!providers?.available && (
          <p className="text-sm text-muted">Sign-in is not set up in this environment. Please contact your workspace administrator.</p>
        )}
      </div>
    </main>
  );
}

/** Sidebar footer: who is signed in, the active organization (switchable) and sign out. */
export function UserMenu({ collapsed, placement = "sidebar" }: { collapsed: boolean; placement?: "sidebar" | "header" }) {
  const header = placement === "header";
  const { me, switchOrg, signOut } = useAccess();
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
  if (!me?.signed_in || !me.principal) {
    if (!me || me.access_mode === "off") return null;
    return collapsed ? null : (
      <a href="/signin" className={`${btn.secondary} ${header ? "" : "w-full"}`}>
        <LogIn size={14} /> Sign in
      </a>
    );
  }
  const name = me.principal.display_name || me.principal.email || "Signed in";
  const initials = name
    .split(/\s+/)
    .map((w) => w[0])
    .join("")
    .slice(0, 2)
    .toUpperCase();
  const roles = [...(me.platform_roles ?? []), ...(me.roles ?? []).map((r) => r.replace("@org", ""))];
  return (
    <div ref={ref} className="relative">
      <button
        onClick={() => setOpen((o) => !o)}
        title={`${name} · ${me.active_org?.name ?? ""}`}
        aria-expanded={open}
        className={`${header ? "max-w-xs" : "w-full"} flex items-center gap-2 rounded-lg px-2 py-1.5 hover:bg-sunken text-left`}
      >
        <span className="h-7 w-7 shrink-0 rounded-full bg-accent/15 text-accent grid place-items-center text-xs font-semibold">
          {initials}
        </span>
        {!collapsed && (
          <span className="min-w-0 flex-1 max-sm:sr-only">
            <span className="block text-sm truncate">{name}</span>
            <span className="block text-xs text-muted truncate">{me.active_org?.name ?? "No organization"}</span>
          </span>
        )}
        {!collapsed && <ChevronDown size={14} className="text-muted shrink-0" />}
      </button>
      {open && (
        <div
          className={`absolute ${header ? "top-full right-0 mt-2" : "bottom-full left-0 mb-2"} w-72 rounded-xl border border-line bg-panel shadow-lg p-2 z-50 space-y-1`}
        >
          <div className="px-2 py-1.5">
            <div className="text-sm font-medium truncate">{name}</div>
            {me.principal.email && <div className="text-xs text-muted truncate">{me.principal.email}</div>}
            <div className="text-xs text-muted mt-1">Roles: {roles.length ? roles.join(", ") : "none"}</div>
            {me.access_mode === "audit" && <div className="text-xs text-warn mt-1">Access is recorded, not yet enforced</div>}
          </div>
          {(me.orgs ?? []).length > 0 && <div className="px-2 pt-1 text-xs text-muted">Organization</div>}
          {(me.orgs ?? []).map((o) => (
            <button
              key={o.org_id}
              onClick={() => o.org_id !== me.active_org?.org_id && switchOrg(o.org_id)}
              className="w-full flex items-center gap-2 rounded-lg px-2 py-1.5 text-sm hover:bg-sunken text-left"
            >
              <Building2 size={14} className="text-muted shrink-0" />
              <span className="flex-1 truncate">
                {o.name}
                {o.status !== "active" && <span className="text-xs text-muted"> ({o.status})</span>}
              </span>
              {o.org_id === me.active_org?.org_id && <Check size={14} className="text-accent" />}
            </button>
          ))}
          <div className="border-t border-line pt-1">
            <button onClick={signOut} className="w-full flex items-center gap-2 rounded-lg px-2 py-1.5 text-sm hover:bg-sunken text-left">
              <LogOut size={14} className="text-muted" /> Sign out
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

/** "View details" on a notice, for people holding error.details.view (ADR-023, item AC7): the actual
 *  error, traceback and log lines the server kept under the notice's reference. Nobody else sees the
 *  link, and the API refuses them too. */
export function ErrorDetailsLink({ reference }: { reference: string }) {
  const { me } = useAccess();
  const [open, setOpen] = useState(false);
  const [detail, setDetail] = useState<ErrorDetail | null>(null);
  const [error, setError] = useState<unknown>(null);
  if (!me?.signed_in || !me.permissions?.all.includes("error.details.view")) return null;
  const show = () => {
    setOpen(true);
    setError(null);
    access
      .errorDetails(reference)
      .then(setDetail)
      .catch((e) => setError(e));
  };
  const block = (title: string, lines: string[]) =>
    lines.length > 0 && (
      <div>
        <div className="text-xs font-medium text-muted mb-1">{title}</div>
        <pre className="text-xs font-mono whitespace-pre-wrap break-all rounded-lg bg-sunken p-3 max-h-72 overflow-y-auto scrollbar-thin">
          {lines.join("\n")}
        </pre>
      </div>
    );
  return (
    <>
      <button onClick={show} className={btn.link}>
        View details
      </button>
      {open && (
        <Modal
          wide
          title="Error details"
          subtitle={`Reference ${reference} · visible to administrators only; kept for 24 hours`}
          onClose={() => setOpen(false)}
        >
          {error ? (
            <p className="text-sm text-muted">
              The details for this reference are no longer kept (they last 24 hours and are not shared between app instances), or they
              belong to another organization. The server log still has the reference.
            </p>
          ) : !detail ? (
            <div className="grid place-items-center p-6 text-muted">
              <Loader2 size={16} className="animate-spin" />
            </div>
          ) : (
            <div className="space-y-4 text-sm">
              <div className="text-xs text-muted">
                {detail.occurred_at} · {detail.method} {detail.path} · {detail.status} {detail.code}
                {detail.org_id ? ` · ${detail.org_id}` : ""}
              </div>
              {block("Error", detail.error)}
              {block("Log lines of this request", detail.log_lines)}
              {block("Traceback (last lines)", detail.traceback)}
            </div>
          )}
        </Modal>
      )}
    </>
  );
}
