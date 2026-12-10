"use client";

import { useState } from "react";
import type { Paged } from "@/lib/api";
import { dt } from "@/lib/format";
import { DataTable, ErrorBox, Json, PageHeader, Pager, Section, StatusBadge, useApi, usePager } from "@/components/common";
import { Select } from "@/components/ui/input";

type E = { id: string; event_type: string; source: string; severity: string; message: string; detail: unknown; correlation_id: string | null; created_at: string };

export default function OpsEvents() {
  const pager = usePager(50);
  const [severity, setSeverity] = useState("");
  const { data, error } = useApi<Paged<E>>("/api/ops/events", { severity, limit: pager.limit, offset: pager.offset });
  return (
    <>
      <PageHeader title="Operational events" description="Connector lifecycle events, retries, rate limits and worker problems — operational signals, separate from the audit trail." />
      <Select className="mb-3 w-44" value={severity} onChange={(e) => setSeverity(e.target.value)} aria-label="Severity"><option value="">All severities</option><option>info</option><option>warning</option><option>error</option></Select>
      <ErrorBox error={error} />
      <Section title={`${data?.total ?? "…"} events`}>
        <DataTable rows={data?.items} rowKey={(e) => e.id} empty="No operational events recorded." cols={[
          { key: "t", header: "When", cell: (e) => dt(e.created_at) }, { key: "s", header: "Severity", cell: (e) => <StatusBadge value={e.severity === "error" ? "error" : e.severity === "warning" ? "warn" : "ok"} /> },
          { key: "ty", header: "Type", cell: (e) => <code className="text-xs">{e.event_type}</code> }, { key: "src", header: "Source", cell: (e) => e.source },
          { key: "m", header: "Message", cell: (e) => e.message }, { key: "d", header: "Detail", cell: (e) => <details><summary className="cursor-pointer text-xs">detail</summary><Json value={e.detail} /></details> },
        ]} />
        <Pager data={data} pager={pager} />
      </Section>
    </>
  );
}
