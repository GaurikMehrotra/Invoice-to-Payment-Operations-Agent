"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { dt } from "@/lib/format";
import { AIDraftNote, BackLink, DataTable, ErrorBox, Json, KV, Loading, PageHeader, Section, StatusBadge, useApi } from "@/components/common";

type R = { run: Record<string, any>; steps: { id: string; seq: number; node: string; tool: string | null; status: string; summary: string; output: unknown; duration_ms: number }[]; explanation: Record<string, any> | null; tool_calls: { id: string; tool: string; status: string; arguments: unknown; result_summary: unknown; duration_ms: number; created_at: string }[]; notice: string };

export default function AgentRun() {
  const { id } = useParams<{ id: string }>();
  const { data, error, isLoading } = useApi<R>(`/api/agent/runs/${id}`);
  if (isLoading) return <Loading />;
  if (!data) return <ErrorBox error={error} />;
  const r = data.run;
  return (
    <>
      <BackLink href="/agent-runs">Agent runs</BackLink>
      <PageHeader title={`Investigation run ${String(r.id).slice(0, 8)}`} description={data.notice} />
      <AIDraftNote mode={data.explanation?.mode} />
      <div className="mt-4 grid gap-4 lg:grid-cols-3">
        <Section title="Run"><div className="p-4"><KV rows={[
          ["Invoice", <Link className="text-primary" href={`/invoices/${r.invoice_id}`}>open invoice</Link>], ["Status", <StatusBadge value={r.status} />],
          ["Steps", `${r.step_count} of max ${r.max_steps}`], ["Current node", r.current_node], ["Trigger", r.trigger],
          ["Started", dt(r.started_at)], ["Finished", dt(r.finished_at)], ["Error", r.error || "—"],
        ]} /></div></Section>
        <Section title="Graph steps" className="lg:col-span-2">
          <DataTable rows={data.steps} rowKey={(s) => s.id} cols={[
            { key: "n", header: "#", cell: (s) => s.seq }, { key: "no", header: "Node", cell: (s) => <code className="text-xs">{s.node}</code> },
            { key: "t", header: "Tool", cell: (s) => s.tool || "—" }, { key: "s", header: "Status", cell: (s) => <StatusBadge value={s.status} /> },
            { key: "su", header: "Summary", cell: (s) => s.summary }, { key: "d", header: "ms", className: "tabular", cell: (s) => s.duration_ms.toFixed(1) },
          ]} />
        </Section>
      </div>
      <Section title="Tool calls (bounded MCP tool layer)" className="mt-4">
        <DataTable rows={data.tool_calls} rowKey={(c) => c.id} empty="No tool calls." cols={[
          { key: "t", header: "Tool", cell: (c) => <code className="text-xs">{c.tool}</code> }, { key: "s", header: "Status", cell: (c) => <StatusBadge value={c.status} /> },
          { key: "a", header: "Arguments", cell: (c) => <code className="text-[11px]">{JSON.stringify(c.arguments)}</code> },
          { key: "r", header: "Result summary", cell: (c) => <code className="text-[11px]">{JSON.stringify(c.result_summary)}</code> },
          { key: "d", header: "ms", cell: (c) => c.duration_ms.toFixed(1) },
        ]} />
      </Section>
      {data.explanation && <Section title="Saved explanation (draft)" className="mt-4"><div className="p-3"><Json value={data.explanation.content} /></div></Section>}
    </>
  );
}
