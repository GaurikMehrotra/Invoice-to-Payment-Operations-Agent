"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import type { Paged } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { DataTable, ErrorBox, PageHeader, Pager, Section, StatusBadge, useAction, useApi, usePager } from "@/components/common";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, Input } from "@/components/ui/input";

type Supplier = { id: string; code: string; name: string; country: string | null; status: string; is_blocked: boolean; verification_status: string; default_currency: string; allowed_currencies: string[]; payment_terms_days: number; source_system: string | null };

export default function Suppliers() {
  const router = useRouter();
  const { can } = useAuth();
  const pager = usePager(50);
  const [q, setQ] = useState("");
  const [open, setOpen] = useState(false);
  const { data, error } = useApi<Paged<Supplier>>("/api/suppliers", { q, limit: pager.limit, offset: pager.offset });
  return (
    <>
      <PageHeader title="Suppliers" description="Supplier master data. A supplier is verified only from trusted master data or by a second person — never because a document or AI model names it."
        actions={can("supplier.manage") && <Button onClick={() => setOpen(true)}>New supplier</Button>} />
      <Input className="mb-3 max-w-sm" placeholder="Search code or name" value={q} onChange={(e) => { setQ(e.target.value); pager.reset(); }} aria-label="Search suppliers" />
      <ErrorBox error={error} />
      <Section title={`${data?.total ?? "…"} suppliers`}>
        <DataTable rows={data?.items} rowKey={(r) => r.id} onRow={(r) => router.push(`/suppliers/${r.id}`)} cols={[
          { key: "c", header: "Code", cell: (r) => <code className="text-xs">{r.code}</code> },
          { key: "n", header: "Name", cell: (r) => <span className="font-medium">{r.name}</span> },
          { key: "co", header: "Country", cell: (r) => r.country || "—" },
          { key: "v", header: "Verification", cell: (r) => <StatusBadge value={r.verification_status} /> },
          { key: "s", header: "Status", cell: (r) => r.is_blocked ? <Badge variant="destructive">blocked</Badge> : <StatusBadge value={r.status} /> },
          { key: "cur", header: "Currencies", cell: (r) => (r.allowed_currencies.length ? r.allowed_currencies : [r.default_currency]).join(", ") },
          { key: "t", header: "Terms", cell: (r) => `${r.payment_terms_days} days` },
          { key: "src", header: "Source", cell: (r) => r.source_system || "manual" },
        ]} />
        <Pager data={data} pager={pager} />
      </Section>
      {open && <NewSupplier onClose={() => setOpen(false)} />}
    </>
  );
}

function NewSupplier({ onClose }: { onClose: () => void }) {
  const [f, setF] = useState({ code: "", name: "", legal_name: "", country: "", default_currency: "USD", allowed_currencies: "", payment_terms_days: 30, beneficiary_ref: "", tax_id: "", aliases: "" });
  const act = useAction<unknown>("POST", "/api/suppliers");
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement>) => setF({ ...f, [k]: e.target.value });
  const list = (s: string) => s.split(",").map((x) => x.trim()).filter(Boolean);
  return (
    <Dialog open onClose={onClose} title="New supplier (unverified)" wide>
      <div className="grid gap-3 md:grid-cols-2">
        <Field label="Code"><Input value={f.code} onChange={set("code")} /></Field>
        <Field label="Name"><Input value={f.name} onChange={set("name")} /></Field>
        <Field label="Legal name"><Input value={f.legal_name} onChange={set("legal_name")} /></Field>
        <Field label="Country (ISO-2)"><Input maxLength={2} value={f.country} onChange={set("country")} /></Field>
        <Field label="Default currency"><Input maxLength={3} value={f.default_currency} onChange={set("default_currency")} /></Field>
        <Field label="Allowed currencies" hint="Comma-separated"><Input value={f.allowed_currencies} onChange={set("allowed_currencies")} /></Field>
        <Field label="Payment terms (days)"><Input type="number" value={f.payment_terms_days} onChange={(e) => setF({ ...f, payment_terms_days: Number(e.target.value) })} /></Field>
        <Field label="Beneficiary reference" hint="Reference to banking details held in the finance system — never account numbers here"><Input value={f.beneficiary_ref} onChange={set("beneficiary_ref")} /></Field>
        <Field label="Tax ID"><Input value={f.tax_id} onChange={set("tax_id")} /></Field>
        <Field label="Aliases" hint="Comma-separated trading names"><Input value={f.aliases} onChange={set("aliases")} /></Field>
      </div>
      <div className="mt-3"><ErrorBox error={act.error} /></div>
      <div className="mt-3 flex justify-end gap-2">
        <Button variant="ghost" onClick={onClose}>Close</Button>
        <Button disabled={act.isPending} onClick={() => act.mutate({ ...f, country: f.country || null, legal_name: f.legal_name || null, beneficiary_ref: f.beneficiary_ref || null, tax_id: f.tax_id || null, allowed_currencies: list(f.allowed_currencies), aliases: list(f.aliases) }, { onSuccess: onClose })}>Create</Button>
      </div>
    </Dialog>
  );
}
