"use client";

import { label, money } from "@/lib/format";
import { DataTable, ErrorBox, Loading, PageHeader, Section, SimulatedPaymentBanner, StatusBadge, useApi } from "@/components/common";

type Amt = { currency: string; count: number; amount: string };
type Fin = { by_bucket: Record<string, Amt[]>; payments: (Amt & { status: string })[]; due_within_7_days: { currency: string; due_7d: string; count: number }[]; blocked_value_by_category: (Amt & { category: string })[]; notice: string };

export default function FinanceDashboard() {
  const { data, error, isLoading } = useApi<Fin>("/api/dashboards/finance");
  if (isLoading) return <Loading />;
  if (!data) return <ErrorBox error={error} />;
  return (
    <>
      <SimulatedPaymentBanner />
      <PageHeader title="Finance dashboard" description="Liabilities by stage. Every amount is grouped by its own currency — amounts in different currencies are never added together and no FX conversion is applied." />
      <div className="grid gap-4 lg:grid-cols-2">
        {Object.entries(data.by_bucket).map(([bucket, rows]) => (
          <Section key={bucket} title={label(bucket)}>
            <DataTable rows={rows} rowKey={(r) => r.currency || "none"} empty="Nothing in this stage." cols={[
              { key: "c", header: "Currency", cell: (r) => r.currency || "unknown" }, { key: "n", header: "Invoices", className: "text-right tabular", cell: (r) => r.count },
              { key: "a", header: "Amount", className: "text-right tabular font-medium", cell: (r) => money(r.amount, r.currency) },
            ]} />
          </Section>
        ))}
        <Section title="Due within 7 days (not yet paid)">
          <DataTable rows={data.due_within_7_days} rowKey={(r) => r.currency || "none"} empty="Nothing due within 7 days." cols={[
            { key: "c", header: "Currency", cell: (r) => r.currency }, { key: "n", header: "Invoices", className: "text-right tabular", cell: (r) => r.count },
            { key: "a", header: "Amount", className: "text-right tabular", cell: (r) => money(r.due_7d, r.currency) },
          ]} />
        </Section>
        <Section title="Simulated payment instructions">
          <DataTable rows={data.payments} rowKey={(r) => r.status + r.currency} empty="No instructions." cols={[
            { key: "s", header: "Status", cell: (r) => <StatusBadge value={r.status} /> }, { key: "c", header: "Currency", cell: (r) => r.currency },
            { key: "n", header: "Count", className: "text-right tabular", cell: (r) => r.count }, { key: "a", header: "Amount", className: "text-right tabular", cell: (r) => money(r.amount, r.currency) },
          ]} />
        </Section>
        <Section title="Value held by blocking exceptions" className="lg:col-span-2">
          <DataTable rows={data.blocked_value_by_category} rowKey={(r) => r.category + r.currency} empty="No blocking exceptions." cols={[
            { key: "k", header: "Category", cell: (r) => label(r.category) }, { key: "c", header: "Currency", cell: (r) => r.currency },
            { key: "n", header: "Invoices", className: "text-right tabular", cell: (r) => r.count }, { key: "a", header: "Invoice value", className: "text-right tabular", cell: (r) => money(r.amount, r.currency) },
          ]} />
        </Section>
      </div>
    </>
  );
}
