"use client";

import { useState } from "react";
import { useAuth } from "@/lib/auth";
import { DataTable, ErrorBox, PageHeader, Section, useAction, useApi } from "@/components/common";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, Input, Textarea } from "@/components/ui/input";

type P = { id: string; name: string; description: string; priority: number; is_active: boolean; conditions: Record<string, unknown>; required_approvals: number; approver_roles: string[]; expiry_hours: number; version: number };

export default function Policies() {
  const { can } = useAuth();
  const { data, error } = useApi<P[]>("/api/org/policies");
  const [edit, setEdit] = useState<P | "new" | null>(null);
  return (
    <>
      <PageHeader title="Approval policies" description="The first active policy (lowest priority number) whose conditions match routes the invoice. High-risk invoices always need at least two approvers. Each request snapshots the policy version it was created under."
        actions={can("policy.manage") && <Button onClick={() => setEdit("new")}>New policy</Button>} />
      <ErrorBox error={error} />
      <Section title="Policies">
        <DataTable rows={data} rowKey={(p) => p.id} onRow={can("policy.manage") ? setEdit : undefined} empty="No policies — the built-in default (one finance approver, 72 h) applies." cols={[
          { key: "pr", header: "Priority", cell: (p) => p.priority }, { key: "n", header: "Name", cell: (p) => <><div className="font-medium">{p.name}</div><div className="text-xs text-muted-foreground">{p.description}</div></> },
          { key: "c", header: "Conditions", cell: (p) => <code className="text-[11px]">{JSON.stringify(p.conditions)}</code> },
          { key: "a", header: "Approvers", cell: (p) => `${p.required_approvals} × ${p.approver_roles.join(" / ")}` },
          { key: "e", header: "Expires after", cell: (p) => `${p.expiry_hours} h` }, { key: "v", header: "Version", cell: (p) => `v${p.version}` },
          { key: "s", header: "Active", cell: (p) => p.is_active ? <Badge variant="success">active</Badge> : <Badge variant="secondary">inactive</Badge> },
        ]} />
      </Section>
      {edit && <Edit p={edit === "new" ? null : edit} onClose={() => setEdit(null)} />}
    </>
  );
}

function Edit({ p, onClose }: { p: P | null; onClose: () => void }) {
  const [f, setF] = useState({ name: p?.name || "", description: p?.description || "", priority: p?.priority ?? 100, is_active: p?.is_active ?? true, conditions: JSON.stringify(p?.conditions || { min_amount: "0" }, null, 2), required_approvals: p?.required_approvals ?? 1, approver_roles: (p?.approver_roles || ["finance_approver"]).join(", "), expiry_hours: p?.expiry_hours ?? 72 });
  const [jsonErr, setJsonErr] = useState<string | null>(null);
  const act = useAction<Record<string, unknown>>(p ? "PUT" : "POST", p ? `/api/org/policies/${p.id}` : "/api/org/policies");
  function save() {
    let conditions: unknown;
    try { conditions = JSON.parse(f.conditions); setJsonErr(null); } catch { setJsonErr("Conditions must be valid JSON"); return; }
    act.mutate({ ...f, conditions, approver_roles: f.approver_roles.split(",").map((s) => s.trim()).filter(Boolean) }, { onSuccess: onClose });
  }
  return (
    <Dialog open onClose={onClose} title={p ? `Edit ${p.name}` : "New approval policy"} wide>
      <div className="grid gap-3 md:grid-cols-2">
        <Field label="Name"><Input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
        <Field label="Priority (lower wins)"><Input type="number" value={f.priority} onChange={(e) => setF({ ...f, priority: Number(e.target.value) })} /></Field>
        <Field label="Description"><Input value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} /></Field>
        <Field label="Approver roles" hint="Comma-separated role keys"><Input value={f.approver_roles} onChange={(e) => setF({ ...f, approver_roles: e.target.value })} /></Field>
        <Field label="Required distinct approvers"><Input type="number" min={1} max={5} value={f.required_approvals} onChange={(e) => setF({ ...f, required_approvals: Number(e.target.value) })} /></Field>
        <Field label="Expiry (hours)"><Input type="number" value={f.expiry_hours} onChange={(e) => setF({ ...f, expiry_hours: Number(e.target.value) })} /></Field>
        <div className="md:col-span-2"><Field label="Conditions (JSON)" hint="Keys: min_amount, max_amount (decimal strings), currencies, risk_levels, supplier_ids, has_po"><Textarea className="font-mono text-xs" rows={5} value={f.conditions} onChange={(e) => setF({ ...f, conditions: e.target.value })} /></Field></div>
        <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={f.is_active} onChange={(e) => setF({ ...f, is_active: e.target.checked })} /> Active</label>
      </div>
      <div className="mt-3">{jsonErr && <p className="text-sm text-destructive">{jsonErr}</p>}<ErrorBox error={act.error} /></div>
      <div className="mt-3 flex justify-end gap-2"><Button variant="ghost" onClick={onClose}>Close</Button><Button disabled={act.isPending} onClick={save}>Save</Button></div>
    </Dialog>
  );
}
