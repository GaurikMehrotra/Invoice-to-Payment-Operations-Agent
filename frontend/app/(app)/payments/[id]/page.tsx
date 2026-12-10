"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useAuth } from "@/lib/auth";
import type { PaymentInstruction } from "@/lib/types";
import { dt, money } from "@/lib/format";
import { BackLink, DataTable, ErrorBox, Json, KV, Loading, PageHeader, Section, SimulatedPaymentBanner, StatusBadge, useAction, useApi } from "@/components/common";
import { Button } from "@/components/ui/button";

export default function PaymentDetail() {
  const { id } = useParams<{ id: string }>();
  const { can } = useAuth();
  const { data: p, error, isLoading } = useApi<PaymentInstruction>(`/api/payments/${id}`);
  const retry = useAction<void>("POST", `/api/payments/${id}/retry`);
  if (isLoading) return <Loading />;
  if (!p) return <ErrorBox error={error} />;
  return (
    <>
      <SimulatedPaymentBanner />
      <BackLink href="/payments">Payment instructions</BackLink>
      <PageHeader title={`${p.reference} — ${money(p.amount, p.currency)}`} description="Simulated payment instruction. No money is transferred."
        actions={p.status === "failed" && can("payment.retry") && <Button onClick={() => retry.mutate()} disabled={retry.isPending}>Retry submission</Button>} />
      <ErrorBox error={retry.error} />
      <div className="grid gap-4 lg:grid-cols-2">
        <Section title="Instruction">
          <div className="p-4"><KV rows={[
            ["Status", <StatusBadge value={p.status} />], ["Invoice", <Link className="text-primary" href={`/invoices/${p.invoice_id}`}>{p.invoice_reference}</Link>],
            ["Amount", <b className="tabular">{money(p.amount, p.currency)}</b>], ["Beneficiary reference", p.beneficiary_ref],
            ["Requested execution date", p.requested_execution_date], ["Approved invoice version", `v${p.invoice_version}`],
            ["Approvers", p.approver_ids.length], ["Simulator reference", p.external_ref || "—"], ["Attempts", p.attempts],
            ["Last error", p.last_error || "—"], ["Created by", p.created_by], ["Created", dt(p.created_at)],
          ]} /></div>
        </Section>
        <Section title="Idempotency">
          <div className="space-y-2 p-4 text-sm">
            <p>Each instruction carries one idempotency key derived from the invoice, approved version and content hash. Re-submitting the same instruction returns the original simulator entry (a replay) instead of creating a second payment.</p>
            <code className="block break-all rounded bg-muted p-2 text-xs">{(p as unknown as { idempotency_key: string }).idempotency_key}</code>
          </div>
        </Section>
      </div>
      <Section title="Submission attempts" className="mt-4">
        <DataTable rows={p.submissions} rowKey={(s) => s.id} empty="Not submitted yet." cols={[
          { key: "a", header: "#", cell: (s) => s.attempt }, { key: "s", header: "Result", cell: (s) => <StatusBadge value={s.status} /> },
          { key: "c", header: "Code", cell: (s) => s.status_code ?? "—" }, { key: "e", header: "Error", cell: (s) => s.error_category || "—" },
          { key: "d", header: "Duration", cell: (s) => `${s.duration_ms.toFixed(1)} ms` }, { key: "r", header: "Response", cell: (s) => <Json value={s.response} /> },
          { key: "t", header: "When", cell: (s) => dt(s.created_at) },
        ]} />
      </Section>
    </>
  );
}
