// Access & roles and Organizations (ADR-028, items AC6, UM2 and UM4). People, group mappings and the audit of the
// active organization, its settings (self-approval, AC13) and the platform roles; organizations for platform administrators.
// Lists page on the server; every change goes through the API's rules (who manages whom, UM-D6; nobody changes their own
// roles; every org keeps an admin).
import { Pencil } from "lucide-react";
import { useEffect, useState } from "react";
import { access, RoleInfo } from "../../api";
import { useAccess } from "../Access";
import Page, { Card } from "../Page";
import { btn, IconButton, Tabs } from "../ui";
import { DEFAULT_ORG_ID, DEFAULT_ORG_LOCKED } from "./shared";
import { People } from "./People";
import { PlatformRoles } from "./PlatformRoles";
import { Groups } from "./Groups";
import { Audit } from "./Audit";
import { Settings } from "./Settings";
import { RoleGuide } from "./RoleGuide";
import { RenameOrg } from "./OrgDialogs";

export function NotSignedIn() {
  return (
    <Page title="Access & roles" subtitle="Who can do what in each organization">
      <Card className="p-6 text-sm text-muted">
        Access control is not active for this session.{" "}
        <a className={btn.link} href="/signin">
          Sign in
        </a>{" "}
        to see your organization's members and roles.
      </Card>
    </Page>
  );
}

export function AccessPage() {
  const { me, can, refresh } = useAccess();
  const [renaming, setRenaming] = useState(false);
  const [tab, setTab] = useState<"people" | "platform" | "groups" | "settings" | "audit">("people");
  const [roles, setRoles] = useState<RoleInfo[]>([]);
  useEffect(() => {
    if (me?.signed_in)
      access
        .roles()
        .then(setRoles)
        .catch(() => setRoles([]));
  }, [me?.signed_in]);
  if (!me?.signed_in || !me.active_org) return <NotSignedIn />;
  const org = me.active_org;
  const orgRoles = roles.filter((r) => r.scope === "org");
  return (
    <Page
      title="Access & roles"
      subtitle={org.name}
      actions={
        can("org.rename") ? (
          <IconButton
            icon={Pencil}
            label={`Rename ${org.name}`}
            tip="Rename this organization"
            blocked={org.org_id === DEFAULT_ORG_ID ? DEFAULT_ORG_LOCKED : null}
            disabled={org.org_id === DEFAULT_ORG_ID}
            onClick={() => setRenaming(true)}
          />
        ) : undefined
      }
    >
      {renaming && (
        <RenameOrg
          org={org}
          onClose={() => setRenaming(false)}
          onDone={() => {
            setRenaming(false);
            refresh();
          }}
        />
      )}
      <Tabs
        tabs={[
          { id: "people", label: "People" },
          ...(can("access.grant.any") ? [{ id: "platform" as const, label: "Platform roles" }] : []),
          { id: "groups", label: "Identity-provider groups" },
          { id: "settings" as const, label: "Settings" },
          ...(can("access.audit.view") ? [{ id: "audit" as const, label: "Audit" }] : []),
        ]}
        value={tab}
        onChange={setTab}
      />
      {tab === "people" && <People org={org} roles={orgRoles} me={me.principal?.principal_id} />}
      {tab === "platform" && <PlatformRoles me={me.principal?.principal_id} />}
      {tab === "groups" && <Groups org={org} roles={orgRoles} manage={can("org.member.manage")} />}
      {tab === "settings" && <Settings org={org} manage={can("org.settings.manage")} />}
      {tab === "audit" && <Audit org={org} />}
      <RoleGuide roles={roles} />
    </Page>
  );
}
