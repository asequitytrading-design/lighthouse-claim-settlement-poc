// AI Gateway, connection to Kong (ADR-042): what to ask for, the settings in force, a test, and save.
// A key or token is only ever sent to the server; the page learns whether one is there, never its value.
import { ReactNode, useEffect, useState } from "react";
import { ArrowLeft, Check, Loader2, Minus, Trash2, TriangleAlert, X } from "lucide-react";
import { api, ApiError, ConnectionCheck, ConnectionFields, fmt, GatewayConnection as Connection } from "../api";
import { announce } from "./a11y";
import { ConfirmDialog } from "./Confirm";
import Page, { Card } from "./Page";
import { Badge, btn, CodeBlock, ErrorNotice } from "./ui";

const input = "mt-1 w-full rounded-lg border border-line bg-bg px-3 py-1.5 text-sm";
const ASK = `1. The address for model calls, for example https://kong.example.com/ai
2. A key for the platform itself, and the name of the header that carries it (usually apikey)
3. One route per model below that address, for example /ai/small
   with the route name "small" and the plugins key-auth and ai-proxy
4. The Admin API address, reachable from the platform's servers only
5. An Admin API token (paid Kong) whose role may
   - read services, routes and plugins
   - create, change and delete consumers, their key-auth keys and their ACL groups
   - create and change the plugins acl and ai-proxy on those routes
6. The workspace name (paid Kong, if not "default")
7. The names of the models the routes may use
8. A log plugin for all routes, to count calls and cost per agent
Kong must run with a database. Without one its Admin API is read-only.`;
const STATE: Record<Connection["key_state"], string> = {
  stored: "One is stored. Leave empty to keep it.",
  deployment: "The deployment provides one. Leave empty to keep it.",
  missing: "None is set.",
  unreadable: "The stored one can no longer be read. Enter it again.",
  none: "None is set.",
};
const ICON = {
  ok: <Check size={16} className="text-ok" />,
  warning: <TriangleAlert size={16} className="text-warn" />,
  failed: <X size={16} className="text-bad" />,
  skipped: <Minus size={16} className="text-muted" />,
};
const WORD = { ok: "Works", warning: "Attention", failed: "Does not work", skipped: "Not checked" };

const start = (c: Connection): ConnectionFields => ({
  base_url: c.base_url ?? "",
  key_header: c.key_header,
  key: "",
  managed: c.managed,
  admin_url: c.admin_url ?? "",
  token: "",
  no_token: c.token_state === "none",
  workspace: c.workspace ?? "",
  environment: c.environment,
  models: c.models.join("\n"),
});
const host = (url: string) => {
  try {
    return new URL(url).host;
  } catch {
    return "";
  }
};

function Checks({ rows }: { rows: ConnectionCheck[] }) {
  return (
    <ul className="mt-4 border-t border-line divide-y divide-line text-sm" aria-label="Result of the test">
      {rows.map((r) => (
        <li key={r.name} className="py-2 flex gap-3">
          <span className="mt-0.5 shrink-0" aria-hidden>
            {ICON[r.status]}
          </span>
          <div>
            <span className="font-medium">{r.name}</span> <span className="sr-only">{WORD[r.status]}:</span>
            <p className="text-muted">{r.detail}</p>
          </div>
        </li>
      ))}
    </ul>
  );
}

