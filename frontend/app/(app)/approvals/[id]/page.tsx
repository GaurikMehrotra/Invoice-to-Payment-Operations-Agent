"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import { dt, label, money } from "@/lib/format";
import type { ApprovalRequest } from "@/lib/types";
import { BackLink, DataTable, ErrorBox, Json, KV, Loading, PageHeader, RiskBadge, Section, StatusBadge, useAction, useApi } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Field, Select, Textarea } from "@/components/ui/input";

export default function ApprovalDetail() {
  const { id } = useParams<{ id: string }>();
  const { data: r, error, isLoading } = useApi<ApprovalRequest>(`/api/approvals/${id}`);
  const codes = useApi<string[]>("/api/approvals-meta/reason-codes");
  const act = useAction<{ decision: string; comment: string; reason_code: string | null }>("POST", `/api/approvals/${id}/decisions`);
  const [comment, setComment] = useState("");
  const [code, setCode] = useState("");
  if (isLoading) return <Loading />;
  if (!r) return <ErrorBox error={error} />;
  const decide = (decision: string) => act.mutate({ decision, comment, reason_code: code || null });
  const open = ["pending", "on_hold"].includes(r.status);
  return (
    <>
      <BackLink href="/approvals">Approvals inbox</BackLink>
      <PageHeader title={`Approve ${r.invoice?.reference}?`} description={`${r.invoice?.supplier_name || "Unknown supplier"} · ${r.invoice?.invoice_number || ""}`}
        actions={<Button variant="outline" asChild><Link href={`/invoices/${r.invoice_id}`}>Open invoice & document</Link></Button>} />
      <div className="grid gap-4 lg:grid-cols-3">
        <div className="space-y-4 lg:col-span-2">
          <Section title="Request">
            <div className="p-4"><KV rows={[
              ["Amount", <b className="text-lg tabular">{money(r.amount, r.currency)}</b>],
              ["Status", <StatusBadge value={r.status} />],
              ["Invoice version", `v${r.invoice_version}${r.invoice?.current_version && r.invoice.current_version !== r.invoice_version ? ` (invoice is now v${r.invoice.current_version}: this request is stale)` : " (current)"}`],
              ["Policy", `${r.policy_snapshot?.name} (v${r.policy_snapshot?.version}) — ${r.required_approvals} distinct approver(s) from ${r.approver_roles.join(", ")}`],
              ["Progress", `${r.approvals_so_far ?? 0} of ${r.required_approvals} approvals`],
              ["Requested by", `${r.requested_by_type}${r.request_note ? ` — “${r.request_note}”` : ""}`],
              ["Expires", dt(r.expires_at)], ["Invalidated", r.invalidated_reason || "—"],
              ["Risk", r.invoice?.risk_level ? <RiskBadge value={r.invoice.risk_level} /> : "—"],
            ]} /></div>
          </Section>
          <Section title="Risk summary at request time"><div className="p-3"><Json value={r.risk_summary} /></div></Section>
          <Section title="Decisions">
            <DataTable rows={r.decisions} rowKey={(d) => d.id} empty="No decisions yet." cols={[
              { key: "d", header: "Decision", cell: (d) => <StatusBadge value={d.decision} /> },
              { key: "w", header: "Approver", cell: (d) => d.approver_name || d.approver_id },
              { key: "c", header: "Comment", cell: (d) => d.comment || "—" },
              { key: "r", header: "Reason code", cell: (d) => d.reason_code ? label(d.reason_code) : "—" },
              { key: "v", header: "Version", cell: (d) => `v${d.invoice_version}` },
              { key: "t", header: "When", cell: (d) => dt(d.created_at) },
            ]} />
          </Section>
        </div>
        <Section title="Your decision">
          <div className="space-y-3 p-4">
            {!r.can_decide && (
              <div className="rounded-md border border-warning/60 bg-warning/10 p-3 text-sm">
                <b>You cannot approve or reject this request:</b>
                <ul className="mt-1 list-disc pl-5">{(r.decision_blockers || []).map((b) => <li key={b}>{b}</li>)}</ul>
              </div>
            )}
            <Field label="Comment"><Textarea value={comment} onChange={(e) => setComment(e.target.value)} placeholder="What did you check?" /></Field>
            <Field label="Reason code (required to reject)"><Select value={code} onChange={(e) => setCode(e.target.value)}><option value="">—</option>{codes.data?.map((c) => <option key={c} value={c}>{label(c)}</option>)}</Select></Field>
            <ErrorBox error={act.error} />
            {act.isSuccess && <p className="text-sm text-[oklch(0.45_0.11_155)]">Decision recorded.</p>}
            <div className="grid grid-cols-2 gap-2">
              <Button disabled={!r.can_decide || !open || act.isPending} onClick={() => decide("approve")}>Approve</Button>
              <Button variant="destructive" disabled={!r.can_decide || !open || !code || act.isPending} onClick={() => decide("reject")}>Reject</Button>
              <Button variant="outline" disabled={!r.can_decide || !open || comment.length < 3 || act.isPending} onClick={() => decide("request_changes")}>Request changes</Button>
              {r.status === "on_hold"
                ? <Button variant="outline" disabled={!r.can_decide || act.isPending} onClick={() => decide("release_hold")}>Release hold</Button>
                : <Button variant="outline" disabled={!r.can_decide || !open || act.isPending} onClick={() => decide("hold")}>Put on hold</Button>}
              <Button variant="ghost" className="col-span-2" disabled={comment.length < 3 || act.isPending} onClick={() => decide("comment")}>Comment only</Button>
            </div>
            <p className="text-xs text-muted-foreground">The server re-checks separation of duties, your limit (same currency only, no FX), the invoice version and open blocking exceptions on submit. After the final approval a simulated payment instruction is prepared automatically.</p>
          </div>
        </Section>
      </div>
    </>
  );
}
