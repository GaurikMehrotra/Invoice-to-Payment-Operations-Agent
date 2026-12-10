"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import type { Paged } from "@/lib/api";
import type { InvException } from "@/lib/types";
import { ago, money } from "@/lib/format";
import { DataTable, ErrorBox, PageHeader, Pager, Section, StatusBadge, useApi, usePager } from "@/components/common";
import { Badge } from "@/components/ui/badge";
import { Select } from "@/components/ui/input";

type Cat = { key: string; severity: string; title: string; next_step: string };

function ExceptionsQueue() {
  const router = useRouter();
  const sp = useSearchParams();
  const pager = usePager(30);
  const [f, setF] = useState({ status: "open,reopened,info_requested,draft", category: "", severity: "" });
  const invoiceId = sp.get("invoice_id") || undefined;
  const cats = useApi<Cat[]>("/api/exceptions/categories");
  const { data, error } = useApi<Paged<InvException>>("/api/exceptions", { ...f, invoice_id: invoiceId, limit: pager.limit, offset: pager.offset });
  const upd = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLSelectElement>) => { setF({ ...f, [k]: e.target.value }); pager.reset(); };
  return (
    <>
      <PageHeader title="Exception work queue" description="Every financial exception is raised by deterministic checks or a document screen, and is closed only by a person. AI-drafted exceptions stay drafts until a person confirms them." />
      <div className="mb-3 grid grid-cols-1 gap-2 md:grid-cols-4">
        <Select value={f.status} onChange={upd("status")} aria-label="Status">
          <option value="open,reopened,info_requested,draft">Open, info requested & drafts</option>
          <option value="open,reopened">Open</option><option value="info_requested">Info requested</option>
          <option value="draft">AI drafts</option><option value="resolved">Resolved</option>
          <option value="open,reopened,info_requested,draft,resolved">All</option>
        </Select>
        <Select value={f.category} onChange={upd("category")} aria-label="Category">
          <option value="">All {cats.data?.length ?? ""} categories</option>
          {cats.data?.map((c) => <option key={c.key} value={c.key}>{c.title}</option>)}
        </Select>
        <Select value={f.severity} onChange={upd("severity")} aria-label="Severity"><option value="">Any severity</option><option>critical</option><option>high</option><option>medium</option><option>low</option></Select>
        {invoiceId && <Link href="/exceptions" className="self-center text-xs text-primary">Clear invoice filter</Link>}
      </div>
      <ErrorBox error={error} />
      <Section title={`${data?.total ?? "…"} exceptions`}>
        <DataTable rows={data?.items} rowKey={(r) => r.id} onRow={(r) => router.push(`/exceptions/${r.id}`)} empty="Queue is empty."
          cols={[
            { key: "sev", header: "Severity", cell: (r) => <StatusBadge value={r.severity} /> },
            { key: "t", header: "Exception", cell: (r) => <><div className="font-medium">{r.title}</div><div className="max-w-md truncate text-xs text-muted-foreground">{r.description}</div></> },
            { key: "b", header: "", cell: (r) => r.blocking ? <Badge variant="destructive">blocking</Badge> : <Badge variant="secondary">info</Badge> },
            { key: "st", header: "Status", cell: (r) => <StatusBadge value={r.status} /> },
            { key: "inv", header: "Invoice", cell: (r) => <Link onClick={(e) => e.stopPropagation()} className="text-primary" href={`/invoices/${r.invoice_id}`}>{r.invoice_reference}</Link> },
            { key: "sup", header: "Supplier", cell: (r) => r.supplier_name || "—" },
            { key: "amt", header: "Invoice total", className: "text-right tabular", cell: (r) => money(r.grand_total, r.currency) },
            { key: "src", header: "Source", cell: (r) => r.source },
            { key: "age", header: "Age", cell: (r) => ago(r.created_at) },
          ]} />
        <Pager data={data} pager={pager} />
      </Section>
      {cats.data && (
        <Section title="Exception categories" className="mt-4">
          <DataTable rows={cats.data} rowKey={(c) => c.key} cols={[
            { key: "t", header: "Category", cell: (c) => <><div className="font-medium">{c.title}</div><code className="text-[11px] text-muted-foreground">{c.key}</code></> },
            { key: "s", header: "Default severity", cell: (c) => <StatusBadge value={c.severity} /> },
            { key: "n", header: "Recommended next step", cell: (c) => c.next_step },
          ]} />
        </Section>
      )}
    </>
  );
}

export default function Page() {
  return <Suspense><ExceptionsQueue /></Suspense>;
}
