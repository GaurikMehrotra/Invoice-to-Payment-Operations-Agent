"use client";

import Link from "next/link";
import * as React from "react";
import { useMutation, useQuery, useQueryClient, type UseQueryOptions } from "@tanstack/react-query";
import { AlertTriangle, Banknote, Bot, ChevronLeft, ChevronRight, Loader2, ShieldAlert } from "lucide-react";
import { api, errorMessage, type Paged } from "@/lib/api";
import { label } from "@/lib/format";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Table, TBody, TD, TH, THead, TR } from "@/components/ui/table";

// --- data hooks ---------------------------------------------------------------------------------------------------

export function useApi<T>(path: string | null, query?: Record<string, unknown>, opts?: Partial<UseQueryOptions<T>>) {
  return useQuery<T>({
    queryKey: [path, query],
    queryFn: () => api<T>(path as string, { query }),
    enabled: !!path,
    ...opts,
  });
}

/** POST/PUT/DELETE helper: invalidates all queries on success so every screen shows server truth. */
export function useAction<TBody = unknown, TRes = unknown>(method: string, path: string | ((b: TBody) => string)) {
  const qc = useQueryClient();
  return useMutation<TRes, Error, TBody>({
    mutationFn: (body: TBody) => api<TRes>(typeof path === "function" ? path(body) : path, { method, body }),
    onSuccess: () => qc.invalidateQueries(),
  });
}

export function usePager(limit = 25) {
  const [offset, setOffset] = React.useState(0);
  return { limit, offset, setOffset, reset: () => setOffset(0) };
}

// --- layout bits --------------------------------------------------------------------------------------------------

export function PageHeader({ title, description, actions }: { title: string; description?: string; actions?: React.ReactNode }) {
  return (
    <div className="mb-5 flex flex-wrap items-start justify-between gap-3">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">{title}</h1>
        {description && <p className="mt-0.5 max-w-3xl text-sm text-muted-foreground">{description}</p>}
      </div>
      {actions && <div className="flex flex-wrap gap-2">{actions}</div>}
    </div>
  );
}

export function BackLink({ href, children }: { href: string; children: React.ReactNode }) {
  return (
    <Link href={href} className="mb-2 inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground">
      <ChevronLeft className="h-3 w-3" /> {children}
    </Link>
  );
}

export function Loading({ text = "Loading…" }: { text?: string }) {
  return <div className="flex items-center gap-2 p-6 text-sm text-muted-foreground"><Loader2 className="h-4 w-4 animate-spin" /> {text}</div>;
}

export function ErrorBox({ error }: { error: unknown }) {
  if (!error) return null;
  return (
    <div role="alert" className="flex items-start gap-2 rounded-md border border-destructive/30 bg-destructive/5 p-3 text-sm text-destructive">
      <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" /> <span>{errorMessage(error)}</span>
    </div>
  );
}

export function Empty({ children }: { children: React.ReactNode }) {
  return <div className="p-6 text-center text-sm text-muted-foreground">{children}</div>;
}

export function Section({ title, actions, children, className }: { title: React.ReactNode; actions?: React.ReactNode; children: React.ReactNode; className?: string }) {
  return (
    <Card className={className}>
      <CardHeader className="flex-row items-center justify-between">
        <CardTitle>{title}</CardTitle>
        {actions}
      </CardHeader>
      <CardContent className="p-0">{children}</CardContent>
    </Card>
  );
}

export function KV({ rows, className }: { rows: [React.ReactNode, React.ReactNode][]; className?: string }) {
  return (
    <dl className={`grid grid-cols-[minmax(8rem,auto)_1fr] gap-x-4 gap-y-1.5 text-sm ${className || ""}`}>
      {rows.map(([k, v], i) => (
        <React.Fragment key={i}>
          <dt className="text-muted-foreground">{k}</dt>
          <dd className="min-w-0 break-words">{v ?? "—"}</dd>
        </React.Fragment>
      ))}
    </dl>
  );
}

export function Stat({ label: l, value, hint, tone }: { label: string; value: React.ReactNode; hint?: string; tone?: "warn" | "bad" | "good" }) {
  const color = tone === "bad" ? "text-destructive" : tone === "warn" ? "text-[oklch(0.5_0.12_70)]" : tone === "good" ? "text-[oklch(0.45_0.11_155)]" : "";
  return (
    <Card>
      <CardContent className="p-4">
        <div className="text-xs text-muted-foreground">{l}</div>
        <div className={`mt-1 text-2xl font-semibold tabular ${color}`}>{value}</div>
        {hint && <div className="mt-0.5 text-[11px] text-muted-foreground">{hint}</div>}
      </CardContent>
    </Card>
  );
}

export function Json({ value }: { value: unknown }) {
  return <pre className="max-h-96 overflow-auto rounded-md bg-muted p-3 text-[11px] leading-relaxed">{JSON.stringify(value, null, 2)}</pre>;
}

// --- status badges ------------------------------------------------------------------------------------------------

