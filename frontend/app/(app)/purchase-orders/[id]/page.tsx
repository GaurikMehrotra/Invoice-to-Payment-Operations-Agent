"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { money, qty } from "@/lib/format";
import { BackLink, DataTable, ErrorBox, KV, Loading, PageHeader, Section, StatusBadge, useApi } from "@/components/common";

type PO = Record<string, any> & { supplier: { id: string; code: string; name: string }; lines: Record<string, any>[]; goods_receipts: Record<string, any>[] };

export default function PODetail() {
  const { id } = useParams<{ id: string }>();
  const { data: po, error, isLoading } = useApi<PO>(`/api/purchase-orders/${id}`);
  if (isLoading) return <Loading />;
  if (!po) return <ErrorBox error={error} />;
  return (
    <>
      <BackLink href="/purchase-orders">Purchase orders</BackLink>
      <PageHeader title={po.po_number} description={`${po.supplier.name} · ${money(po.total_amount, po.currency)}`} />
      <Section title="Header"><div className="p-4"><KV rows={[
        ["Supplier", <Link className="text-primary" href={`/suppliers/${po.supplier.id}`}>{po.supplier.name} ({po.supplier.code})</Link>],
        ["Status", <StatusBadge value={po.status} />], ["Order date", po.order_date], ["Buyer", po.buyer], ["Bill-to", po.bill_to_entity],
        ["Currency", po.currency], ["Source", po.source_system],
      ]} /></div></Section>
      <Section title="Lines — ordered, received and already invoiced" className="mt-4">
        <DataTable rows={po.lines} rowKey={(l) => l.id} cols={[
          { key: "n", header: "#", cell: (l) => l.line_no }, { key: "s", header: "SKU", cell: (l) => l.sku }, { key: "d", header: "Description", cell: (l) => l.description },
          { key: "q", header: "Ordered", className: "text-right tabular", cell: (l) => `${qty(l.quantity)} ${l.unit || ""}` },
          { key: "r", header: "Received", className: "text-right tabular", cell: (l) => qty(l.received_quantity) },
          { key: "i", header: "Invoiced", className: "text-right tabular", cell: (l) => qty(l.invoiced_quantity) },
          { key: "p", header: "Unit price", className: "text-right tabular", cell: (l) => money(l.unit_price) },
          { key: "t", header: "Tax %", className: "text-right tabular", cell: (l) => qty(l.tax_rate) },
          { key: "g", header: "Receipts", cell: (l) => (l.goods_receipts || []).join(", ") || "none" },
          { key: "st", header: "Status", cell: (l) => <StatusBadge value={l.status} /> },
        ]} />
      </Section>
      <Section title="Goods receipts" className="mt-4">
        <DataTable rows={po.goods_receipts} rowKey={(g) => g.id} empty="Nothing received against this PO." cols={[
          { key: "n", header: "Receipt", cell: (g) => g.gr_number }, { key: "d", header: "Date", cell: (g) => g.receipt_date },
          { key: "s", header: "Status", cell: (g) => <StatusBadge value={g.status} /> }, { key: "b", header: "Received by", cell: (g) => g.received_by },
        ]} />
      </Section>
    </>
  );
}
