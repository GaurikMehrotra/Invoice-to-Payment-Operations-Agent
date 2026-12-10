"use client";

import { useState } from "react";
import { dt, money } from "@/lib/format";
import { DataTable, ErrorBox, PageHeader, Section, useAction, useApi } from "@/components/common";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, Input } from "@/components/ui/input";

type U = { membership_id: string; user_id: string; email: string; full_name: string; roles: string[]; is_active: boolean; approval_limit: string | null; approval_limit_currency: string | null; last_login_at: string | null };
type Role = { key: string; name: string; description: string; human: boolean; permissions: string[] };

export default function Users() {
  const users = useApi<U[]>("/api/org/users");
  const roles = useApi<Role[]>("/api/org/roles");
  const [edit, setEdit] = useState<U | null>(null);
  const [invite, setInvite] = useState(false);
  return (
    <>
      <PageHeader title="Users & roles" description="Role-based access from a reviewed static matrix. Separation of duties is enforced in addition to roles: nobody can approve an invoice they uploaded or requested, and administrators cannot bypass approval policy." actions={<Button onClick={() => setInvite(true)}>Add user</Button>} />
      <ErrorBox error={users.error} />
      <Section title="Members">
        <DataTable rows={users.data} rowKey={(u) => u.membership_id} onRow={setEdit} cols={[
          { key: "n", header: "Name", cell: (u) => <><div className="font-medium">{u.full_name}</div><div className="text-xs text-muted-foreground">{u.email}</div></> },
          { key: "r", header: "Roles", cell: (u) => <div className="flex flex-wrap gap-1">{u.roles.map((r) => <Badge key={r} variant="secondary">{r}</Badge>)}</div> },
          { key: "l", header: "Approval limit", cell: (u) => u.approval_limit === null ? "—" : money(u.approval_limit, u.approval_limit_currency) },
          { key: "a", header: "Active", cell: (u) => u.is_active ? "yes" : <Badge variant="destructive">deactivated</Badge> },
          { key: "t", header: "Last sign-in", cell: (u) => dt(u.last_login_at) },
        ]} />
      </Section>
      <Section title="Role matrix" className="mt-4">
        <DataTable rows={roles.data} rowKey={(r) => r.key} cols={[
          { key: "n", header: "Role", cell: (r) => <><div className="font-medium">{r.name}</div><code className="text-[11px] text-muted-foreground">{r.key}</code>{!r.human && <Badge variant="warning" className="ml-1">service</Badge>}</> },
          { key: "d", header: "Description", cell: (r) => r.description },
          { key: "p", header: "Permissions", cell: (r) => <div className="flex flex-wrap gap-1">{r.permissions.map((p) => <code key={p} className="rounded bg-muted px-1 text-[10px]">{p}</code>)}</div> },
        ]} />
      </Section>
      {edit && <EditUser u={edit} roles={roles.data || []} onClose={() => setEdit(null)} />}
      {invite && <Invite roles={roles.data || []} onClose={() => setInvite(false)} />}
    </>
  );
}

function RolePicker({ roles, value, onChange }: { roles: Role[]; value: string[]; onChange: (v: string[]) => void }) {
  return (
    <div className="grid grid-cols-2 gap-1 text-sm">
      {roles.filter((r) => r.human).map((r) => (
        <label key={r.key} className="flex items-center gap-1.5"><input type="checkbox" checked={value.includes(r.key)} onChange={(e) => onChange(e.target.checked ? [...value, r.key] : value.filter((x) => x !== r.key))} />{r.name}</label>
      ))}
    </div>
  );
}

function EditUser({ u, roles, onClose }: { u: U; roles: Role[]; onClose: () => void }) {
  const [r, setR] = useState(u.roles);
  const [limit, setLimit] = useState(u.approval_limit ?? "");
  const [cur, setCur] = useState(u.approval_limit_currency ?? "");
  const [active, setActive] = useState(u.is_active);
  const act = useAction<Record<string, unknown>>("PATCH", `/api/org/users/${u.membership_id}`);
  return (
    <Dialog open onClose={onClose} title={`Edit ${u.full_name}`}>
      <div className="space-y-3">
        <Field label="Roles"><RolePicker roles={roles} value={r} onChange={setR} /></Field>
        <div className="grid grid-cols-2 gap-3">
          <Field label="Approval limit" hint="Exact decimal; blank = no limit set"><Input value={limit} onChange={(e) => setLimit(e.target.value)} /></Field>
          <Field label="Limit currency" hint="Limits only apply to invoices in this currency"><Input maxLength={3} value={cur} onChange={(e) => setCur(e.target.value.toUpperCase())} /></Field>
        </div>
        <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={active} onChange={(e) => setActive(e.target.checked)} /> Active</label>
        <ErrorBox error={act.error} />
        <div className="flex justify-end gap-2"><Button variant="ghost" onClick={onClose}>Close</Button>
          <Button disabled={act.isPending} onClick={() => act.mutate({ roles: r, approval_limit: limit === "" ? null : limit, approval_limit_currency: cur || null, is_active: active }, { onSuccess: onClose })}>Save</Button></div>
      </div>
    </Dialog>
  );
}

function Invite({ roles, onClose }: { roles: Role[]; onClose: () => void }) {
  const [f, setF] = useState({ email: "", full_name: "", roles: ["ap_clerk"], approval_limit: "", approval_limit_currency: "" });
  const act = useAction<Record<string, unknown>, { temporary_password?: string }>("POST", "/api/org/users");
  return (
    <Dialog open onClose={onClose} title="Add user">
      {act.data ? (
        <div className="space-y-3 text-sm">
          <p>User added. {act.data.temporary_password ? <>Temporary password (shown once, share it securely): <code className="rounded bg-muted px-1">{act.data.temporary_password}</code></> : "They can sign in with their existing account."}</p>
          <div className="flex justify-end"><Button onClick={onClose}>Done</Button></div>
        </div>
      ) : (
        <div className="space-y-3">
          <Field label="Email"><Input value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} /></Field>
          <Field label="Full name"><Input value={f.full_name} onChange={(e) => setF({ ...f, full_name: e.target.value })} /></Field>
          <Field label="Roles"><RolePicker roles={roles} value={f.roles} onChange={(v) => setF({ ...f, roles: v })} /></Field>
          <div className="grid grid-cols-2 gap-3">
            <Field label="Approval limit"><Input value={f.approval_limit} onChange={(e) => setF({ ...f, approval_limit: e.target.value })} /></Field>
            <Field label="Limit currency"><Input maxLength={3} value={f.approval_limit_currency} onChange={(e) => setF({ ...f, approval_limit_currency: e.target.value.toUpperCase() })} /></Field>
          </div>
          <ErrorBox error={act.error} />
          <div className="flex justify-end gap-2"><Button variant="ghost" onClick={onClose}>Close</Button>
            <Button disabled={act.isPending} onClick={() => act.mutate({ ...f, approval_limit: f.approval_limit || null, approval_limit_currency: f.approval_limit_currency || null })}>Add</Button></div>
        </div>
      )}
    </Dialog>
  );
}
