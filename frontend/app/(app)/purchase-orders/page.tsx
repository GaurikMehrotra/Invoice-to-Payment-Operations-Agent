"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import type { Paged } from "@/lib/api";
import { money } from "@/lib/format";
import { DataTable, ErrorBox, PageHeader, Pager, Section, StatusBadge, useApi, usePager } from "@/components/common";
import { Input, Select } from "@/components/ui/input";

type PO = { id: string; po_number: string; supplier_name: string; currency: string; status: string; order_date: string; buyer: string; total_amount: string; line_count: number; source_system: string };

export default function POs() {
  const router = useRouter();
  const pager = usePager(50);
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("");
  const { data, error } = useApi<Paged<PO>>("/api/purchase-orders", { q, status, limit: pager.limit, offset: pager.offset });
  return (
    <>
      <PageHeader title="Purchase orders" description="Imported from the procurement system through the integration-core CSV connector. Read-only here." />
      <div className="mb-3 flex gap-2">
        <Input className="max-w-xs" placeholder="Search PO number" value={q} onChange={(e) => { setQ(e.target.value); pager.reset(); }} aria-label="Search" />
        <Select className="w-44" value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Status"><option value="">Any status</option><option>open</option><option>closed</option><option>cancelled</option></Select>
      </div>
      <ErrorBox error={error} />
      <Section title={`${data?.total ?? "…"} purchase orders`}>
        <DataTable rows={data?.items} rowKey={(r) => r.id} onRow={(r) => router.push(`/purchase-orders/${r.id}`)} cols={[
          { key: "n", header: "PO", cell: (r) => <span className="font-medium text-primary">{r.po_number}</span> },
          { key: "s", header: "Supplier", cell: (r) => r.supplier_name }, { key: "d", header: "Ordered", cell: (r) => r.order_date },
          { key: "b", header: "Buyer", cell: (r) => r.buyer }, { key: "l", header: "Lines", cell: (r) => r.line_count },
          { key: "a", header: "Total", className: "text-right tabular", cell: (r) => money(r.total_amount, r.currency) },
          { key: "st", header: "Status", cell: (r) => <StatusBadge value={r.status} /> },
        ]} />
        <Pager data={data} pager={pager} />
      </Section>
    </>
  );
}
