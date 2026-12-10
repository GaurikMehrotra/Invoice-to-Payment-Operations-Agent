"use client";

import { useEffect, useState } from "react";
import type { Paged } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { dt, money } from "@/lib/format";
import { DataTable, ErrorBox, PageHeader, Section, SimulatedPaymentBanner, StatusBadge, useAction, useApi } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Field, Input, Select } from "@/components/ui/input";

type Entry = { id: string; external_ref: string; instruction_reference: string; supplier_code: string; beneficiary_ref: string; currency: string; amount: string; status: string; created_at: string; idempotency_key: string };
type Cfg = { config: { mode: string; transient_failures_per_instruction: number } };

export default function FinanceSimulator() {
  const { can } = useAuth();
  const ledger = useApi<Paged<Entry>>("/api/finance-simulator/ledger", { limit: 100 });
  const cfg = useApi<Cfg>("/api/finance-simulator/config");
  const save = useAction<Cfg["config"]>("PUT", "/api/finance-simulator/config");
  const [c, setC] = useState({ mode: "normal", transient_failures_per_instruction: 2 });
  useEffect(() => { if (cfg.data) setC(cfg.data.config); }, [cfg.data]);
  return (
    <>
      <SimulatedPaymentBanner />
      <PageHeader title="Finance system simulator" description="An internal stand-in for an ERP/treasury system, implemented as an integration-core target connector. It records instructions in a ledger table and can be set to fail, so retries and failure handling can be demonstrated. It cannot move money." />
      <div className="grid gap-4 lg:grid-cols-3">
        <Section title="Behaviour">
          <div className="space-y-3 p-4">
            <Field label="Mode"><Select value={c.mode} disabled={!can("settings.manage")} onChange={(e) => setC({ ...c, mode: e.target.value })}>
              <option value="normal">normal — acknowledge every instruction</option>
              <option value="transient_failures">transient_failures — fail N times, then succeed</option>
              <option value="reject_all">reject_all — permanent rejection</option>
            </Select></Field>
            <Field label="Transient failures per instruction"><Input type="number" min={0} max={10} disabled={!can("settings.manage")} value={c.transient_failures_per_instruction} onChange={(e) => setC({ ...c, transient_failures_per_instruction: Number(e.target.value) })} /></Field>
            <ErrorBox error={save.error} />
            {can("settings.manage") && <Button onClick={() => save.mutate(c)} disabled={save.isPending}>Save</Button>}
          </div>
        </Section>
        <Section title={`Simulated ledger (${ledger.data?.total ?? "…"})`} className="lg:col-span-2">
          <DataTable rows={ledger.data?.items} rowKey={(e) => e.id} empty="No simulated entries." cols={[
            { key: "x", header: "Simulator ref", cell: (e) => <code className="text-xs">{e.external_ref}</code> },
            { key: "i", header: "Instruction", cell: (e) => e.instruction_reference },
            { key: "s", header: "Supplier", cell: (e) => `${e.supplier_code} · ${e.beneficiary_ref}` },
            { key: "a", header: "Amount", className: "text-right tabular", cell: (e) => money(e.amount, e.currency) },
            { key: "st", header: "Status", cell: (e) => <StatusBadge value={e.status} /> },
            { key: "t", header: "Recorded", cell: (e) => dt(e.created_at) },
          ]} />
        </Section>
      </div>
    </>
  );
}
