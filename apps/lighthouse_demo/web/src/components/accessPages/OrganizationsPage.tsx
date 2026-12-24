import { Ban, Building2, Loader2, Pencil, Plus, RotateCcw } from "lucide-react";
import { useState } from "react";
import { access, Org } from "../../api";
import { useAccess } from "../Access";
import { ConfirmDialog } from "../Confirm";
import Page, { Card } from "../Page";
import { Badge, btn, Empty, ErrorNotice, IconButton, Pagination, usePageState } from "../ui";
import { th, td, DEFAULT_ORG_ID, DEFAULT_ORG_LOCKED } from "./shared";
import { NotSignedIn } from "./AccessPage";
import { RenameOrg, CreateOrg } from "./OrgDialogs";
import { useOrganizations } from "./useAccessData";

export function OrganizationsPage() {
  const { me, can } = useAccess();
  const pager = usePageState([]);
  const { rows, total, error, load } = useOrganizations(pager, me?.signed_in);
  const [creating, setCreating] = useState(false);
  const [suspending, setSuspending] = useState<Org | null>(null);
  const [reactivating, setReactivating] = useState<Org | null>(null);
  const [renaming, setRenaming] = useState<Org | null>(null);
  if (!me?.signed_in) return <NotSignedIn />;
  return (
    <Page
      title="Organizations"
      subtitle="Each has its own members, prompts, data and costs"
      actions={
        can("org.create") ? (
          <button onClick={() => setCreating(true)} className={btn.primary}>
            <Plus size={14} /> Create organization
          </button>
        ) : undefined
      }
    >
      <Card>
        <ErrorNotice error={error} className="m-3" compact />
        {rows === null ? (
          <div className="p-6 grid place-items-center text-muted">
            <Loader2 size={16} className="animate-spin" />
          </div>
        ) : rows.length === 0 ? (
          <Empty>No organizations.</Empty>
        ) : (
          <table className="w-full text-sm">
            <thead className="text-xs text-muted border-b border-line">
              <tr>
                <th className={th}>Organization</th>
                <th className={th}>ID</th>
                <th className={th}>Status</th>
                <th className={th}>Self-approval</th>
                <th className={th}>Actions</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((o) => (
                <tr key={o.org_id} className="border-b border-line last:border-0">
                  <td className={td}>
                    <span className="inline-flex items-center gap-2">
                      <Building2 size={14} className="text-muted" />
                      {o.name}
                    </span>
                    {o.org_id === me.active_org?.org_id && (
                      <span className="ml-2">
                        <Badge tone="accent">active</Badge>
                      </span>
                    )}
                  </td>
                  <td className={`${td} font-mono text-xs`}>{o.org_id}</td>
                  <td className={td}>
                    <Badge tone={o.status === "active" ? "ok" : "warn"}>{o.status}</Badge>
                  </td>
                  <td className={td}>
                    <Badge tone={o.self_approval === "blocked" ? "muted" : "accent"}>
                      {o.self_approval === "blocked" ? "another person approves" : "allowed"}
                    </Badge>
                  </td>
                  <td className={`${td} text-right`}>
                    <span className="inline-flex items-center gap-1">
                      {can("org.rename") && (
                        <IconButton
                          icon={Pencil}
                          label={`Rename ${o.name}`}
                          tip="Rename this organization"
                          blocked={o.org_id === DEFAULT_ORG_ID ? DEFAULT_ORG_LOCKED : null}
                          disabled={o.org_id === DEFAULT_ORG_ID}
                          onClick={() => setRenaming(o)}
                        />
                      )}
                      {can("org.manage") &&
                        (o.status === "active" ? (
                          <IconButton
                            icon={Ban}
                            danger
                            label={`Suspend ${o.name}`}
                            tip="Suspend this organization"
                            blocked={o.org_id === DEFAULT_ORG_ID ? DEFAULT_ORG_LOCKED : null}
                            disabled={o.org_id === DEFAULT_ORG_ID}
                            onClick={() => setSuspending(o)}
                          />
                        ) : (
                          <IconButton
                            icon={RotateCcw}
                            label={`Reactivate ${o.name}`}
                            tip="Reactivate this organization"
                            onClick={() => setReactivating(o)}
                          />
                        ))}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <Pagination total={total} page={pager.page} size={pager.size} onPage={pager.setPage} onSize={pager.setSize} />
      </Card>
      {suspending && (
        <ConfirmDialog
          title={`Suspend ${suspending.name}?`}
          subtitle="Organization"
          action="Suspend organization"
          icon={Ban}
          check={() => access.orgImpact(suspending.org_id)}
          onClose={() => setSuspending(null)}
          onConfirm={() =>
            access.setOrgStatus(suspending.org_id, "suspended").then(() => {
              setSuspending(null);
              load();
            })
          }
        >
          <p>
            Nobody but a platform administrator can work in <b>{suspending.name}</b> while it is suspended. Nothing is deleted, and you can
            reactivate it at any time.
          </p>
        </ConfirmDialog>
      )}
      {reactivating && (
        <ConfirmDialog
          title={`Reactivate ${reactivating.name}?`}
          subtitle="Organization"
          action="Reactivate organization"
          icon={RotateCcw}
          onClose={() => setReactivating(null)}
          onConfirm={() =>
            access.setOrgStatus(reactivating.org_id, "active").then(() => {
              setReactivating(null);
              load();
            })
          }
        >
          <p>
            The people of <b>{reactivating.name}</b> can sign in and work again, with the roles they had. Nothing was deleted.
          </p>
        </ConfirmDialog>
      )}
      {renaming && (
        <RenameOrg
          org={renaming}
          onClose={() => setRenaming(null)}
          onDone={() => {
            setRenaming(null);
            load();
          }}
        />
      )}
      {creating && (
        <CreateOrg
          onClose={() => setCreating(false)}
          onDone={() => {
            setCreating(false);
            load();
          }}
        />
      )}
    </Page>
  );
}
