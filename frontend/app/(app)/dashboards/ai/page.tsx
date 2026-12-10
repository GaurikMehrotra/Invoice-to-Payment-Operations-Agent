"use client";

import { useState } from "react";
import { label, money } from "@/lib/format";
import { Bars, WindowSelect } from "@/components/charts";
import { DataTable, ErrorBox, Loading, PageHeader, Section, Stat, StatusBadge, useApi } from "@/components/common";

type G = { provider: string; model: string; mode: string; task: string; calls: number; failed: number; input_tokens: number; output_tokens: number; cost_usd: string; latency_p50_ms: number; latency_p95_ms: number };
type AI = { provider: { label: string; is_demo: boolean; note: string | null }; by_model_task: G[]; daily: { day: string; calls: number; cost_usd: string }[]; month_to_date_cost_usd: string; monthly_limit_usd: number; avg_cost_per_invoice_call_usd: string; mcp_tools: { tool: string; status: string; count: number; latency_p50_ms: number }[]; agent_runs: Record<string, number>; cost_note: string };

export default function AIDashboard() {
  const [days, setDays] = useState(30);
  const { data, error, isLoading } = useApi<AI>("/api/dashboards/ai", { days });
  if (isLoading) return <Loading />;
  if (!data) return <ErrorBox error={error} />;
  const calls = data.by_model_task.reduce((a, g) => a + g.calls, 0);
  const failed = data.by_model_task.reduce((a, g) => a + g.failed, 0);
  return (
    <>
      <PageHeader title="AI cost & latency" description={data.cost_note} actions={<WindowSelect days={days} setDays={setDays} />} />
      {data.provider.is_demo && <div className="mb-4 rounded-md border-2 border-dashed border-warning bg-warning/10 p-3 text-sm">Provider: <b>{data.provider.label}</b>. No model is configured, so the figures below describe the labelled deterministic demo provider.{data.provider.note ? ` ${data.provider.note}` : ""}</div>}
      <div className="mb-4 grid grid-cols-2 gap-3 lg:grid-cols-5">
        <Stat label="AI invocations" value={calls} hint={`${failed} failed or blocked`} tone={failed ? "warn" : undefined} />
        <Stat label="Month-to-date cost" value={`$${money(data.month_to_date_cost_usd)}`} hint={`limit $${data.monthly_limit_usd}`} />
        <Stat label="Avg cost per invoice call" value={`$${data.avg_cost_per_invoice_call_usd}`} />
        <Stat label="MCP tool calls" value={data.mcp_tools.reduce((a, t) => a + t.count, 0)} />
        <Stat label="Agent runs" value={Object.values(data.agent_runs).reduce((a, b) => a + b, 0)} hint={Object.entries(data.agent_runs).map(([k, v]) => `${k} ${v}`).join(" · ")} />
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        <Section title="AI invocations per day">
          <Bars title="AI invocations per day" data={data.daily.map((d) => ({ day: d.day.slice(5, 10), calls: d.calls }))} x="day" series={[{ key: "calls", label: "Invocations" }]} />
        </Section>
        <Section title="Latency by task, p50 and p95 (ms)">
          <Bars title="Latency by task" data={data.by_model_task.map((g) => ({ task: label(g.task), p50: g.latency_p50_ms, p95: g.latency_p95_ms }))} x="task" series={[{ key: "p50", label: "p50" }, { key: "p95", label: "p95" }]} />
        </Section>
        <Section title="By provider, model and task" className="lg:col-span-2">
          <DataTable rows={data.by_model_task} rowKey={(g) => g.provider + g.model + g.task} cols={[
            { key: "p", header: "Provider · model", cell: (g) => `${g.provider} · ${g.model}` }, { key: "m", header: "Mode", cell: (g) => <StatusBadge value={g.mode} /> },
            { key: "t", header: "Task", cell: (g) => g.task }, { key: "c", header: "Calls", className: "text-right tabular", cell: (g) => g.calls },
            { key: "f", header: "Failed", className: "text-right tabular", cell: (g) => g.failed }, { key: "tok", header: "Tokens in / out", className: "text-right tabular", cell: (g) => `${g.input_tokens} / ${g.output_tokens}` },
            { key: "cost", header: "Cost (USD)", className: "text-right tabular", cell: (g) => g.cost_usd }, { key: "l", header: "p50 / p95 ms", className: "text-right tabular", cell: (g) => `${g.latency_p50_ms} / ${g.latency_p95_ms}` },
          ]} />
        </Section>
        <Section title="MCP tool calls by outcome" className="lg:col-span-2">
          <DataTable rows={data.mcp_tools} rowKey={(t) => t.tool + t.status} empty="No tool calls." cols={[
            { key: "t", header: "Tool", cell: (t) => <code className="text-xs">{t.tool}</code> }, { key: "s", header: "Status", cell: (t) => <StatusBadge value={t.status} /> },
            { key: "c", header: "Calls", className: "text-right tabular", cell: (t) => t.count }, { key: "l", header: "p50 ms", className: "text-right tabular", cell: (t) => t.latency_p50_ms },
          ]} />
        </Section>
      </div>
    </>
  );
}
