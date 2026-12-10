"use client";

import { useState } from "react";
import { label } from "@/lib/format";
import { Bars, WindowSelect } from "@/components/charts";
import { DataTable, ErrorBox, Loading, PageHeader, Section, Stat, StatusBadge, useApi } from "@/components/common";

type Ops = { window_days: number; invoices_by_state: Record<string, number>; received_by_channel: Record<string, number>; received_daily: { day: string; received: number }[]; open_exceptions: { category: string; severity: string; count: number }[]; task_queue: Record<string, number>; stuck_workflows: number; approvals_expiring_24h: number; exception_free_rate_pct: number | null };

export default function OpsDashboard() {
  const [days, setDays] = useState(30);
  const { data, error, isLoading } = useApi<Ops>("/api/dashboards/operations", { days });
  if (isLoading) return <Loading />;
  if (!data) return <ErrorBox error={error} />;
  const states = Object.entries(data.invoices_by_state).map(([k, v]) => ({ state: k, count: v }));
  const exc = data.open_exceptions.reduce<Record<string, number>>((a, x) => ({ ...a, [x.category]: (a[x.category] || 0) + x.count }), {});
  return (
    <>
      <PageHeader title="Operations dashboard" description="Throughput, backlog and queue health." actions={<WindowSelect days={days} setDays={setDays} />} />
      <div className="mb-4 grid grid-cols-2 gap-3 lg:grid-cols-5">
        <Stat label="Received in window" value={Object.values(data.received_by_channel).reduce((a, b) => a + b, 0)} hint={Object.entries(data.received_by_channel).map(([k, v]) => `${k} ${v}`).join(" · ")} />
        <Stat label="Exception-free rate" value={data.exception_free_rate_pct == null ? "—" : `${data.exception_free_rate_pct}%`} hint="no non-draft exception raised" />
        <Stat label="Stuck workflows" value={data.stuck_workflows} tone={data.stuck_workflows ? "bad" : "good"} hint="worker step past its deadline" />
        <Stat label="Approvals expiring < 24 h" value={data.approvals_expiring_24h} tone={data.approvals_expiring_24h ? "warn" : undefined} />
        <Stat label="Task queue" value={(data.task_queue.queued || 0) + (data.task_queue.running || 0)} hint={Object.entries(data.task_queue).map(([k, v]) => `${k} ${v}`).join(" · ")} tone={data.task_queue.dead ? "bad" : undefined} />
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        <Section title="Invoices received per day">
          <Bars title="Invoices received per day" data={data.received_daily.map((d) => ({ day: d.day.slice(5, 10), received: d.received }))} x="day" series={[{ key: "received", label: "Received" }]} />
        </Section>
        <Section title="Open exceptions by category">
          <Bars title="Open exceptions by category" horizontal height={Math.max(160, Object.keys(exc).length * 26)} data={Object.entries(exc).map(([k, v]) => ({ category: label(k), count: v }))} x="category" series={[{ key: "count", label: "Open" }]} />
        </Section>
        <Section title="Invoices by workflow state (all time)">
          <DataTable rows={states.sort((a, b) => b.count - a.count)} rowKey={(r) => r.state} cols={[
            { key: "s", header: "State", cell: (r) => <StatusBadge value={r.state} /> }, { key: "c", header: "Invoices", className: "text-right tabular", cell: (r) => r.count },
          ]} />
        </Section>
        <Section title="Open exceptions by category and severity">
          <DataTable rows={data.open_exceptions} rowKey={(r) => r.category + r.severity} empty="No open exceptions." cols={[
            { key: "c", header: "Category", cell: (r) => label(r.category) }, { key: "s", header: "Severity", cell: (r) => <StatusBadge value={r.severity} /> },
            { key: "n", header: "Open", className: "text-right tabular", cell: (r) => r.count },
          ]} />
        </Section>
      </div>
    </>
  );
}
