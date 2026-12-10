"use client";

import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { api, type Paged } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { dt } from "@/lib/format";
import { DataTable, ErrorBox, Json, PageHeader, Section, StatusBadge, useAction, useApi } from "@/components/common";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, Input, Select } from "@/components/ui/input";

type Conn = { id: string; name: string; connector_type: string; purpose: string; config: Record<string, string>; mapping: Record<string, unknown> | null; enabled: boolean; is_demo: boolean; last_sync_at: string | null; last_sync_status: string | null };
type Run = { id: string; connection_id: string; entity: string; status: string; stats: Record<string, unknown>; reconciliation: { source_total?: number; accounted?: number; target_checked?: number; target_matched?: number; discrepancies?: unknown[]; dispositions?: Record<string, number> } | null; error: string | null; started_at: string; finished_at: string | null };
type DL = { id: string; job_ref: string; record_ref: string; error: Record<string, unknown>; attempts: number; replay_eligible: boolean; status: string; created_at: string };

export default function Integrations() {
  const { can } = useAuth();
  const qc = useQueryClient();
  const conns = useApi<{ connections: Conn[]; default_mappings: Record<string, unknown> }>("/api/integrations");
  const runs = useApi<Paged<Run>>("/api/integrations/sync-runs", { limit: 50 });
  const dls = useApi<DL[]>("/api/integrations/dead-letters");
  const [imp, setImp] = useState<Conn | null>(null);
  const [newConn, setNewConn] = useState(false);
  const [showMap, setShowMap] = useState(false);
  return (
    <>
      <PageHeader title="Integrations & synchronisation" description="Supplier, purchase-order and goods-receipt data is imported through Project 1's integration-core: its CSV source connector, declarative mapping, idempotent record processor, dead-letter queue and reconciliation ledger. Secrets live in Credentials, never in connection config."
        actions={can("integration.manage") && <Button onClick={() => setNewConn(true)}>New connection</Button>} />
      <ErrorBox error={conns.error} />
      <Section title="Connections" actions={<button className="text-xs text-primary" onClick={() => setShowMap(!showMap)}>{showMap ? "Hide" : "Show"} default mappings</button>}>
        <DataTable rows={conns.data?.connections} rowKey={(c) => c.id} empty="No connections." cols={[
          { key: "n", header: "Name", cell: (c) => <>{c.name} {c.is_demo && <Badge variant="warning">demo</Badge>}</> },
          { key: "t", header: "Connector", cell: (c) => `${c.connector_type} (${c.purpose})` },
          { key: "m", header: "Mapping", cell: (c) => c.mapping ? "custom" : "default" },
          { key: "l", header: "Last sync", cell: (c) => <>{c.last_sync_status ? <StatusBadge value={c.last_sync_status} /> : "never"} <span className="text-xs text-muted-foreground">{dt(c.last_sync_at)}</span></> },
          { key: "a", header: "", cell: (c) => can("integration.manage") && <Button size="sm" variant="outline" onClick={() => setImp(c)}>Import file…</Button> },
        ]} />
        {showMap && <div className="border-t p-3"><Json value={conns.data?.default_mappings} /></div>}
      </Section>
      <Section title="Sync runs and reconciliation" className="mt-4">
        <DataTable rows={runs.data?.items} rowKey={(r) => r.id} empty="No sync runs yet." cols={[
          { key: "e", header: "Entity", cell: (r) => r.entity }, { key: "s", header: "Status", cell: (r) => <StatusBadge value={r.status} /> },
          { key: "d", header: "Dispositions", cell: (r) => Object.entries(r.reconciliation?.dispositions || r.stats || {}).filter(([k]) => k !== "issues").map(([k, v]) => `${k}: ${v}`).join(", ") },
          { key: "rec", header: "Reconciliation", cell: (r) => r.reconciliation ? <span>{r.reconciliation.accounted}/{r.reconciliation.source_total} accounted, {r.reconciliation.target_matched}/{r.reconciliation.target_checked} verified in target {(r.reconciliation.discrepancies || []).length ? <Badge variant="destructive">{(r.reconciliation.discrepancies || []).length} discrepancies</Badge> : <Badge variant="success">balanced</Badge>}</span> : "—" },
          { key: "err", header: "Error", cell: (r) => r.error || "—" }, { key: "t", header: "Started", cell: (r) => dt(r.started_at) },
        ]} />
      </Section>
      <Section title="Dead letters" className="mt-4">
        <DataTable rows={dls.data} rowKey={(d) => d.id} empty="No dead-lettered records." cols={[
          { key: "r", header: "Record", cell: (d) => <code className="text-xs">{d.record_ref}</code> }, { key: "j", header: "Job", cell: (d) => <code className="text-xs">{d.job_ref.slice(0, 40)}</code> },
          { key: "e", header: "Error", cell: (d) => <span className="text-xs">{String((d.error as { message?: string }).message || JSON.stringify(d.error))}</span> },
          { key: "a", header: "Attempts", cell: (d) => d.attempts }, { key: "re", header: "Replayable", cell: (d) => d.replay_eligible ? "yes" : "no" },
          { key: "s", header: "Status", cell: (d) => <StatusBadge value={d.status} /> }, { key: "t", header: "When", cell: (d) => dt(d.created_at) },
        ]} />
      </Section>
      {imp && <ImportDialog conn={imp} onClose={() => { setImp(null); void qc.invalidateQueries(); }} />}
      {newConn && <NewConnection onClose={() => setNewConn(false)} />}
    </>
  );
}

