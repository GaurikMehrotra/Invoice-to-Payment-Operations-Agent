"use client";

import Link from "next/link";
import { useState } from "react";
import type { Paged } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { dt, money } from "@/lib/format";
import { ErrorBox, Empty, Loading, PageHeader, Section, StatusBadge, useAction, useApi } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Select, Textarea } from "@/components/ui/input";

type Inv = { id: string; reference: string; supplier_name: string | null; invoice_number: string | null; invoice_date: string | null; currency: string | null; grand_total: string | null; state: string; received_at: string };
type Cand = { id: string; score: number; classification: string; signals: { signal: string; detail: string; weight: number }[]; review_status: string; review_note: string | null; reviewed_at: string | null; invoice: Inv; candidate: Inv };

function Side({ t, i }: { t: string; i: Inv }) {
  return (
    <div className="rounded-md border p-3 text-sm">
      <div className="text-[11px] uppercase text-muted-foreground">{t}</div>
      <Link className="font-medium text-primary" href={`/invoices/${i.id}`}>{i.reference}</Link> <StatusBadge value={i.state} />
      <div>{i.supplier_name} · {i.invoice_number}</div>
      <div className="tabular">{money(i.grand_total, i.currency)} · {i.invoice_date}</div>
      <div className="text-xs text-muted-foreground">received {dt(i.received_at)}</div>
    </div>
  );
}

function Card({ c }: { c: Cand }) {
  const { can } = useAuth();
  const [note, setNote] = useState("");
  const act = useAction<{ decision: string; note: string }>("POST", `/api/duplicates/${c.id}/review`);
  return (
    <div className="space-y-3 p-4">
      <div className="flex flex-wrap items-center gap-2"><StatusBadge value={c.classification} /><span className="text-sm">score <b className="tabular">{c.score.toFixed(2)}</b></span><StatusBadge value={c.review_status} /></div>
      <div className="grid gap-3 md:grid-cols-2"><Side t="New invoice" i={c.invoice} /><Side t="Possible original" i={c.candidate} /></div>
      <ul className="text-xs">{c.signals.map((s) => <li key={s.signal}><b>{s.signal}</b> (weight {s.weight}): {s.detail}</li>)}</ul>
      {c.review_status === "open" && can("duplicate.review") ? (
        <div className="space-y-2">
          <Textarea placeholder="Review note (required): e.g. confirmed with supplier that this is a resend" value={note} onChange={(e) => setNote(e.target.value)} />
          <ErrorBox error={act.error} />
          <div className="flex gap-2">
            <Button variant="destructive" disabled={note.length < 3 || act.isPending} onClick={() => act.mutate({ decision: "confirm", note })}>Confirm duplicate</Button>
            <Button variant="outline" disabled={note.length < 3 || act.isPending} onClick={() => act.mutate({ decision: "dismiss", note })}>Not a duplicate</Button>
          </div>
        </div>
      ) : c.review_note && <p className="text-xs">Review: {c.review_note} ({dt(c.reviewed_at)})</p>}
    </div>
  );
}

export default function Duplicates() {
  const [status, setStatus] = useState("open");
  const { data, error, isLoading } = useApi<Paged<Cand>>("/api/duplicates", { status, limit: 50 });
  return (
    <>
      <PageHeader title="Duplicate review" description="Candidates come from deterministic signals. The system never makes the final duplicate decision on similarity alone: a reviewer confirms or dismisses each candidate." />
      <Select className="mb-3 w-56" value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Review status"><option value="open">Awaiting review</option><option value="confirmed">Confirmed</option><option value="dismissed">Dismissed</option></Select>
      <ErrorBox error={error} />
      {isLoading ? <Loading /> : !data?.items.length ? <Empty>No duplicate candidates in this view.</Empty> : (
        <div className="space-y-4">{data.items.map((c) => <Section key={c.id} title={`${c.invoice.reference} ↔ ${c.candidate.reference}`}><Card c={c} /></Section>)}</div>
      )}
    </>
  );
}
