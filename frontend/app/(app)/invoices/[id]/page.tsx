"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useMemo, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Bot, CheckCircle2, Pencil, RefreshCw } from "lucide-react";
import { api } from "@/lib/api";
import { dt, label, money, pct, qty, short } from "@/lib/format";
import type { ApprovalRequest, Evidence, InvException, PaymentInstruction } from "@/lib/types";
import { DocumentViewer, type Highlight } from "@/components/document-viewer";
import {
  AIDraftNote, BackLink, DataTable, DevBypassFlag, Empty, ErrorBox, Json, KV, Loading, RiskBadge, Section,
  SimulatedPaymentBanner, StatusBadge, useApi,
} from "@/components/common";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, Input, Textarea } from "@/components/ui/input";
import { Tabs } from "@/components/ui/tabs";

type ExtField = { id: string; field_path: string; value: string | null; confidence: number; is_missing: boolean; page_no: number | null; bbox: number[] | null; source_text: string | null; evidence_ref: string | null; evidence_verified: boolean; method: string; needs_review: boolean };
type Detail = {
  invoice: Record<string, any> & { id: string; reference: string; state: string; currency: string | null; risk_level: string; risk_flags: string[] };
  lines: Record<string, any>[];
  document: Record<string, any>;
  supplier: Record<string, any> | null;
  workflow: { state: string; waiting_on: string | null; allowed_next: string[]; terminal: boolean; last_error: string | null; deadline_at: string | null };
  extraction: { run: Record<string, any> | null; fields: ExtField[] };
  validation: { run: Record<string, any> | null; results: { id: string; check_code: string; status: string; severity: string; line_no: number | null; message: string; expected: string | null; actual: string | null; difference: string | null; calculation: string | null }[] };
  match: { run: Record<string, any> | null; lines: Record<string, any>[] };
  duplicates: Record<string, any>[];
  exceptions: InvException[];
  approvals: { requests: ApprovalRequest[]; decisions: Record<string, any>[] };
  payment: { instruction: PaymentInstruction | null; submissions: Record<string, any>[]; notice: string };
  events: { id: string; seq: number; from_state: string | null; to_state: string; trigger: string; reason: string; actor_id: string; actor_type: string; created_at: string }[];
  versions: { id: string; version_no: number; content_hash: string; reason: string; created_by: string; created_at: string }[];
  corrections: { id: string; field_path: string; previous_value: string | null; new_value: string | null; reason: string; corrected_by: string; created_at: string; resulting_version: number }[];
  explanations: { id: string; kind: string; status: string; content: any; cited_refs: string[]; rejected_refs: string[]; abstained: boolean; provider: string; model: string | null; mode: string; created_at: string }[];
  permissions: Record<string, boolean>;
};

const HEADER_ORDER = ["supplier_name", "supplier_tax_id", "supplier_identifier", "invoice_number", "invoice_date", "due_date", "payment_terms", "currency", "po_number", "billing_entity", "subtotal", "discount_total", "shipping_total", "tax_total", "grand_total"];
const OPEN = ["open", "reopened", "info_requested"];

function Conf({ f }: { f: ExtField }) {
  if (f.is_missing) return <Badge variant="secondary">missing</Badge>;
  return (
    <span className="flex items-center gap-1">
      <Badge variant={f.needs_review ? "warning" : f.confidence >= 0.85 ? "success" : "secondary"}>{pct(f.confidence)}</Badge>
      {!f.evidence_verified && <Badge variant="destructive" title="The value was not found at the cited location">unverified</Badge>}
    </span>
  );
}

