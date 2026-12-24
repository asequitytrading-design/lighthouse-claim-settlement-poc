import { Loader2 } from "lucide-react";
import { useState } from "react";
import { access, Org } from "../../api";
import { useAccess } from "../Access";
import { Card } from "../Page";
import { Badge, ErrorNotice } from "../ui";

// Organization settings (AC13, ADR-029): may the author of a prompt version approve and publish it?
const SELF_APPROVAL = [
  {
    value: "allowed" as const,
    label: "Allowed",
    text: "The author of a version may approve and publish it. The decision is recorded as self-approved and marked on Review & Publish. Suits experiments and small teams.",
  },
  {
    value: "blocked" as const,
    label: "Another person approves",
    text: "A developer, reviewer or org admin other than the author approves and publishes. Use it for work heading to production.",
  },
];

export function Settings({ org, manage }: { org: Org; manage: boolean }) {
  const { refresh } = useAccess();
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const current = org.self_approval ?? "allowed";
  const choose = async (value: "allowed" | "blocked") => {
    if (value === current) return;
    setSaving(true);
    setError(null);
    try {
      await access.setSelfApproval(org.org_id, value);
      await refresh();
    } catch (e) {
      setError(e);
    } finally {
      setSaving(false);
    }
  };
  return (
    <Card className="p-4 space-y-3">
      <div>
        <div className="text-sm font-medium">Self-approval of prompt versions</div>
        <div className="text-xs text-muted">
          May authors approve their own prompt versions?{!manage && " Only an org admin changes this."}
        </div>
      </div>
      <ErrorNotice error={error} compact />
      <div className="grid md:grid-cols-2 gap-2">
        {SELF_APPROVAL.map((o) => (
          <label
            key={o.value}
            className={`rounded-lg border p-3 text-sm flex gap-2 ${current === o.value ? "border-accent bg-accent/5" : "border-line"} ${manage && !saving ? "cursor-pointer hover:bg-sunken" : "opacity-80"}`}
          >
            <input
              type="radio"
              name="self-approval"
              className="mt-1"
              checked={current === o.value}
              disabled={!manage || saving}
              onChange={() => choose(o.value)}
            />
            <span>
              <span className="font-medium">{o.label}</span>
              {current === o.value && (
                <span className="ml-2">
                  <Badge tone="accent">current</Badge>
                </span>
              )}
              <span className="block text-xs text-muted mt-0.5">{o.text}</span>
            </span>
          </label>
        ))}
      </div>
      {saving && (
        <div className="text-xs text-muted">
          <Loader2 size={12} className="inline animate-spin mr-1" />
          Saving…
        </div>
      )}
    </Card>
  );
}
