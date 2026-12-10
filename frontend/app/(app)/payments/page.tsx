"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import type { Paged } from "@/lib/api";
import type { PaymentInstruction } from "@/lib/types";
import { dt, money } from "@/lib/format";
import { DataTable, ErrorBox, PageHeader, Pager, Section, SimulatedPaymentBanner, StatusBadge, useApi, usePager } from "@/components/common";
import { Select } from "@/components/ui/input";

export default function Payments() {
  const router = useRouter();
  const pager = usePager(25);
  const [status, setStatus] = useState("");
  const { data, error } = useApi<Paged<PaymentInstruction>>("/api/payments", { status, limit: pager.limit, offset: pager.offset });
  return (
    <>
      <SimulatedPaymentBanner />
      <PageHeader title="Payment instructions" description="Created only after the required human approvals, bound to the approved invoice version and content hash, and submitted idempotently to the finance simulator." />
      <Select className="mb-3 w-56" value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Status"><option value="">All statuses</option><option>prepared</option><option>submitted</option><option>failed</option></Select>
      <ErrorBox error={error} />
      <Section title={`${data?.total ?? "…"} instructions`}>
        <DataTable rows={data?.items} rowKey={(r) => r.id} onRow={(r) => router.push(`/payments/${r.id}`)} empty="No payment instructions yet."
          cols={[
            { key: "ref", header: "Reference", cell: (r) => <span className="font-medium text-primary">{r.reference}</span> },
            { key: "inv", header: "Invoice", cell: (r) => <Link onClick={(e) => e.stopPropagation()} className="text-primary" href={`/invoices/${r.invoice_id}`}>{r.invoice_reference || "open"}</Link> },
            { key: "ben", header: "Beneficiary ref", cell: (r) => r.beneficiary_ref },
            { key: "amt", header: "Amount", className: "text-right tabular", cell: (r) => money(r.amount, r.currency) },
            { key: "st", header: "Status", cell: (r) => <StatusBadge value={r.status} /> },
            { key: "sim", header: "Simulator ref", cell: (r) => r.external_ref || "—" },
            { key: "att", header: "Attempts", cell: (r) => r.attempts },
            { key: "at", header: "Created", cell: (r) => dt(r.created_at) },
          ]} />
        <Pager data={data} pager={pager} />
      </Section>
    </>
  );
}