export default function InvoiceDetail() {
  const { id } = useParams<{ id: string }>();
  const qc = useQueryClient();
  const { data: d, error, isLoading } = useApi<Detail>(`/api/invoices/${id}`, undefined, {
    refetchInterval: (q) => {
      const st = (q.state.data as Detail | undefined)?.invoice.state;
      return st && ["received", "scan_pending", "extracting", "extracted", "validated", "matching", "matched", "approved", "payment_instruction_prepared", "payment_submitted"].includes(st) ? 2000 : false;
    },
  });
  const [tab, setTab] = useState("fields");
  const [hl, setHl] = useState<Highlight>(null);
  const [dialog, setDialog] = useState<null | { kind: "action"; action: string; title: string } | { kind: "correct"; field: string; value: string | null }>(null);

  const fieldsByPath = useMemo(() => Object.fromEntries((d?.extraction.fields || []).map((f) => [f.field_path, f])), [d]);
  if (isLoading) return <Loading />;
  if (error || !d) return <ErrorBox error={error} />;
  const inv = d.invoice;
  const p = d.permissions;
  const openExc = d.exceptions.filter((e) => OPEN.includes(e.status));
  const drafts = d.exceptions.filter((e) => e.status === "draft");
  const reviewCount = d.extraction.fields.filter((f) => f.needs_review).length;
  const focus = (f?: ExtField | null, lbl?: string) => f?.bbox && f.page_no ? setHl({ page_no: f.page_no, bbox: f.bbox, label: lbl || f.field_path }) : setHl(null);
  const focusRef = (ref: string, lbl: string) => {
    const f = d.extraction.fields.find((x) => x.evidence_ref === ref);
    if (f) focus(f, lbl);
  };
  const canRequest = p["approval.request"] && ["matched", "approval_expired"].includes(inv.state);
  const pay = d.payment.instruction;

  return (
    <div className="-m-5 flex h-[calc(100vh-49px)] flex-col">
      <div className="border-b bg-card px-5 py-3">
        <BackLink href="/invoices">Invoices</BackLink>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-lg font-semibold">{inv.reference}</h1>
            <StatusBadge value={inv.state} />
            <RiskBadge value={inv.risk_level} />
            <StatusBadge value={inv.duplicate_status} />
            <StatusBadge value={inv.match_status} />
            {inv.is_demo && <Badge variant="warning">demo</Badge>}
            <span className="text-sm text-muted-foreground">{inv.supplier_name || "Unknown supplier"} · {inv.invoice_number || "no number"} · <b className="text-foreground tabular">{money(inv.grand_total, inv.currency)}</b> · v{inv.current_version}</span>
          </div>
          <div className="flex flex-wrap gap-2">
            {canRequest && <Button size="sm" onClick={() => setDialog({ kind: "action", action: "request-approval", title: "Request approval" })}>Request approval</Button>}
            {p["ai.invoke"] && <Button size="sm" variant="outline" onClick={() => setTab("ai")}><Bot className="h-3.5 w-3.5" /> Investigate</Button>}
            {p["invoice.reprocess"] && !d.workflow.terminal && <>
              <Button size="sm" variant="outline" onClick={() => setDialog({ kind: "action", action: "recheck", title: "Re-run deterministic checks" })}><RefreshCw className="h-3.5 w-3.5" /> Recheck</Button>
              <Button size="sm" variant="outline" onClick={() => setDialog({ kind: "action", action: "reextract", title: "Re-extract from the document" })}>Re-extract</Button>
              <Button size="sm" variant="outline" onClick={() => setDialog({ kind: "action", action: "rescan", title: "Re-run malware scan" })}>Re-scan</Button>
            </>}
            {p["invoice.cancel"] && !d.workflow.terminal && !pay && <Button size="sm" variant="destructive" onClick={() => setDialog({ kind: "action", action: "cancel", title: "Cancel invoice" })}>Cancel</Button>}
          </div>
        </div>
        <div className="mt-2 flex flex-wrap gap-2">
          <DevBypassFlag flags={inv.risk_flags} />
          {inv.risk_flags.includes("SUSPICIOUS_INSTRUCTIONS_IN_DOCUMENT") && (
            <div className="flex items-center gap-2 rounded-md border border-destructive/40 bg-destructive/5 px-3 py-1.5 text-xs text-destructive"><AlertTriangle className="h-3.5 w-3.5" /> The document contains text addressed to an automated system. It was treated as data and ignored.</div>
          )}
          {openExc.some((e) => e.blocking) && <div className="rounded-md border border-warning/60 bg-warning/10 px-3 py-1.5 text-xs">{openExc.filter((e) => e.blocking).length} blocking exception(s) must be resolved by a person before approval.</div>}
          {d.workflow.last_error && <div className="rounded-md border border-destructive/40 px-3 py-1.5 text-xs text-destructive">Last error: {d.workflow.last_error}</div>}
        </div>
      </div>

      <div className="grid min-h-0 flex-1 grid-cols-1 lg:grid-cols-2">
        <div className="min-h-[50vh] border-r bg-card lg:min-h-0">
          <DocumentViewer invoiceId={inv.id} highlight={hl} filename={d.document?.original_filename} scanStatus={d.document?.scan_status} />
        </div>
        <div className="min-h-0 overflow-y-auto">
          <div className="sticky top-0 z-[1] bg-background px-4 pt-2">
            <Tabs value={tab} onChange={setTab} tabs={[
              { key: "fields", label: <>Fields {reviewCount > 0 && <Badge variant="warning">{reviewCount}</Badge>}</> },
              { key: "lines", label: `Lines (${d.lines.length})` },
              { key: "checks", label: "Checks" },
              { key: "match", label: "PO / receipt match" },
              { key: "exceptions", label: <>Exceptions {openExc.length > 0 && <Badge variant="destructive">{openExc.length}</Badge>}{drafts.length > 0 && <Badge variant="secondary">{drafts.length} draft</Badge>}</> },
              { key: "duplicates", label: "Duplicates" },
              { key: "approval", label: "Approval" },
              { key: "payment", label: "Payment" },
              { key: "ai", label: "AI" },
              { key: "history", label: "History" },
              { key: "document", label: "Document" },
            ]} />
          </div>
          <div className="space-y-4 p-4">
            {tab === "fields" && (
              <Section title="Header fields" actions={<span className="text-xs text-muted-foreground">Click a row to highlight its evidence in the document</span>}>
                <table className="w-full text-sm">
                  <tbody className="divide-y">
                    {HEADER_ORDER.map((k) => {
                      const f = fieldsByPath[`header.${k}`];
                      const current = inv[k] ?? null;
                      const corrected = f && (f.value ?? null) !== (current === null ? null : String(current)) && !["subtotal", "tax_total", "grand_total", "discount_total", "shipping_total"].includes(k);
                      return (
                        <tr key={k} className={`cursor-pointer hover:bg-muted/40 ${f?.needs_review ? "bg-warning/5" : ""}`} onClick={() => focus(f, label(k))}>
                          <td className="w-40 px-3 py-2 text-muted-foreground">{label(k)}</td>
                          <td className="px-3 py-2">
                            <div className="font-medium tabular">{["subtotal", "tax_total", "grand_total", "discount_total", "shipping_total"].includes(k) ? money(current) : (current ?? "—")}</div>
                            {f?.source_text && <div className="text-[11px] text-muted-foreground">source: “{f.source_text}”{f.page_no ? ` · p${f.page_no}` : ""}</div>}
                            {corrected && <div className="text-[11px] text-primary">corrected (extracted “{f.value ?? "—"}”)</div>}
                          </td>
                          <td className="px-3 py-2">{f ? <Conf f={f} /> : <Badge variant="secondary">n/a</Badge>}</td>
                          <td className="px-3 py-2 text-right">
                            {p["invoice.correct"] && !d.workflow.terminal && (
                              <Button size="sm" variant="ghost" onClick={(e) => { e.stopPropagation(); setDialog({ kind: "correct", field: `header.${k}`, value: current === null ? "" : String(current) }); }}>
                                <Pencil className="h-3.5 w-3.5" /> {f?.needs_review ? "Review" : "Edit"}
                              </Button>
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
                {d.extraction.run && (
                  <div className="border-t px-3 py-2 text-xs text-muted-foreground">
                    Extracted by <b>{d.extraction.run.mode === "demo_deterministic" ? "DEMO deterministic rules (not a model)" : `${d.extraction.run.provider} · ${d.extraction.run.model}`}</b> from {(d.extraction.run.text_methods || []).join(", ")}; every value is checked against the document text at its cited location.
                  </div>
                )}
              </Section>
            )}

            {tab === "lines" && (
              <Section title="Invoice lines">
                <DataTable rows={d.lines} rowKey={(l) => l.id} onRow={(l) => focus(fieldsByPath[`lines[${l.line_no - 1}].line_total`], `line ${l.line_no}`)}
                  cols={[
                    { key: "n", header: "#", cell: (l) => l.line_no },
                    { key: "sku", header: "SKU", cell: (l) => l.sku || "—" },
                    { key: "d", header: "Description", cell: (l) => l.description },
                    { key: "q", header: "Qty", className: "text-right tabular", cell: (l) => `${qty(l.quantity)} ${l.unit || ""}` },
                    { key: "p", header: "Unit price", className: "text-right tabular", cell: (l) => money(l.unit_price) },
                    { key: "t", header: "Tax %", className: "text-right tabular", cell: (l) => qty(l.tax_rate) },
                    { key: "lt", header: "Line total", className: "text-right tabular", cell: (l) => money(l.line_total) },
                    { key: "po", header: "PO line", cell: (l) => l.po_line_ref || "—" },
                    { key: "e", header: "", cell: (l) => p["invoice.correct"] && !d.workflow.terminal && (
                      <Button size="sm" variant="ghost" onClick={(e) => { e.stopPropagation(); setDialog({ kind: "correct", field: `lines[${l.line_no - 1}].unit_price`, value: l.unit_price }); }}><Pencil className="h-3.5 w-3.5" /></Button>
                    ) },
                  ]} />
              </Section>
            )}

            {tab === "checks" && (
              <Section title={<>Deterministic validation {d.validation.run && <StatusBadge value={d.validation.run.passed ? "pass" : "fail"} />}</>}>
                {d.validation.run && <p className="border-b px-3 py-2 text-xs text-muted-foreground">Decimal arithmetic, {d.validation.run.rounding_policy?.mode} rounding, {d.validation.run.rounding_policy?.currency} {d.validation.run.rounding_policy?.decimals} decimals. {d.validation.run.tax_policy?.disclaimer}</p>}
                <DataTable rows={d.validation.results} rowKey={(r) => r.id} empty="Validation has not run yet."
                  cols={[
                    { key: "s", header: "Result", cell: (r) => <StatusBadge value={r.status} /> },
                    { key: "c", header: "Check", cell: (r) => <code className="text-xs">{r.check_code}{r.line_no ? ` (line ${r.line_no})` : ""}</code> },
                    { key: "m", header: "Message", cell: (r) => <>{r.message}{r.calculation && <div className="text-[11px] text-muted-foreground">{r.calculation}</div>}</> },
                    { key: "e", header: "Expected", className: "tabular", cell: (r) => r.expected ?? "—" },
                    { key: "a", header: "Actual", className: "tabular", cell: (r) => r.actual ?? "—" },
                    { key: "d", header: "Difference", className: "tabular", cell: (r) => r.difference ?? "—" },
                  ]} />
              </Section>
            )}

            {tab === "match" && (
              <Section title={<>Three-way match {d.match.run && <StatusBadge value={d.match.run.status} />}</>}>
                {d.match.run ? <>
                  <div className="border-b px-3 py-2 text-xs text-muted-foreground">{d.match.run.explanation}. Tolerances: price ±{d.match.run.tolerance_policy?.price_tolerance_pct}% / {d.match.run.tolerance_policy?.price_tolerance_abs}, qty ±{d.match.run.tolerance_policy?.qty_tolerance_pct}%. Subtotal {money(d.match.run.totals?.invoice_subtotal)} vs expected {money(d.match.run.totals?.expected_subtotal)} (difference {money(d.match.run.totals?.difference)}).</div>
                  <DataTable rows={d.match.lines} rowKey={(l) => l.id}
                    cols={[
                      { key: "n", header: "Inv. line", cell: (l) => l.invoice_line_no },
                      { key: "po", header: "PO line", cell: (l) => l.po_line_no ?? "—" },
                      { key: "s", header: "Status", cell: (l) => <StatusBadge value={l.status} /> },
                      { key: "q", header: "Ordered / received / invoiced", className: "tabular", cell: (l) => `${qty(l.ordered_qty)} / ${qty(l.received_qty)} / ${qty(l.invoice_qty)}` },
                      { key: "pr", header: "PO price → invoice", className: "tabular", cell: (l) => `${money(l.expected_price)} → ${money(l.actual_price)}` },
                      { key: "v", header: "Variance", className: "tabular", cell: (l) => l.price_variance && l.price_variance !== "0.0000" ? `${money(l.price_variance)} (${qty(l.price_variance_pct)}%)` : "—" },
                      { key: "r", header: "Receipt", cell: (l) => <StatusBadge value={l.receipt_status} /> },
                    ]} />
                </> : <Empty>Matching has not run yet.</Empty>}
              </Section>
            )}

            {tab === "exceptions" && (
              <Section title="Exceptions" actions={<Link href={`/exceptions?invoice_id=${inv.id}`} className="text-xs text-primary">Open in work queue →</Link>}>
                {d.exceptions.length ? (
                  <ul className="divide-y">
                    {d.exceptions.map((e) => (
                      <li key={e.id} className="space-y-1 px-3 py-3 text-sm">
                        <div className="flex flex-wrap items-center gap-2">
                          <StatusBadge value={e.status} /><StatusBadge value={e.severity} />
                          {e.blocking ? <Badge variant="destructive">blocking</Badge> : <Badge variant="secondary">non-blocking</Badge>}
                          <Link href={`/exceptions/${e.id}`} className="font-medium hover:underline">{e.title}</Link>
                          <span className="text-xs text-muted-foreground">{e.source}{e.invoice_line_no ? ` · line ${e.invoice_line_no}` : ""}</span>
                        </div>
                        <p>{e.description}</p>
                        <p className="text-xs text-muted-foreground">Next step: {e.recommended_action}</p>
                        <div className="flex flex-wrap gap-1">
                          {(e.evidence || []).map((ev: Evidence) => (
                            <button key={ev.ref} className="rounded border px-1.5 py-0.5 text-[11px] hover:bg-muted" onClick={() => focusRef(ev.ref, ev.label)} title={ev.ref}>{ev.label}: {ev.value}</button>
                          ))}
                        </div>
                        {e.resolution_note && <p className="text-xs"><CheckCircle2 className="mr-1 inline h-3 w-3" />{e.resolution_note}</p>}
                      </li>
                    ))}
                  </ul>
                ) : <Empty>No exceptions.</Empty>}
              </Section>
            )}

            {tab === "duplicates" && (
              <Section title="Duplicate analysis" actions={<Link href="/duplicates" className="text-xs text-primary">Duplicate review →</Link>}>
                <p className="border-b px-3 py-2 text-xs text-muted-foreground">Scored from deterministic signals (identical file, business key, amount/date proximity). A person makes the final decision; similar amounts or dates alone never reject an invoice.</p>
                <DataTable rows={d.duplicates} rowKey={(r) => r.id} empty="No duplicate candidates."
                  cols={[
                    { key: "c", header: "Candidate", cell: (r) => <Link className="text-primary" href={`/invoices/${r.candidate_invoice_id}`}>{r.candidate?.reference || short(r.candidate_invoice_id)}</Link> },
                    { key: "cl", header: "Classification", cell: (r) => <StatusBadge value={r.classification} /> },
                    { key: "s", header: "Score", className: "tabular", cell: (r) => r.score?.toFixed?.(2) ?? r.score },
                    { key: "sig", header: "Signals", cell: (r) => (r.signals || []).map((s: any) => <div key={s.signal} className="text-xs">{s.signal}: {s.detail}</div>) },
                    { key: "rv", header: "Review", cell: (r) => <StatusBadge value={r.review_status} /> },
                  ]} />
              </Section>
            )}

            {tab === "approval" && (
              <Section title="Approval requests">
                <DataTable rows={d.approvals.requests} rowKey={(r) => r.id} empty="No approval has been requested yet. Approval can be requested once the invoice is matched with no blocking exceptions."
                  cols={[
                    { key: "s", header: "Status", cell: (r) => <Link href={`/approvals/${r.id}`}><StatusBadge value={r.status} /></Link> },
                    { key: "v", header: "Version", cell: (r) => `v${r.invoice_version}` },
                    { key: "pol", header: "Policy", cell: (r) => `${r.policy_snapshot?.name} · ${r.required_approvals} approver(s)` },
                    { key: "a", header: "Amount", className: "tabular", cell: (r) => money(r.amount, r.currency) },
                    { key: "by", header: "Requested by", cell: (r) => `${r.requested_by_type}` },
                    { key: "e", header: "Expires", cell: (r) => dt(r.expires_at) },
                    { key: "i", header: "Invalidated", cell: (r) => r.invalidated_reason || "—" },
                  ]} />
                {d.approvals.decisions.length > 0 && (
                  <div className="border-t">
                    <DataTable rows={d.approvals.decisions} rowKey={(r) => r.id}
                      cols={[
                        { key: "d", header: "Decision", cell: (r) => <StatusBadge value={r.decision} /> },
                        { key: "who", header: "Approver", cell: (r) => short(r.approver_id) },
                        { key: "c", header: "Comment", cell: (r) => r.comment || "—" },
                        { key: "rc", header: "Reason", cell: (r) => r.reason_code || "—" },
                        { key: "t", header: "When", cell: (r) => dt(r.created_at) },
                      ]} />
                  </div>
                )}
              </Section>
            )}

            {tab === "payment" && (
              <>
                <SimulatedPaymentBanner />
                {pay ? (
                  <Section title={<>Payment instruction {pay.reference} <StatusBadge value={pay.status} /></>} actions={<Link className="text-xs text-primary" href={`/payments/${pay.id}`}>Details →</Link>}>
                    <div className="p-4"><KV rows={[
                      ["Amount", <b className="tabular">{money(pay.amount, pay.currency)}</b>], ["Beneficiary ref", pay.beneficiary_ref],
                      ["Simulator reference", pay.external_ref], ["Approved version", `v${pay.invoice_version}`], ["Attempts", pay.attempts],
                    ]} /></div>
                  </Section>
                ) : <Empty>No payment instruction. One is prepared only after the required human approvals.</Empty>}
              </>
            )}

            {tab === "ai" && <AIPanel invoiceId={inv.id} explanations={d.explanations} canInvoke={!!p["ai.invoke"]} onCite={focusRef} />}

            {tab === "history" && (
              <>
                <Section title="Workflow history (append-only)">
                  <DataTable rows={d.events} rowKey={(e) => e.id}
                    cols={[
                      { key: "s", header: "#", cell: (e) => e.seq },
                      { key: "t", header: "Transition", cell: (e) => <span>{e.from_state ? label(e.from_state) : "—"} → <b>{label(e.to_state)}</b></span> },
                      { key: "tr", header: "Trigger", cell: (e) => <code className="text-xs">{e.trigger}</code> },
                      { key: "r", header: "Reason", cell: (e) => e.reason || "—" },
                      { key: "a", header: "Actor", cell: (e) => `${e.actor_type}: ${e.actor_id.length > 30 ? short(e.actor_id) : e.actor_id}` },
                      { key: "w", header: "When", cell: (e) => dt(e.created_at) },
                    ]} />
                </Section>
                <Section title="Versions">
                  <DataTable rows={d.versions} rowKey={(v) => v.id}
                    cols={[
                      { key: "v", header: "Version", cell: (v) => `v${v.version_no}` },
                      { key: "r", header: "Reason", cell: (v) => v.reason },
                      { key: "h", header: "Content hash", cell: (v) => <code className="text-xs">{v.content_hash.slice(0, 16)}…</code> },
                      { key: "b", header: "By", cell: (v) => v.created_by.length > 30 ? short(v.created_by) : v.created_by },
                      { key: "w", header: "When", cell: (v) => dt(v.created_at) },
                    ]} />
                </Section>
                <Section title="Corrections">
                  <DataTable rows={d.corrections} rowKey={(c) => c.id} empty="No manual corrections."
                    cols={[
                      { key: "f", header: "Field", cell: (c) => <code className="text-xs">{c.field_path}</code> },
                      { key: "p", header: "Before", cell: (c) => c.previous_value ?? "—" },
                      { key: "n", header: "After", cell: (c) => c.new_value ?? "—" },
                      { key: "r", header: "Reason", cell: (c) => c.reason },
                      { key: "v", header: "→ version", cell: (c) => `v${c.resulting_version}` },
                      { key: "w", header: "When", cell: (c) => dt(c.created_at) },
                    ]} />
                </Section>
              </>
            )}

            {tab === "document" && (
              <Section title="Document intake record">
                <div className="p-4"><KV rows={[
                  ["Original filename", d.document.original_filename], ["Detected type", `${d.document.detected_mime} (declared ${d.document.declared_mime || "—"})`],
                  ["Size", `${d.document.size_bytes} bytes`], ["SHA-256", <code className="break-all text-xs">{d.document.sha256}</code>],
                  ["Channel", `${d.document.channel}${d.document.channel_ref ? ` · ${d.document.channel_ref}` : ""}`], ["Uploaded by", d.document.uploaded_by_label],
                  ["Malware scan", <span className="flex items-center gap-2"><StatusBadge value={d.document.scan_status} /> {d.document.scan_engine} — {d.document.scan_detail}</span>],
                  ["Identical file seen before", d.document.duplicate_of_document_id ? "yes" : "no"], ["Received", dt(d.document.received_at)],
                ]} /></div>
                {d.supplier && <div className="border-t p-4"><h4 className="mb-2 text-xs font-semibold">Matched supplier</h4><KV rows={[
                  ["Supplier", <Link className="text-primary" href={`/suppliers/${d.supplier.id}`}>{d.supplier.name} ({d.supplier.code})</Link>],
                  ["Verification", <StatusBadge value={d.supplier.verification_status} />], ["Status", d.supplier.is_blocked ? <Badge variant="destructive">blocked</Badge> : <StatusBadge value={d.supplier.status} />],
                  ["Allowed currencies", (d.supplier.allowed_currencies || []).join(", ")],
                ]} /></div>}
              </Section>
            )}
          </div>
        </div>
      </div>

      {dialog?.kind === "action" && <ActionDialog invoiceId={inv.id} action={dialog.action} title={dialog.title} onClose={() => setDialog(null)} onDone={() => { setDialog(null); void qc.invalidateQueries(); }} />}
      {dialog?.kind === "correct" && <CorrectDialog invoiceId={inv.id} field={dialog.field} initial={dialog.value} extracted={fieldsByPath[dialog.field]} onClose={() => setDialog(null)} onDone={() => { setDialog(null); void qc.invalidateQueries(); }} />}
    </div>
  );
}

function ActionDialog({ invoiceId, action, title, onClose, onDone }: { invoiceId: string; action: string; title: string; onClose: () => void; onDone: () => void }) {
  const [text, setText] = useState("");
  const [err, setErr] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const isReq = action === "request-approval";
  async function go() {
    setBusy(true); setErr(null);
    try {
      await api(`/api/invoices/${invoiceId}/${action}`, { method: "POST", body: isReq ? { note: text } : { reason: text } });
      onDone();
    } catch (e) { setErr(e); } finally { setBusy(false); }
  }
  return (
    <Dialog open onClose={onClose} title={title}>
      <div className="space-y-3">
        {isReq ? <p className="text-sm text-muted-foreground">Routes the invoice to approvers under the matching policy. Requesting approval never approves anything; you cannot approve an invoice you uploaded or requested.</p>
          : action === "cancel" ? <p className="text-sm text-destructive">Cancelling is final and is recorded in the audit trail.</p>
          : <p className="text-sm text-muted-foreground">Any open approval for this invoice is invalidated and must be requested again after processing.</p>}
        <Field label={isReq ? "Note to approvers (optional)" : "Reason (required, audited)"}><Textarea value={text} onChange={(e) => setText(e.target.value)} /></Field>
        <ErrorBox error={err} />
        <div className="flex justify-end gap-2"><Button variant="ghost" onClick={onClose}>Close</Button><Button variant={action === "cancel" ? "destructive" : "default"} disabled={busy || (!isReq && text.trim().length < 3)} onClick={go}>{busy ? "Working…" : "Confirm"}</Button></div>
      </div>
    </Dialog>
  );
}

function CorrectDialog({ invoiceId, field, initial, extracted, onClose, onDone }: { invoiceId: string; field: string; initial: string | null; extracted?: ExtField; onClose: () => void; onDone: () => void }) {
  const [value, setValue] = useState(initial ?? "");
  const [reason, setReason] = useState(extracted?.needs_review ? "Verified against the source document" : "");
  const [err, setErr] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  async function go() {
    setBusy(true); setErr(null);
    try {
      await api(`/api/invoices/${invoiceId}/corrections`, { method: "POST", body: { corrections: [{ field_path: field, value: value === "" ? null : value }], reason, recheck: true } });
      onDone();
    } catch (e) { setErr(e); } finally { setBusy(false); }
  }
  return (
    <Dialog open onClose={onClose} title={`Correct ${field}`}>
      <div className="space-y-3">
        {extracted && <p className="text-xs text-muted-foreground">Extracted “{extracted.value ?? "—"}” at {pct(extracted.confidence)} confidence{extracted.source_text ? `, source text “${extracted.source_text}”` : ""}. Saving an unchanged value confirms it.</p>}
        <Field label="Value" hint={/date/.test(field) ? "YYYY-MM-DD" : /total|price|quantity|rate/.test(field) ? "Decimal, e.g. 1234.50" : undefined}><Input value={value} onChange={(e) => setValue(e.target.value)} /></Field>
        <Field label="Reason (required, audited)"><Textarea value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
        <p className="text-xs text-muted-foreground">A correction creates a new invoice version, invalidates any approval of an older version and re-runs all deterministic checks.</p>
        <ErrorBox error={err} />
        <div className="flex justify-end gap-2"><Button variant="ghost" onClick={onClose}>Close</Button><Button disabled={busy || reason.trim().length < 3} onClick={go}>{busy ? "Saving…" : "Save correction"}</Button></div>
      </div>
    </Dialog>
  );
}

function Cites({ refs, onCite }: { refs: string[]; onCite: (r: string, l: string) => void }) {
  if (!refs?.length) return null;
  return <span className="ml-1 inline-flex flex-wrap gap-1">{refs.map((r) => <button key={r} onClick={() => onCite(r, r)} className="rounded bg-muted px-1 text-[10px] text-muted-foreground hover:bg-primary/10" title={r}>{r.split(":").slice(0, 2).join(":")}</button>)}</span>;
}

function AIPanel({ invoiceId, explanations, canInvoke, onCite }: { invoiceId: string; explanations: Detail["explanations"]; canInvoke: boolean; onCite: (r: string, l: string) => void }) {
  const qc = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<unknown>(null);
  const [allowDrafts, setAllowDrafts] = useState(false);
  async function run() {
    setBusy(true); setErr(null);
    try { await api(`/api/invoices/${invoiceId}/investigate`, { method: "POST", body: { allow_drafts: allowDrafts } }); void qc.invalidateQueries(); }
    catch (e) { setErr(e); } finally { setBusy(false); }
  }
  const latest = explanations[0];
  const c = latest?.content;
  return (
    <>
      <Section title="AI investigation" actions={canInvoke && (
        <div className="flex items-center gap-2 text-xs">
          <label className="flex items-center gap-1"><input type="checkbox" checked={allowDrafts} onChange={(e) => setAllowDrafts(e.target.checked)} /> may draft an exception</label>
          <Button size="sm" disabled={busy} onClick={run}><Bot className="h-3.5 w-3.5" /> {busy ? "Investigating…" : "Run investigation"}</Button>
        </div>
      )}>
        <div className="space-y-3 p-4 text-sm">
          <AIDraftNote mode={latest?.mode} />
          <ErrorBox error={err} />
          {!latest && <p className="text-muted-foreground">No investigation yet. The agent reads the invoice, PO and receipts through the same bounded tools as the MCP server and writes an evidence-cited draft explanation.</p>}
          {c && <>
            <div className="text-xs text-muted-foreground">{latest.mode === "demo_deterministic" ? "DEMO template" : `${latest.provider} · ${latest.model}`} · {dt(latest.created_at)}{latest.rejected_refs?.length ? ` · ${latest.rejected_refs.length} uncited/unknown reference(s) removed` : ""}{latest.abstained ? " · abstained" : ""}</div>
            <p className="font-medium">{c.summary}</p>
            {[["Observed facts", c.observed_facts], ["Deterministic results", c.deterministic_results], ["Hypotheses (unconfirmed)", c.hypotheses]].map(([t, items]: any) => items?.length ? (
              <div key={t}><h4 className="mb-1 text-xs font-semibold uppercase text-muted-foreground">{t}</h4>
                <ul className="list-disc space-y-1 pl-5">{items.map((x: any, i: number) => <li key={i}>{x.statement}{x.likelihood && <Badge variant="secondary" className="ml-1">{x.likelihood}</Badge>}<Cites refs={x.evidence_refs} onCite={onCite} /></li>)}</ul></div>
            ) : null)}
            {c.recommended_checks?.length > 0 && <div><h4 className="mb-1 text-xs font-semibold uppercase text-muted-foreground">Recommended checks</h4><ul className="list-disc pl-5">{c.recommended_checks.map((x: string, i: number) => <li key={i}>{x}</li>)}</ul></div>}
            {c.missing_information?.length > 0 && <div><h4 className="mb-1 text-xs font-semibold uppercase text-muted-foreground">Missing information</h4><ul className="list-disc pl-5">{c.missing_information.map((x: string, i: number) => <li key={i}>{x}</li>)}</ul></div>}
            {c.suggested_exception && <div className="rounded border p-2 text-xs">Suggested exception (draft only, a person must confirm): <b>{c.suggested_exception.category}</b> — {c.suggested_exception.description}</div>}
          </>}
        </div>
      </Section>
      {explanations.length > 1 && (
        <Section title="Earlier explanations">
          <DataTable rows={explanations.slice(1)} rowKey={(e) => e.id} cols={[
            { key: "k", header: "Kind", cell: (e) => e.kind }, { key: "m", header: "Mode", cell: (e) => e.mode },
            { key: "s", header: "Summary", cell: (e) => e.content?.summary }, { key: "w", header: "When", cell: (e) => dt(e.created_at) },
          ]} />
        </Section>
      )}
      <Section title="Raw latest explanation"><div className="p-3">{latest ? <Json value={latest.content} /> : <Empty>—</Empty>}</div></Section>
    </>
  );
}
