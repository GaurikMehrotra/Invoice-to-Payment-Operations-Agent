"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import type { Paged } from "@/lib/api";
import type { InvoiceSummary } from "@/lib/types";
import { useAuth } from "@/lib/auth";
import { ago, money, pct } from "@/lib/format";
import { DataTable, ErrorBox, PageHeader, Pager, RiskBadge, Section, StatusBadge, useApi, usePager } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Input, Select } from "@/components/ui/input";

const STATES = ["", "received", "scan_pending", "extracting", "extracted", "extraction_failed", "validated", "validation_failed", "matching", "matched", "exception_hold", "pending_approval", "approval_expired", "approved", "payment_instruction_prepared", "payment_submitted", "payment_failed", "completed", "rejected", "cancelled", "scan_blocked"];

export default function InvoicesPage() {
  const { can } = useAuth();
  const router = useRouter();
  const pager = usePager(25);
  const [f, setF] = useState({ q: "", state: "", risk: "", duplicate_status: "", channel: "", sort: "-received_at" });
  const { data, error } = useApi<Paged<InvoiceSummary>>("/api/invoices", { ...f, limit: pager.limit, offset: pager.offset });
  const upd = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => { setF({ ...f, [k]: e.target.value }); pager.reset(); };
  return (
    <>
      <PageHeader title="Invoices" description="Every invoice, its workflow state and risk. Open one to see the document beside the extracted data."
        actions={can("invoice.upload") && <Button asChild><Link href="/invoices/upload">Upload</Link></Button>} />
      <div className="mb-3 grid grid-cols-2 gap-2 md:grid-cols-6">
        <Input placeholder="Search reference, number, supplier, PO" value={f.q} onChange={upd("q")} className="col-span-2" aria-label="Search" />
        <Select value={f.state} onChange={upd("state")} aria-label="State">{STATES.map((s) => <option key={s} value={s}>{s ? s.replace(/_/g, " ") : "All states"}</option>)}</Select>
        <Select value={f.risk} onChange={upd("risk")} aria-label="Risk"><option value="">Any risk</option><option>high</option><option>medium</option><option>low</option></Select>
        <Select value={f.duplicate_status} onChange={upd("duplicate_status")} aria-label="Duplicate status"><option value="">Any duplicate status</option><option value="confirmed_duplicate">confirmed duplicate</option><option value="potential_duplicate">potential duplicate</option><option value="not_duplicate">not duplicate</option></Select>
        <Select value={f.sort} onChange={upd("sort")} aria-label="Sort"><option value="-received_at">Newest first</option><option value="received_at">Oldest first</option><option value="due_date">Due date</option><option value="-grand_total">Largest total</option></Select>
      </div>
      <ErrorBox error={error} />
      <Section title={`${data?.total ?? "…"} invoices`}>
        <DataTable rows={data?.items} rowKey={(r) => r.id} onRow={(r) => router.push(`/invoices/${r.id}`)} empty="No invoices match these filters."
          cols={[
            { key: "ref", header: "Reference", cell: (r) => <span className="font-medium text-primary">{r.reference}</span> },
            { key: "sup", header: "Supplier", cell: (r) => r.supplier_name || <span className="text-muted-foreground">unknown</span> },
            { key: "num", header: "Invoice no.", cell: (r) => r.invoice_number || "—" },
            { key: "po", header: "PO", cell: (r) => r.po_number || "—" },
            { key: "due", header: "Due", cell: (r) => r.due_date || "—" },
            { key: "amt", header: "Total", className: "text-right tabular", cell: (r) => money(r.grand_total, r.currency) },
            { key: "st", header: "State", cell: (r) => <StatusBadge value={r.state} /> },
            { key: "risk", header: "Risk", cell: (r) => <RiskBadge value={r.risk_level} /> },
            { key: "dup", header: "Duplicate", cell: (r) => <StatusBadge value={r.duplicate_status} /> },
            { key: "conf", header: "Extraction", cell: (r) => pct(r.extraction_confidence) },
            { key: "at", header: "Received", cell: (r) => <span title={r.received_at}>{ago(r.received_at)} · {r.channel}</span> },
          ]} />
        <Pager data={data} pager={pager} />
      </Section>
    </>
  );
}
