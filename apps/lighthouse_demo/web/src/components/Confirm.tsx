// Retire, archive, delete, remove and revoke always ask first, and say what stands in the way and what else changes
// (X-46, docs/brand-guidelines.md section 5). The answer comes from the server's GET .../impact, which runs the
// checks of the action itself. tests/test_brand_rules.py keeps destructive calls inside these dialogs.
import { ReactNode, useCallback, useEffect, useState } from "react";
import { Archive, Loader2, LucideIcon } from "lucide-react";
import { Impact } from "../api";
import { btn, ErrorNotice, Modal } from "./ui";

type Check = { loading: boolean; impact: Impact | null; error: unknown };

/** Asks ``check`` again whenever ``key`` changes; the last question wins. No ``check``: nothing can depend on it. */
export function useImpact(check: (() => Promise<Impact>) | undefined, key = ""): Check & { clear: boolean } {
  const [state, setState] = useState<Check>({ loading: !!check, impact: null, error: null });
  const ask = useCallback(() => check, [key]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    const run = ask();
    if (!run) {
      setState({ loading: false, impact: null, error: null });
      return;
    }
    let current = true;
    setState({ loading: true, impact: null, error: null });
    run()
      .then((impact) => {
        if (current) setState({ loading: false, impact, error: null });
      })
      .catch((error) => {
        if (current) setState({ loading: false, impact: null, error });
      });
    return () => {
      current = false;
    };
  }, [ask]);
  return { ...state, clear: !state.loading && !state.error && !state.impact?.blockers.length };
}

export function ImpactView({ check, children }: { check: Check; children?: ReactNode }) {
  const { loading, impact, error } = check;
  const sentence = (text: string) => text.charAt(0).toUpperCase() + text.slice(1) + (/[.!?]$/.test(text) ? "" : ".");
  if (loading)
    return (
      <div role="status" className="text-muted">
        <Loader2 size={14} className="inline animate-spin mr-2" />
        Checking what depends on it…
      </div>
    );
  if (error) return <ErrorNotice error={error} compact />;
  if (impact?.blockers.length)
    return (
      <div role="alert" className="rounded-lg border border-bad/40 bg-bad/10 px-3 py-2 space-y-1">
        <div className="font-medium text-bad">Not possible yet</div>
        <ul className="list-disc ml-5">
          {impact.blockers.map((b) => (
            <li key={b}>{sentence(b)}</li>
          ))}
        </ul>
        {impact.next.length > 0 && <div>{sentence(`please ${impact.next.join(", and ")}`)}</div>}
      </div>
    );
  return (
    <>
      {children}
      {!!impact?.effects.length && (
        <div className="rounded-lg border border-warn/40 bg-warn/10 px-3 py-2 space-y-1">
          <div className="font-medium">What else changes</div>
          <ul className="list-disc ml-5">
            {impact.effects.map((e) => (
              <li key={e}>{e}</li>
            ))}
          </ul>
        </div>
      )}
    </>
  );
}

/** ``children``: what happens, in a sentence or two. ``onConfirm`` does it and closes; an error keeps the dialog open. */
export function ConfirmDialog({
  title,
  subtitle,
  action,
  icon: Icon = Archive,
  check,
  reason,
  onConfirm,
  onClose,
  children,
}: {
  title: string;
  subtitle?: ReactNode;
  action: string;
  icon?: LucideIcon;
  check?: () => Promise<Impact>;
  reason?: { label: string; min: number; max: number };
  onConfirm: (reason: string) => Promise<unknown>;
  onClose: () => void;
  children: ReactNode;
}) {
  const impact = useImpact(check);
  const [why, setWhy] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const blocked = !!impact.impact?.blockers.length;
  const run = async () => {
    setBusy(true);
    setError(null);
    try {
      await onConfirm(why.trim());
    } catch (e) {
      setError(e);
      setBusy(false);
    }
  };
  return (
    <Modal
      title={title}
      subtitle={subtitle}
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose} className={btn.secondary}>
            {blocked ? "Close" : "Cancel"}
          </button>
          {!blocked && (
            <button onClick={run} disabled={busy || !impact.clear || why.trim().length < (reason?.min ?? 0)} className={btn.reject}>
              {busy ? <Loader2 size={14} className="animate-spin" /> : <Icon size={14} />} {action}
            </button>
          )}
        </>
      }
    >
      <div className="text-sm space-y-3">
        <ErrorNotice error={error} compact />
        <ImpactView check={impact}>
          <div className="space-y-2">{children}</div>
        </ImpactView>
        {reason && impact.clear && (
          <label className="block">
            {reason.label}
            <input
              value={why}
              maxLength={reason.max}
              onChange={(e) => setWhy(e.target.value)}
              className="mt-1 w-full rounded-lg border border-line bg-bg px-3 py-1.5"
            />
          </label>
        )}
      </div>
    </Modal>
  );
}
