"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import { useAuth } from "@/lib/auth";
import { money } from "@/lib/format";
import { BackLink, DataTable, ErrorBox, KV, Loading, PageHeader, Section, StatusBadge, useAction, useApi } from "@/components/common";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Field, Select, Textarea } from "@/components/ui/input";

type S = Record<string, any> & { identifiers: { id: string; id_type: string; value: string }[]; purchase_orders: Record<string, any>[]; invoices: Record<string, any>[] };

export default function SupplierDetail() {
  const { id } = useParams<{ id: string }>();
  const { can } = useAuth();
  const { data: s, error, isLoading } = useApi<S>(`/api/suppliers/${id}`);
  const act = useAction<{ action: string; reason: string }>("POST", `/api/suppliers/${id}/status`);
  const [action, setAction] = useState("verify");
  const [reason, setReason] = useState("");
  if (isLoading) return <Loading />;
  if (!s) return <ErrorBox error={error} />;
  return (
    <>
      <BackLink href="/suppliers">Suppliers</BackLink>
      <PageHeader title={s.name} description={`${s.code}${s.legal_name ? ` · ${s.legal_name}` : ""}`} />
      <div className="grid gap-4 lg:grid-cols-3">
        <Section title="Master data" className="lg:col-span-2">
          <div className="p-4"><KV rows={[
            ["Verification", <span className="flex items-center gap-2"><StatusBadge value={s.verification_status} />{s.verified_by && <span className="text-xs text-muted-foreground">by {s.verified_by}</span>}</span>],
            ["Status", s.is_blocked ? <span><Badge variant="destructive">blocked</Badge> {s.blocked_reason}</span> : <StatusBadge value={s.status} />],
            ["Country", s.country], ["Default currency", s.default_currency], ["Allowed currencies", (s.allowed_currencies || []).join(", ") || "—"],
            ["Payment terms", `${s.payment_terms_days} days`], ["Beneficiary reference", s.beneficiary_ref || "— (payment cannot be prepared without one)"],
            ["Source", s.source_system ? `${s.source_system} (${s.external_id})` : "created manually"],
            ["Identifiers", s.identifiers.map((i) => <div key={i.id}><span className="text-muted-foreground">{i.id_type}:</span> {i.value}</div>)],
          ]} /></div>
        </Section>
        {can("supplier.manage") && (
          <Section title="Change status">
            <div className="space-y-3 p-4">
              <Field label="Action"><Select value={action} onChange={(e) => setAction(e.target.value)}>
                {["verify", "reject", "block", "unblock", "deactivate", "activate"].map((a) => <option key={a}>{a}</option>)}
              </Select></Field>
              <Field label="Reason (required, audited)"><Textarea value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
              <ErrorBox error={act.error} />
              <Button disabled={reason.length < 3 || act.isPending} onClick={() => act.mutate({ action, reason }, { onSuccess: () => setReason("") })}>Apply</Button>
              <p className="text-xs text-muted-foreground">The person who created a supplier cannot also verify it.</p>
            </div>
          </Section>
        )}
      </div>
      <div className="mt-4 grid gap-4 lg:grid-cols-2">
        <Section title="Purchase orders">
          <DataTable rows={s.purchase_orders} rowKey={(p) => p.id} empty="No purchase orders." cols={[
            { key: "n", header: "PO", cell: (p) => <Link className="text-primary" href={`/purchase-orders/${p.id}`}>{p.po_number}</Link> },
            { key: "d", header: "Date", cell: (p) => p.order_date }, { key: "s", header: "Status", cell: (p) => <StatusBadge value={p.status} /> },
            { key: "a", header: "Total", className: "text-right tabular", cell: (p) => money(p.total_amount, p.currency) },
          ]} />
        </Section>
        <Section title="Invoices">
          <DataTable rows={s.invoices} rowKey={(i) => i.id} empty="No invoices." cols={[
            { key: "r", header: "Reference", cell: (i) => <Link className="text-primary" href={`/invoices/${i.id}`}>{i.reference}</Link> },
            { key: "n", header: "Number", cell: (i) => i.invoice_number }, { key: "s", header: "State", cell: (i) => <StatusBadge value={i.state} /> },
            { key: "a", header: "Total", className: "text-right tabular", cell: (i) => money(i.grand_total, i.currency) },
          ]} />
        </Section>
      </div>
    </>
  );
}
