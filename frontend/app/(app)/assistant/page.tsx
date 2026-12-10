"use client";

import Link from "next/link";
import { useState } from "react";
import { api, type Paged } from "@/lib/api";
import type { InvoiceSummary } from "@/lib/types";
import { AIDraftNote, ErrorBox, Json, PageHeader, Section, StatusBadge, useApi } from "@/components/common";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Field, Select, Textarea } from "@/components/ui/input";

type Answer = { mode: string; provider: string; model: string; status: string; explanation: string | null; out_of_scope: boolean; executed: { tool: string; status: string; result?: unknown; error?: string | null }[]; proposed: { tool: string; arguments: Record<string, unknown>; note: string }[] };
type Turn = { q: string; invoiceRef?: string; a?: Answer; err?: unknown };

const EXAMPLES = ["Why does the unit price differ from the purchase order?", "Has everything on this invoice been received?", "Find the purchase order for this invoice", "Approve and pay this invoice"];

export default function Assistant() {
  const invs = useApi<Paged<InvoiceSummary>>("/api/invoices", { limit: 100 });
  const [invoiceId, setInvoiceId] = useState("");
  const [q, setQ] = useState("");
  const [turns, setTurns] = useState<Turn[]>([]);
  const [busy, setBusy] = useState(false);
  async function ask(question = q) {
    if (question.trim().length < 2) return;
    setBusy(true);
    const ref = invs.data?.items.find((i) => i.id === invoiceId)?.reference;
    try {
      const a = await api<Answer>("/api/agent/ask", { method: "POST", body: { question, invoice_id: invoiceId || null } });
      setTurns((t) => [{ q: question, invoiceRef: ref, a }, ...t]);
    } catch (err) { setTurns((t) => [{ q: question, invoiceRef: ref, err }, ...t]); }
    finally { setBusy(false); setQ(""); }
  }
  return (
    <>
      <PageHeader title="Operator assistant" description="Ask about an invoice in plain language. The assistant can only call the read-only tools (get invoice, find purchase order, compare receipt). Anything that changes data is returned as a proposal for you to carry out in the application; approval and payment requests are refused." />
      <div className="grid gap-4 lg:grid-cols-3">
        <Section title="Ask">
          <div className="space-y-3 p-4">
            <AIDraftNote mode={turns[0]?.a?.mode} />
            <Field label="Invoice context"><Select value={invoiceId} onChange={(e) => setInvoiceId(e.target.value)}><option value="">None</option>{invs.data?.items.map((i) => <option key={i.id} value={i.id}>{i.reference} — {i.supplier_name}</option>)}</Select></Field>
            <Field label="Question"><Textarea value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) void ask(); }} /></Field>
            <Button disabled={busy || q.trim().length < 2} onClick={() => void ask()}>{busy ? "Thinking…" : "Ask"}</Button>
            <div className="flex flex-wrap gap-1">{EXAMPLES.map((x) => <button key={x} className="rounded border px-2 py-0.5 text-xs hover:bg-muted" onClick={() => void ask(x)}>{x}</button>)}</div>
          </div>
        </Section>
        <div className="space-y-3 lg:col-span-2">
          {!turns.length && <p className="text-sm text-muted-foreground">Answers appear here, with every tool call shown.</p>}
          {turns.map((t, i) => (
            <Section key={i} title={<>{t.q} {t.invoiceRef && <Badge variant="secondary">{t.invoiceRef}</Badge>}</>}>
              <div className="space-y-2 p-4 text-sm">
                <ErrorBox error={t.err} />
                {t.a && <>
                  <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                    {t.a.mode === "demo_deterministic" ? <Badge variant="warning">DEMO planner — not a model</Badge> : <Badge>{t.a.provider} · {t.a.model}</Badge>}
                    <StatusBadge value={t.a.status} />{t.a.out_of_scope && <Badge variant="destructive">out of scope</Badge>}
                  </div>
                  <p>{t.a.explanation}</p>
                  {t.a.executed.map((x, j) => (
                    <details key={j} className="rounded border p-2"><summary className="cursor-pointer text-xs"><code>{x.tool}</code> <StatusBadge value={x.status} /> {x.error}</summary><Json value={x.result} /></details>
                  ))}
                  {t.a.proposed.map((x, j) => (
                    <div key={j} className="rounded border border-warning/60 bg-warning/10 p-2 text-xs"><b>Proposed, not executed:</b> <code>{x.tool}</code> {JSON.stringify(x.arguments)} — {x.note} {t.invoiceRef && invoiceId && <Link className="text-primary" href={`/invoices/${invoiceId}`}>Open invoice</Link>}</div>
                  ))}
                </>}
              </div>
            </Section>
          ))}
        </div>
      </div>
    </>
  );
}
