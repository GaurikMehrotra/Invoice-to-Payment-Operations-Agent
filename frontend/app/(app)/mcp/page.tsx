"use client";

import { useState } from "react";
import type { Paged } from "@/lib/api";
import { dt, short } from "@/lib/format";
import { DataTable, ErrorBox, Json, PageHeader, Pager, Section, StatusBadge, useApi, usePager } from "@/components/common";
import { Badge } from "@/components/ui/badge";
import { Select } from "@/components/ui/input";

type Tool = { name: string; description: string; input_schema: unknown; read_only: boolean };
type Call = { id: string; tool: string; principal_id: string; principal_kind: string; channel: string; invoice_id: string | null; arguments: unknown; result_summary: unknown; status: string; error: string | null; duration_ms: number; created_at: string };

export default function MCP() {
  const pager = usePager(50);
  const [tool, setTool] = useState("");
  const [status, setStatus] = useState("");
  const tools = useApi<Tool[]>("/api/mcp/tools");
  const calls = useApi<Paged<Call>>("/api/mcp/calls", { tool, status, limit: pager.limit, offset: pager.offset });
  return (
    <>
      <PageHeader title="MCP server & tool activity" description="The MCP server exposes exactly five bounded tools, each authorised, rate-limited, schema-validated, time-limited and audited. There is no SQL, shell, filesystem, HTTP, approval or payment tool." />
      <Section title="Exposed tools">
        <DataTable rows={tools.data} rowKey={(t) => t.name} cols={[
          { key: "n", header: "Tool", cell: (t) => <code>{t.name}</code> },
          { key: "k", header: "Kind", cell: (t) => t.read_only ? <Badge variant="success">read-only</Badge> : <Badge variant="warning">writes a draft / request</Badge> },
          { key: "d", header: "Description", cell: (t) => t.description },
          { key: "s", header: "Input schema", cell: (t) => <details><summary className="cursor-pointer text-xs">schema</summary><Json value={t.input_schema} /></details> },
        ]} />
      </Section>
      <div className="my-3 flex gap-2">
        <Select className="w-52" value={tool} onChange={(e) => setTool(e.target.value)} aria-label="Tool"><option value="">All tools</option>{tools.data?.map((t) => <option key={t.name}>{t.name}</option>)}</Select>
        <Select className="w-44" value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Status"><option value="">Any status</option>{["ok", "invalid", "denied", "rate_limited", "timeout", "not_found", "rejected", "error"].map((s) => <option key={s}>{s}</option>)}</Select>
      </div>
      <ErrorBox error={calls.error} />
      <Section title={`${calls.data?.total ?? "…"} tool calls`}>
        <DataTable rows={calls.data?.items} rowKey={(c) => c.id} empty="No tool calls recorded." cols={[
          { key: "t", header: "Tool", cell: (c) => <code className="text-xs">{c.tool}</code> }, { key: "s", header: "Status", cell: (c) => <StatusBadge value={c.status} /> },
          { key: "p", header: "Principal", cell: (c) => `${c.principal_kind} ${short(c.principal_id)}` }, { key: "c", header: "Channel", cell: (c) => c.channel },
          { key: "a", header: "Arguments (redacted)", cell: (c) => <code className="text-[11px]">{JSON.stringify(c.arguments).slice(0, 120)}</code> },
          { key: "e", header: "Error", cell: (c) => c.error || "—" }, { key: "d", header: "ms", cell: (c) => c.duration_ms.toFixed(1) }, { key: "w", header: "When", cell: (c) => dt(c.created_at) },
        ]} />
        <Pager data={calls.data} pager={pager} />
      </Section>
    </>
  );
}
