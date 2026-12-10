"use client";

import Link from "next/link";
import { useState } from "react";
import type { Paged } from "@/lib/api";
import { dt, short } from "@/lib/format";
import { DataTable, ErrorBox, Json, PageHeader, Pager, Section, StatusBadge, useApi, usePager } from "@/components/common";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input, Select } from "@/components/ui/input";

type Ev = { id: string; seq: number; actor_id: string; actor_type: string; action: string; resource_type: string; resource_id: string; invoice_id: string | null; correlation_id: string | null; outcome: string; details: Record<string, unknown>; hash: string; occurred_at: string };

export default function Audit() {
  const pager = usePager(50);
  const [f, setF] = useState({ action: "", resource_type: "", actor_id: "" });
  const { data, error } = useApi<Paged<Ev>>("/api/audit/events", { ...f, limit: pager.limit, offset: pager.offset });
  const [verify, setVerify] = useState(false);
  const chain = useApi<{ valid: boolean; checked: number; broken_at_seq?: number }>(verify ? "/api/audit/verify" : null);
  const [open, setOpen] = useState<string | null>(null);
  const upd = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => { setF({ ...f, [k]: e.target.value }); pager.reset(); };
  return (
    <>
      <PageHeader title="Audit trail" description="Append-only, hash-chained record of every security-relevant and financial action (database triggers forbid updates and deletes). Details are redacted before storage."
        actions={<Button variant="outline" onClick={() => { setVerify(true); void chain.refetch(); }}>Verify hash chain</Button>} />
      {verify && chain.data && (
        <div className={`mb-3 rounded-md border p-3 text-sm ${chain.data.valid ? "border-success/50 bg-success/10" : "border-destructive bg-destructive/10"}`}>
          {chain.data.valid ? `Chain intact: ${chain.data.checked} events verified.` : `Chain BROKEN at sequence ${chain.data.broken_at_seq} (${chain.data.checked} events).`}
        </div>
      )}
      <div className="mb-3 grid grid-cols-1 gap-2 md:grid-cols-3">
        <Input placeholder="Action prefix, e.g. approval." value={f.action} onChange={upd("action")} aria-label="Action" />
        <Select value={f.resource_type} onChange={upd("resource_type")} aria-label="Resource type"><option value="">All resources</option>{["invoice", "approval_request", "payment_instruction", "exception", "supplier", "tool_call", "user", "organization", "credential", "integration_connection", "webhook_endpoint", "api_token", "evaluation"].map((r) => <option key={r}>{r}</option>)}</Select>
        <Input placeholder="Actor id" value={f.actor_id} onChange={upd("actor_id")} aria-label="Actor" />
      </div>
      <ErrorBox error={error} />
      <Section title={`${data?.total ?? "…"} events`}>
        <DataTable rows={data?.items} rowKey={(e) => e.id} onRow={(e) => setOpen(open === e.id ? null : e.id)} cols={[
          { key: "s", header: "#", className: "tabular", cell: (e) => e.seq }, { key: "t", header: "When", cell: (e) => dt(e.occurred_at) },
          { key: "a", header: "Action", cell: (e) => <code className="text-xs">{e.action}</code> },
          { key: "who", header: "Actor", cell: (e) => <><Badge variant="secondary">{e.actor_type}</Badge> {e.actor_id.length > 24 ? short(e.actor_id) : e.actor_id}</> },
          { key: "r", header: "Resource", cell: (e) => <>{e.resource_type} {e.invoice_id ? <Link onClick={(x) => x.stopPropagation()} className="text-primary" href={`/invoices/${e.invoice_id}`}>{short(e.resource_id)}</Link> : short(e.resource_id)}</> },
          { key: "o", header: "Outcome", cell: (e) => <StatusBadge value={e.outcome === "success" ? "ok" : e.outcome} /> },
          { key: "d", header: "Details", cell: (e) => open === e.id ? <Json value={{ ...e.details, correlation_id: e.correlation_id, hash: e.hash }} /> : <span className="text-xs text-muted-foreground">{JSON.stringify(e.details).slice(0, 80)}</span> },
        ]} />
        <Pager data={data} pager={pager} />
      </Section>
    </>
  );
}
