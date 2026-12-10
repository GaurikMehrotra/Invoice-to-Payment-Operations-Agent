"use client";

import { useState } from "react";
import { label } from "@/lib/format";
import { Bars, WindowSelect } from "@/components/charts";
import { DataTable, ErrorBox, Loading, PageHeader, Section, useApi } from "@/components/common";

type W = { stages: { from: string; to: string; invoices: number; p50_s: number; p95_s: number; avg_s: number }[]; transitions: { from: string | null; to: string; count: number }[] };

function human(s: number) {
  if (s < 60) return `${s.toFixed(1)} s`;
  if (s < 3600) return `${(s / 60).toFixed(1)} min`;
  if (s < 86400) return `${(s / 3600).toFixed(1)} h`;
  return `${(s / 86400).toFixed(1)} d`;
}

export default function WorkflowDashboard() {
  const [days, setDays] = useState(30);
  const { data, error, isLoading } = useApi<W>("/api/dashboards/workflow", { days });
  if (isLoading) return <Loading />;
  if (!data) return <ErrorBox error={error} />;
  const auto = data.stages.filter((s) => ["extracted", "matched"].includes(s.to));
  return (
    <>
      <PageHeader title="Workflow latency" description="Time between workflow states, computed from the append-only transition history. Human stages (awaiting approval) are expected to be much slower than automated ones." actions={<WindowSelect days={days} setDays={setDays} />} />
      <div className="grid gap-4 lg:grid-cols-2">
        <Section title="Automated stages, p50 and p95 (seconds)">
          <Bars title="Automated stage latency" data={auto.map((s) => ({ stage: `${label(s.from)} → ${label(s.to)}`, p50: s.p50_s, p95: s.p95_s }))} x="stage" series={[{ key: "p50", label: "p50" }, { key: "p95", label: "p95" }]} />
        </Section>
        <Section title="All stages">
          <DataTable rows={data.stages} rowKey={(s) => s.from + s.to} cols={[
            { key: "s", header: "Stage", cell: (s) => `${label(s.from)} → ${label(s.to)}` }, { key: "n", header: "Invoices", className: "text-right tabular", cell: (s) => s.invoices },
            { key: "p50", header: "p50", className: "text-right tabular", cell: (s) => s.invoices ? human(s.p50_s) : "—" },
            { key: "p95", header: "p95", className: "text-right tabular", cell: (s) => s.invoices ? human(s.p95_s) : "—" },
            { key: "avg", header: "Mean", className: "text-right tabular", cell: (s) => s.invoices ? human(s.avg_s) : "—" },
          ]} />
        </Section>
        <Section title="Transition counts" className="lg:col-span-2">
          <DataTable rows={data.transitions} rowKey={(t) => `${t.from}-${t.to}`} cols={[
            { key: "f", header: "From", cell: (t) => t.from ? label(t.from) : "(created)" }, { key: "t", header: "To", cell: (t) => label(t.to) },
            { key: "c", header: "Count", className: "text-right tabular", cell: (t) => t.count },
          ]} />
        </Section>
      </div>
    </>
  );
}