const GOOD = new Set(["completed", "approved", "matched", "verified", "succeeded", "ok", "pass", "clean", "not_duplicate", "resolved", "acknowledged", "active", "fully_received", "valid", "posted", "dismissed"]);
const BAD = new Set(["rejected", "failed", "infected", "scan_blocked", "blocked", "fail", "mismatch", "confirmed_duplicate", "extraction_failed", "validation_failed", "payment_failed", "denied", "error", "dead", "critical", "high", "invalidated", "dead_letter"]);
const WARN = new Set(["exception_hold", "pending_approval", "pending", "warn", "potential_duplicate", "needs_review", "open", "reopened", "info_requested", "medium", "on_hold", "unverified", "partial", "partially_received", "approval_expired", "unavailable", "rate_limited", "timeout", "invalid", "changes_requested", "expired", "draft"]);

export function StatusBadge({ value, className }: { value: string | null | undefined; className?: string }) {
  if (!value) return <Badge variant="secondary">—</Badge>;
  const v = GOOD.has(value) ? "success" : BAD.has(value) ? "destructive" : WARN.has(value) ? "warning" : "secondary";
  return <Badge variant={v} className={className}>{label(value)}</Badge>;
}

export function RiskBadge({ value }: { value: string }) {
  const v = value === "high" ? "destructive" : value === "medium" ? "warning" : value === "low" ? "success" : "secondary";
  return <Badge variant={v}>risk: {value}</Badge>;
}

// --- safety banners -----------------------------------------------------------------------------------------------

export function SimulatedPaymentBanner() {
  return (
    <div role="note" className="mb-4 flex items-center gap-2 rounded-md border-2 border-dashed border-warning bg-warning/10 px-3 py-2 text-sm font-semibold text-[oklch(0.42_0.1_70)]">
      <Banknote className="h-4 w-4" /> SIMULATED PAYMENT — NO MONEY TRANSFERRED
      <span className="font-normal text-xs">Payment instructions go to an internal simulator. No bank, card or payment rail is connected.</span>
    </div>
  );
}

export function AIDraftNote({ mode }: { mode?: string }) {
  const demo = mode === "demo_deterministic";
  return (
    <div className="flex items-start gap-2 rounded-md border bg-muted/50 px-3 py-2 text-xs text-muted-foreground">
      <Bot className="mt-0.5 h-3.5 w-3.5 shrink-0" />
      <span>
        {demo ? <b className="text-foreground">DEMO MODE — deterministic rules, not a model response. </b> : <b className="text-foreground">AI-generated draft. </b>}
        It cannot approve, pay, or close exceptions. A person must verify every cited fact before acting.
      </span>
    </div>
  );
}

export function DevBypassFlag({ flags }: { flags: string[] }) {
  if (!flags?.includes("NOT_MALWARE_SCANNED_DEV_BYPASS")) return null;
  return (
    <div role="note" className="flex items-center gap-2 rounded-md border border-warning/60 bg-warning/10 px-3 py-1.5 text-xs">
      <ShieldAlert className="h-3.5 w-3.5" /> Not malware-scanned: no scanner configured (development bypass, not production-safe).
    </div>
  );
}

// --- generic table ------------------------------------------------------------------------------------------------

export type Col<T> = { key: string; header: React.ReactNode; cell: (r: T) => React.ReactNode; className?: string };

export function DataTable<T>({ rows, cols, rowKey, onRow, empty = "Nothing here yet." }: {
  rows: T[] | undefined; cols: Col<T>[]; rowKey: (r: T) => string; onRow?: (r: T) => void; empty?: React.ReactNode;
}) {
  if (!rows) return <Loading />;
  if (!rows.length) return <Empty>{empty}</Empty>;
  return (
    <Table>
      <THead><tr>{cols.map((c) => <TH key={c.key} className={c.className}>{c.header}</TH>)}</tr></THead>
      <TBody>
        {rows.map((r) => (
          <TR key={rowKey(r)} onClick={onRow ? () => onRow(r) : undefined} className={onRow ? "cursor-pointer" : ""}>
            {cols.map((c) => <TD key={c.key} className={c.className}>{c.cell(r)}</TD>)}
          </TR>
        ))}
      </TBody>
    </Table>
  );
}

export function Pager({ data, pager }: { data?: Paged<unknown>; pager: ReturnType<typeof usePager> }) {
  if (!data || data.total <= pager.limit) return null;
  const from = pager.offset + 1;
  const to = Math.min(pager.offset + pager.limit, data.total);
  return (
    <div className="flex items-center justify-end gap-2 border-t px-3 py-2 text-xs text-muted-foreground">
      {from}–{to} of {data.total}
      <Button variant="outline" size="icon" aria-label="Previous page" disabled={pager.offset === 0} onClick={() => pager.setOffset(Math.max(0, pager.offset - pager.limit))}><ChevronLeft className="h-4 w-4" /></Button>
      <Button variant="outline" size="icon" aria-label="Next page" disabled={to >= data.total} onClick={() => pager.setOffset(pager.offset + pager.limit)}><ChevronRight className="h-4 w-4" /></Button>
    </div>
  );
}
