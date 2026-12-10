"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import type { Paged } from "@/lib/api";
import type { ApprovalRequest } from "@/lib/types";
import { dt, money } from "@/lib/format";
import { DataTable, ErrorBox, PageHeader, Pager, RiskBadge, Section, StatusBadge, useApi, usePager } from "@/components/common";
import { Badge } from "@/components/ui/badge";
import { Select } from "@/components/ui/input";

export default function ApprovalsInbox() {
  const router = useRouter();
  const pager = usePager(25);
  const [status, setStatus] = useState("pending,on_hold");
  const [mine, setMine] = useState(true);
  const { data, error } = useApi<Paged<ApprovalRequest>>("/api/approvals", { status, mine, limit: pager.limit, offset: pager.offset });
  return (
    <>
      <PageHeader title="Approvals inbox" description="Approval requests routed by policy. You cannot approve an invoice you uploaded or requested, above your limit, or outside your approver role. AI agents, connectors and background workers can never approve." />
      <div className="mb-3 flex flex-wrap items-center gap-3">
        <Select className="w-56" value={status} onChange={(e) => { setStatus(e.target.value); pager.reset(); }} aria-label="Status">
          <option value="pending,on_hold">Pending & on hold</option><option value="approved">Approved</option><option value="rejected">Rejected</option>
          <option value="changes_requested">Changes requested</option><option value="expired,invalidated,cancelled">Expired / invalidated / cancelled</option>
        </Select>
        <label className="flex items-center gap-1.5 text-sm"><input type="checkbox" checked={mine} onChange={(e) => setMine(e.target.checked)} /> Only policies where my role can approve</label>
      </div>
      <ErrorBox error={error} />
      <Section title={`${data?.total ?? "…"} requests`}>
        <DataTable rows={data?.items} rowKey={(r) => r.id} onRow={(r) => router.push(`/approvals/${r.id}`)} empty="Nothing waiting for you."
          cols={[
            { key: "inv", header: "Invoice", cell: (r) => <span className="font-medium text-primary">{r.invoice?.reference}</span> },
            { key: "sup", header: "Supplier", cell: (r) => r.invoice?.supplier_name || "—" },
            { key: "amt", header: "Amount", className: "text-right tabular", cell: (r) => money(r.amount, r.currency) },
            { key: "risk", header: "Risk", cell: (r) => r.invoice?.risk_level ? <RiskBadge value={r.invoice.risk_level} /> : "—" },
            { key: "pol", header: "Policy", cell: (r) => <>{r.policy_snapshot?.name}<div className="text-[11px] text-muted-foreground">{r.approvals_so_far ?? 0}/{r.required_approvals} approvals</div></> },
            { key: "st", header: "Status", cell: (r) => <StatusBadge value={r.status} /> },
            { key: "due", header: "Invoice due", cell: (r) => r.invoice?.due_date || "—" },
            { key: "exp", header: "Request expires", cell: (r) => dt(r.expires_at) },
            { key: "me", header: "You", cell: (r) => r.can_decide ? <Badge variant="success">can decide</Badge> : <span className="text-[11px] text-muted-foreground" title={(r.decision_blockers || []).join("; ")}>{(r.decision_blockers || [])[0] || "—"}</span> },
          ]} />
        <Pager data={data} pager={pager} />
      </Section>
    </>
  );
}
