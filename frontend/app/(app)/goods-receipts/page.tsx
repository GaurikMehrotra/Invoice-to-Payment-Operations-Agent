"use client";

import Link from "next/link";
import type { Paged } from "@/lib/api";
import { qty } from "@/lib/format";
import { DataTable, ErrorBox, PageHeader, Pager, Section, StatusBadge, useApi, usePager } from "@/components/common";

type GR = { id: string; gr_number: string; po_id: string; po_number: string; receipt_date: string; status: string; received_by: string; lines: { id: string; quantity_received: string; quantity_returned: string }[] };

export default function GoodsReceipts() {
  const pager = usePager(50);
  const { data, error } = useApi<Paged<GR>>("/api/goods-receipts", { limit: pager.limit, offset: pager.offset });
  return (
    <>
      <PageHeader title="Goods receipts" description="Receipts confirm what was actually delivered; three-way matching compares invoice quantities against them." />
      <ErrorBox error={error} />
      <Section title={`${data?.total ?? "…"} receipts`}>
        <DataTable rows={data?.items} rowKey={(r) => r.id} cols={[
          { key: "n", header: "Receipt", cell: (r) => <span className="font-medium">{r.gr_number}</span> },
          { key: "p", header: "PO", cell: (r) => <Link className="text-primary" href={`/purchase-orders/${r.po_id}`}>{r.po_number}</Link> },
          { key: "d", header: "Date", cell: (r) => r.receipt_date }, { key: "b", header: "Received by", cell: (r) => r.received_by },
          { key: "l", header: "Lines (received / returned)", cell: (r) => r.lines.map((l) => `${qty(l.quantity_received)} / ${qty(l.quantity_returned)}`).join("; ") },
          { key: "s", header: "Status", cell: (r) => <StatusBadge value={r.status} /> },
        ]} />
        <Pager data={data} pager={pager} />
      </Section>
    </>
  );
}
