"use client";

import { useRouter } from "next/navigation";
import type { Paged } from "@/lib/api";
import { dt } from "@/lib/format";
import { DataTable, ErrorBox, PageHeader, Pager, Section, StatusBadge, useApi, usePager } from "@/components/common";

type Run = { id: string; invoice_id: string; invoice_reference: string; graph: string; status: string; step_count: number; max_steps: number; trigger: string; requested_by: string; error: string | null; started_at: string; finished_at: string | null };

export default function AgentRuns() {
  const router = useRouter();
  const pager = usePager(30);
  const { data, error } = useApi<Paged<Run>>("/api/agent/runs", { limit: pager.limit, offset: pager.offset });
  return (
    <>
      <PageHeader title="Agent runs" description="Every LangGraph investigation run, with a hard step limit. Each node and tool call is recorded." />
      <ErrorBox error={error} />
      <Section title={`${data?.total ?? "…"} runs`}>
        <DataTable rows={data?.items} rowKey={(r) => r.id} onRow={(r) => router.push(`/agent-runs/${r.id}`)} empty="No agent runs yet. Start one from an invoice's AI tab." cols={[
          { key: "i", header: "Invoice", cell: (r) => <span className="text-primary">{r.invoice_reference}</span> },
          { key: "g", header: "Graph", cell: (r) => r.graph }, { key: "s", header: "Status", cell: (r) => <StatusBadge value={r.status} /> },
          { key: "st", header: "Steps", cell: (r) => `${r.step_count}/${r.max_steps}` }, { key: "t", header: "Trigger", cell: (r) => r.trigger },
          { key: "e", header: "Error", cell: (r) => r.error || "—" }, { key: "w", header: "Started", cell: (r) => dt(r.started_at) },
        ]} />
        <Pager data={data} pager={pager} />
      </Section>
    </>
  );
}
