"use client";

import Link from "next/link";
import { useAuth } from "@/lib/auth";
import type { Paged } from "@/lib/api";
import type { ApprovalRequest, InvException, InvoiceSummary } from "@/lib/types";
import { money, ago } from "@/lib/format";
import { DataTable, PageHeader, Section, Stat, StatusBadge, useApi } from "@/components/common";
import { Button } from "@/components/ui/button";

type Ops = { invoices_by_state: Record<string, number>; open_exceptions: { category: string; count: number }[]; stuck_workflows: number; approvals_expiring_24h: number; exception_free_rate_pct: number | null };

export default function Home() {
  const { me, org, can } = useAuth();
  const ops = useApi<Ops>("/api/dashboards/operations");
  const inbox = useApi<Paged<ApprovalRequest>>(can("approval.read") ? "/api/approvals" : null, { limit: 5 });
  const exc = useApi<Paged<InvException>>(can("exception.read") ? "/api/exceptions" : null, { limit: 5 });
  const recent = useApi<Paged<InvoiceSummary>>("/api/invoices", { limit: 6 });
  const s = ops.data?.invoices_by_state || {};
  const openExc = (ops.data?.open_exceptions || []).reduce((a, x) => a + x.count, 0);
  return (
    <>
      <PageHeader title={`Welcome, ${me?.user.full_name.split(" ")[0]}`} description={`${org?.org_name} · ${org?.roles.join(", ")}`}
        actions={can("invoice.upload") && <Button asChild><Link href="/invoices/upload">Upload invoices</Link></Button>} />
      <div className="mb-5 grid grid-cols-2 gap-3 lg:grid-cols-5">
        <Stat label="In processing" value={(s.received || 0) + (s.scan_pending || 0) + (s.extracting || 0) + (s.extracted || 0) + (s.validated || 0) + (s.matching || 0)} />
        <Stat label="On exception hold" value={s.exception_hold || 0} tone={s.exception_hold ? "warn" : undefined} />
        <Stat label="Awaiting approval" value={s.pending_approval || 0} hint={`${ops.data?.approvals_expiring_24h ?? 0} expiring within 24 h`} />
        <Stat label="Completed (simulated payment)" value={s.completed || 0} tone="good" />
        <Stat label="Open exceptions" value={openExc} hint={ops.data?.stuck_workflows ? `${ops.data.stuck_workflows} stuck workflow(s)` : "no stuck workflows"} tone={ops.data?.stuck_workflows ? "bad" : undefined} />
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        {can("approval.read") && (
          <Section title="My approvals inbox" actions={<Link className="text-xs text-primary" href="/approvals">Open inbox →</Link>}>
            <DataTable rows={inbox.data?.items} rowKey={(r) => r.id} empty="No pending approval requests."
              cols={[
                { key: "ref", header: "Invoice", cell: (r) => <Link className="text-primary" href={`/approvals/${r.id}`}>{r.invoice?.reference}</Link> },
                { key: "sup", header: "Supplier", cell: (r) => r.invoice?.supplier_name },
                { key: "amt", header: "Amount", className: "text-right tabular", cell: (r) => money(r.amount, r.currency) },
                { key: "st", header: "Status", cell: (r) => <StatusBadge value={r.status} /> },
              ]} />
          </Section>
        )}
        {can("exception.read") && (
          <Section title="Newest open exceptions" actions={<Link className="text-xs text-primary" href="/exceptions">All exceptions →</Link>}>
            <DataTable rows={exc.data?.items} rowKey={(r) => r.id} empty="No open exceptions."
              cols={[
                { key: "ref", header: "Invoice", cell: (r) => <Link className="text-primary" href={`/invoices/${r.invoice_id}`}>{r.invoice_reference}</Link> },
                { key: "t", header: "Exception", cell: (r) => <Link href={`/exceptions/${r.id}`} className="hover:underline">{r.title}</Link> },
                { key: "sev", header: "Severity", cell: (r) => <StatusBadge value={r.severity} /> },
              ]} />
          </Section>
        )}
        <Section title="Recently received" className="lg:col-span-2" actions={<Link className="text-xs text-primary" href="/invoices">All invoices →</Link>}>
          <DataTable rows={recent.data?.items} rowKey={(r) => r.id}
            cols={[
              { key: "ref", header: "Reference", cell: (r) => <Link className="text-primary" href={`/invoices/${r.id}`}>{r.reference}</Link> },
              { key: "sup", header: "Supplier", cell: (r) => r.supplier_name || "—" },
              { key: "num", header: "Invoice no.", cell: (r) => r.invoice_number || "—" },
              { key: "amt", header: "Total", className: "text-right tabular", cell: (r) => money(r.grand_total, r.currency) },
              { key: "st", header: "State", cell: (r) => <StatusBadge value={r.state} /> },
              { key: "at", header: "Received", cell: (r) => ago(r.received_at) },
            ]} />
        </Section>
      </div>
    </>
  );
}
