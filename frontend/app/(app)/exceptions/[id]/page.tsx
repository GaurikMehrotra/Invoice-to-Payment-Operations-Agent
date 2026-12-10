"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import { useAuth } from "@/lib/auth";
import { dt, money } from "@/lib/format";
import type { InvException } from "@/lib/types";
import { AIDraftNote, BackLink, DataTable, ErrorBox, Json, KV, Loading, PageHeader, Section, StatusBadge, useAction, useApi } from "@/components/common";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Field, Textarea } from "@/components/ui/input";

type Ev = { id: string; action: string; from_status: string | null; to_status: string | null; actor_id: string; actor_type: string; note: string | null; created_at: string };
type Full = InvException & { events: Ev[]; invoice: { id: string; reference: string; state: string; supplier_name: string | null } };

export default function ExceptionDetail() {
  const { id } = useParams<{ id: string }>();
  const { can } = useAuth();
  const { data: e, error, isLoading } = useApi<Full>(`/api/exceptions/${id}`);
  const act = useAction<{ action: string; note: string; recheck: boolean }>("POST", `/api/exceptions/${id}/actions`);
  const [note, setNote] = useState("");
  if (isLoading) return <Loading />;
  if (!e) return <ErrorBox error={error} />;
  const draft = e.status === "draft";
  const open = ["open", "reopened", "info_requested"].includes(e.status);
  const run = (action: string) => act.mutate({ action, note, recheck: true }, { onSuccess: () => setNote("") });
  return (
    <>
      <BackLink href="/exceptions">Exception queue</BackLink>
      <PageHeader title={e.title} description={e.description} />
      <div className="grid gap-4 lg:grid-cols-3">
        <div className="space-y-4 lg:col-span-2">
          {draft && <AIDraftNote />}
          <Section title="Details">
            <div className="p-4"><KV rows={[
              ["Status", <StatusBadge value={e.status} />], ["Severity", <StatusBadge value={e.severity} />],
              ["Blocking", e.blocking ? <Badge variant="destructive">blocks approval</Badge> : "no"], ["Category", <code className="text-xs">{e.category}</code>],
              ["Source", e.source], ["Invoice", <Link className="text-primary" href={`/invoices/${e.invoice.id}`}>{e.invoice.reference} · {e.invoice.supplier_name} ({e.invoice.state})</Link>],
              ["Invoice line", e.invoice_line_no ?? "—"], ["Recommended action", e.recommended_action],
              ["Invoice total", money(e.grand_total, e.currency)], ["Raised", dt(e.created_at)],
              ["Resolution", e.resolution_note ? `${e.resolution_note} (${dt(e.resolved_at)})` : "—"],
            ]} /></div>
          </Section>
          <Section title="Deterministic result"><div className="p-3"><Json value={e.deterministic_result} /></div></Section>
          <Section title="Evidence">
            <DataTable rows={e.evidence} rowKey={(x) => x.ref} empty="No evidence references." cols={[
              { key: "l", header: "Label", cell: (x) => x.label }, { key: "v", header: "Value", cell: (x) => x.value ?? "—" },
              { key: "t", header: "Source", cell: (x) => x.source_type }, { key: "r", header: "Reference", cell: (x) => <code className="text-[11px]">{x.ref}</code> },
            ]} />
          </Section>
          <Section title="Activity">
            <DataTable rows={e.events} rowKey={(x) => x.id} cols={[
              { key: "a", header: "Action", cell: (x) => x.action }, { key: "s", header: "Status", cell: (x) => `${x.from_status || "—"} → ${x.to_status || "—"}` },
              { key: "n", header: "Note", cell: (x) => x.note || "—" }, { key: "w", header: "By", cell: (x) => `${x.actor_type}` }, { key: "t", header: "When", cell: (x) => dt(x.created_at) },
            ]} />
          </Section>
        </div>
        <div>
          {can("exception.manage") ? (
            <Section title="Work this exception">
              <div className="space-y-3 p-4">
                <Field label="Note (required for every action, audited)"><Textarea value={note} onChange={(x) => setNote(x.target.value)} placeholder="What did you verify, with whom?" /></Field>
                <ErrorBox error={act.error} />
                <div className="flex flex-wrap gap-2">
                  {draft ? <>
                    <Button disabled={note.length < 3 || act.isPending} onClick={() => run("confirm_draft")}>Confirm as real exception</Button>
                    <Button variant="outline" disabled={note.length < 3 || act.isPending} onClick={() => run("discard_draft")}>Discard draft</Button>
                  </> : open ? <>
                    <Button disabled={note.length < 3 || act.isPending} onClick={() => run("resolve")}>Resolve</Button>
                    <Button variant="outline" disabled={note.length < 3 || act.isPending} onClick={() => run("request_info")}>Request information</Button>
                  </> : <Button variant="outline" disabled={note.length < 3 || act.isPending} onClick={() => run("reopen")}>Reopen</Button>}
                  <Button variant="ghost" disabled={note.length < 3 || act.isPending} onClick={() => run("note")}>Add note</Button>
                </div>
                <p className="text-xs text-muted-foreground">Resolving the last blocking exception re-runs the deterministic checks; the invoice goes back to approval only if they pass. If the underlying condition still holds after a re-extraction, the exception is raised again.</p>
              </div>
            </Section>
          ) : <p className="text-sm text-muted-foreground">Read-only: your role cannot work exceptions.</p>}
        </div>
      </div>
    </>
  );
}