function ImportDialog({ conn, onClose }: { conn: Conn; onClose: () => void }) {
  const [entity, setEntity] = useState("supplier");
  const [file, setFile] = useState<File | null>(null);
  const [res, setRes] = useState<Run | null>(null);
  const [err, setErr] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  async function go() {
    if (!file) return;
    setBusy(true); setErr(null);
    const form = new FormData(); form.append("entity", entity); form.append("file", file);
    try { setRes(await api<Run>(`/api/integrations/${conn.id}/import`, { method: "POST", form })); } catch (e) { setErr(e); } finally { setBusy(false); }
  }
  return (
    <Dialog open onClose={onClose} title={`Import into ${conn.name}`}>
      <div className="space-y-3">
        <Field label="Entity"><Select value={entity} onChange={(e) => setEntity(e.target.value)}><option value="supplier">Suppliers</option><option value="po_line">Purchase-order lines</option><option value="gr_line">Goods-receipt lines</option></Select></Field>
        <Field label="CSV export" hint="Re-importing the same file is idempotent: unchanged records are skipped, changed ones updated (source wins)."><Input type="file" accept=".csv,text/csv" onChange={(e) => setFile(e.target.files?.[0] || null)} /></Field>
        <ErrorBox error={err} />
        {res && <div className="rounded border p-2 text-sm"><StatusBadge value={res.status} /> <Json value={{ stats: res.stats, reconciliation: res.reconciliation }} /></div>}
        <div className="flex justify-end gap-2"><Button variant="ghost" onClick={onClose}>Close</Button><Button disabled={!file || busy} onClick={go}>{busy ? "Importing…" : "Run import"}</Button></div>
      </div>
    </Dialog>
  );
}

function NewConnection({ onClose }: { onClose: () => void }) {
  const [name, setName] = useState("");
  const [delimiter, setDelimiter] = useState(",");
  const act = useAction<unknown>("POST", "/api/integrations");
  return (
    <Dialog open onClose={onClose} title="New CSV procurement connection">
      <div className="space-y-3">
        <Field label="Name"><Input value={name} onChange={(e) => setName(e.target.value)} /></Field>
        <Field label="Delimiter"><Input maxLength={1} value={delimiter} onChange={(e) => setDelimiter(e.target.value)} /></Field>
        <p className="text-xs text-muted-foreground">Uses the default field mappings. Connection config accepts only non-secret options.</p>
        <ErrorBox error={act.error} />
        <div className="flex justify-end gap-2"><Button variant="ghost" onClick={onClose}>Close</Button><Button disabled={name.length < 2 || act.isPending} onClick={() => act.mutate({ name, config: { delimiter } }, { onSuccess: onClose })}>Create</Button></div>
      </div>
    </Dialog>
  );
}