export default function GatewayConnectionPage({ onBack }: { onBack: () => void }) {
  const [saved, setSaved] = useState<Connection | null>(null);
  const [form, setForm] = useState<ConnectionFields | null>(null);
  const [fields, setFields] = useState<Record<string, string>>({});
  const [checks, setChecks] = useState<ConnectionCheck[] | null>(null);
  const [note, setNote] = useState<{ ok: boolean; text: string } | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState<"test" | "save" | "reset" | null>(null);
  const [asking, setAsking] = useState(false);
  const show = (c: Connection) => {
    setSaved(c);
    setForm(start(c));
  };
  useEffect(() => {
    api.gatewayConnection().then(show).catch(setError);
  }, []);
  const set = <K extends keyof ConnectionFields>(key: K, value: ConnectionFields[K]) => {
    setForm((f) => f && { ...f, [key]: value });
    setFields(({ [key]: _, ...rest }) => rest);
    setChecks(null);
    setNote(null);
  };
  const say = (ok: boolean, text: string) => {
    setNote({ ok, text });
    announce(text);
  };

  const run = async (what: "test" | "save" | "reset") => {
    if (!form) return;
    setBusy(what);
    setError(null);
    setFields({});
    setChecks(null);
    setNote(null);
    setAsking(false);
    try {
      if (what === "test") {
        const r = await api.testGatewayConnection(form);
        setChecks(r.checks);
        say(r.passed, r.passed ? "The connection works. Nothing was saved." : "The connection does not work yet.");
      } else {
        const r = what === "save" ? await api.saveGatewayConnection(form) : await api.resetGatewayConnection();
        show(r);
        setChecks(r.checks ?? null);
        const agents =
          r.written == null
            ? ""
            : r.written.failed === null
              ? " The agents could not be written yet; Nebula tries again by itself."
              : ` ${r.written.agents} agents are in Kong${r.written.failed ? `, ${r.written.failed} follow at the next check` : ""}.`;
        say(
          true,
          (what === "save" ? "Saved. Every part of Nebula uses it within a minute." : "The deployment's own settings are in use again.") +
            agents,
        );
      }
    } catch (e) {
      if (e instanceof ApiError) {
        try {
          const d = JSON.parse(e.detail);
          if (d.fields || d.checks) {
            setFields(d.fields ?? {});
            setChecks(d.checks ?? null);
            say(false, d.message);
            return;
          }
        } catch {
          /* a notice */
        }
      }
      setError(e);
    } finally {
      setBusy(null);
    }
  };

  const row = (
    label: string,
    key: keyof ConnectionFields,
    help: ReactNode,
    control: (id: string, note: string) => ReactNode,
    wide = false,
  ) => {
    const id = `connection-${key}`;
    return (
      <div className={wide ? "md:col-span-2" : ""}>
        <label htmlFor={id} className="text-sm font-medium">
          {label}
        </label>
        {control(id, `${id}-note`)}
        {fields[key] ? (
          <p id={`${id}-note`} role="alert" className="text-xs text-bad mt-1">
            {label} {fields[key]}.
          </p>
        ) : (
          <p id={`${id}-note`} className="text-xs text-muted mt-1">
            {help}
          </p>
        )}
      </div>
    );
  };
  const text = (
    label: string,
    key: "base_url" | "key_header" | "key" | "admin_url" | "token" | "workspace" | "environment",
    help: ReactNode,
    placeholder = "",
    off = false,
  ) =>
    row(label, key, help, (id, n) => (
      <input
        id={id}
        aria-describedby={n}
        aria-invalid={!!fields[key]}
        value={form![key]}
        placeholder={placeholder}
        disabled={off}
        spellCheck={false}
        type={key === "key" || key === "token" ? "password" : "text"}
        autoComplete={key === "key" || key === "token" ? "new-password" : "off"}
        onChange={(e) => set(key, e.target.value)}
        className={`${input} disabled:text-muted disabled:bg-sunken`}
      />
    ));
  const moved = saved && form && form.managed && saved.agents > 0 && saved.managed && host(form.admin_url) !== host(saved.admin_url ?? "");

  return (
    <Page title="Kong connection" subtitle="How Nebula reaches your AI gateway">
      <button onClick={onBack} className={btn.back}>
        <ArrowLeft size={15} /> AI Gateway
      </button>
      {!form && <ErrorNotice error={error} className="mt-4" />}
      {!form && error == null && <Card className="p-4 mt-3 text-sm text-muted">Loading the connection…</Card>}
      {form && saved && (
        <div className="mt-3 max-w-4xl space-y-4">
          <Card className="p-4">
            <div className="flex flex-wrap items-center gap-2 text-sm">
              <Badge tone={saved.source === "app" ? "ok" : "muted"}>
                {saved.source === "app" ? "configured here" : "from the deployment"}
              </Badge>
              <span className="text-muted">
                {saved.source === "app"
                  ? `Last saved ${fmt.when(saved.updated_at)}${saved.updated_by ? ` by ${saved.updated_by}` : ""}`
                  : "These settings came with the deployment. Save to replace them."}
              </span>
            </div>
            <details className="mt-3" open={saved.source !== "app"}>
              <summary className="cursor-pointer text-sm font-medium">What you need first</summary>
              <ol className="list-decimal pl-5 mt-2 space-y-2 text-sm">
                <li>
                  Send this list to the team that runs Kong:
                  <div className="mt-2">
                    <CodeBlock code={ASK} label="request for the Kong team" />
                  </div>
                </li>
                <li>
                  {saved.can_store_secrets ? (
                    "Nebula can store the key and the token encrypted. Nothing to do."
                  ) : (
                    <>
                      Ask whoever deploys Nebula to set <code>LIGHTHOUSE_SECRETS_KEY</code> (at least 32 random characters, from the secret
                      store) and restart it. Without it, no key or token can be stored here.
                    </>
                  )}
                </li>
                <li>
                  Nebula's servers must be able to reach both addresses. For a private certificate authority, the deployment sets{" "}
                  <code>SSL_CERT_FILE</code>.
                </li>
                <li>
                  Fill in the form, press <b>Test connection</b>, then <b>Save connection</b>.
                </li>
              </ol>
            </details>
          </Card>
          <Card className="p-4">
            <h2 className="font-medium">1. Model calls</h2>
            <div className="grid md:grid-cols-2 gap-x-6 gap-y-4 mt-3">
              <div className="md:col-span-2">
                {text(
                  "Address",
                  "base_url",
                  "Without the model's route: Nebula adds /small, /medium and so on.",
                  "https://kong.example.com/ai",
                )}
              </div>
              {text("Key header", "key_header", "The header Kong reads the key from.")}
              {text(
                "Platform key",
                "key",
                STATE[saved.key_state],
                saved.key_state === "stored" || saved.key_state === "deployment" ? "••••••••" : "",
              )}
            </div>
          </Card>
          <Card className="p-4">
            <h2 className="font-medium">2. Agents and keys</h2>
            <label className="flex items-start gap-2 mt-3 text-sm">
              <input type="checkbox" className="mt-0.5" checked={form.managed} onChange={(e) => set("managed", e.target.checked)} />
              <span>
                Let Nebula manage agents and their keys in this Kong
                <span className="block text-xs text-muted">
                  Needed for keys per agent, stopping an agent and changing the model behind an alias.
                </span>
              </span>
            </label>
            {form.managed && (
              <div className="grid md:grid-cols-2 gap-x-6 gap-y-4 mt-4">
                <div className="md:col-span-2">
                  {text(
                    "Admin API address",
                    "admin_url",
                    "Usually another port or host than the address for model calls.",
                    "https://kong-admin.example.com",
                  )}
                </div>
                <div>
                  {text(
                    "Admin API token",
                    "token",
                    form.no_token ? "Open-source Kong has none; its network protects it." : STATE[saved.token_state],
                    saved.token_state === "stored" || saved.token_state === "deployment" ? "••••••••" : "",
                    form.no_token,
                  )}
                  <label className="flex items-center gap-2 mt-2 text-sm">
                    <input
                      type="checkbox"
                      checked={form.no_token}
                      onChange={(e) => {
                        set("no_token", e.target.checked);
                        if (e.target.checked) set("token", "");
                      }}
                    />
                    No token
                  </label>
                </div>
                {text("Workspace", "workspace", "Paid Kong only. Empty: default.")}
                {text(
                  "Environment name",
                  "environment",
                  "Marks what this Nebula creates in Kong. Every Nebula on the same Kong needs its own name.",
                )}
                {row(
                  "Offered models",
                  "models",
                  "One per line, as Kong's provider names them. An alias can be moved to one of these.",
                  (id, n) => (
                    <textarea
                      id={id}
                      aria-describedby={n}
                      aria-invalid={!!fields.models}
                      rows={4}
                      spellCheck={false}
                      value={form.models}
                      onChange={(e) => set("models", e.target.value)}
                      className={input}
                    />
                  ),
                )}
              </div>
            )}
          </Card>
          <Card className="p-4">
            <h2 className="font-medium">3. Test and save</h2>
            <p className="text-sm text-muted mt-1">
              The test calls no model. It creates a consumer in Kong for a few seconds and removes it.
            </p>
            {moved && (
              <p className="text-sm text-warn mt-2">
                This is another Kong: every agent needs a new key there. Agents and keys in the Kong used until now stay, so ask its team to
                remove them.
              </p>
            )}
            <div className="flex flex-wrap gap-2 mt-3">
              <button onClick={() => run("save")} disabled={busy != null} className={btn.primary}>
                {busy === "save" && <Loader2 size={14} className="animate-spin" />}Save connection
              </button>
              <button onClick={() => run("test")} disabled={busy != null} className={btn.secondary}>
                {busy === "test" && <Loader2 size={14} className="animate-spin" />}Test connection
              </button>
              {saved.source === "app" && !asking && (
                <button onClick={() => setAsking(true)} disabled={busy != null} className={btn.link}>
                  Use the deployment's settings
                </button>
              )}
            </div>
            {asking && (
              <ConfirmDialog
                title="Remove this connection?"
                subtitle="AI gateway"
                action="Remove connection"
                icon={Trash2}
                onClose={() => setAsking(false)}
                onConfirm={() => run("reset")}
              >
                <p>
                  The connection saved here, with its key and token, is deleted, and the deployment's own settings are used instead. This is
                  for every organization.
                </p>
                <p>If they point at another Kong, every agent needs a new key there.</p>
              </ConfirmDialog>
            )}
            {note && <p className={`text-sm mt-3 ${note.ok ? "text-ok" : "text-bad"}`}>{note.text}</p>}
            {checks && <Checks rows={checks} />}
            <ErrorNotice error={error} className="mt-4" />
          </Card>
        </div>
      )}
    </Page>
  );
}
