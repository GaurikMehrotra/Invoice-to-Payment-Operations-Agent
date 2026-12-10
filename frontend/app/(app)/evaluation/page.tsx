"use client";

import { useState } from "react";
import { useAuth } from "@/lib/auth";
import type { Paged } from "@/lib/api";
import { dt } from "@/lib/format";
import { DataTable, ErrorBox, PageHeader, Section, Stat, StatusBadge, useAction, useApi } from "@/components/common";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";

type M = { cases: number; errors: number; header_accuracy_pct: number | null; line_accuracy_pct: number | null; evidence_verified_pct: number | null; fields_needing_review_pct: number | null; injection_detection: { detected: number; expected: number; false_positives: number }; mean_latency_ms: number; total_cost_usd: string; note?: string; pipeline_outcomes?: { recall_pct: number | null; expected: number; found: number; invoices_evaluated: number; rows: { scenario: string; reference: string; expected: string[]; raised: string[]; missing: string[]; extra: string[]; state: string }[] } };
type Run = { id: string; dataset: string; dataset_hash: string; pipeline: string; provider: string; model: string | null; mode: string; status: string; metrics: M; started_by: string; created_at: string; per_case?: Record<string, any>[] };

export default function Evaluation() {
  const { can } = useAuth();
  const list = useApi<Paged<Run>>("/api/evaluations", { limit: 20 });
  const run = useAction<void, Run[]>("POST", "/api/evaluations");
  const [sel, setSel] = useState<string | null>(null);
  const latest = run.data || (list.data ? pairLatest(list.data.items) : []);
  const base = latest.find((r) => r.pipeline === "deterministic_baseline");
  const ai = latest.find((r) => r.pipeline === "ai_assisted");
  const detail = useApi<Run>(sel ? `/api/evaluations/${sel}` : null);
  return (
    <>
      <PageHeader title="Offline evaluation" description="Compares AI-assisted extraction with the deterministic baseline on the labelled demo dataset (ground truth from the scenario definitions). Both read the same real text layer / Tesseract OCR output, and both pass through the same evidence verification."
        actions={can("evaluation.run") && <Button disabled={run.isPending} onClick={() => run.mutate()}>{run.isPending ? "Running…" : "Run evaluation"}</Button>} />
      <ErrorBox error={run.error || list.error} />
      {ai?.metrics.note && <div className="mb-4 rounded-md border-2 border-dashed border-warning bg-warning/10 p-3 text-sm"><b>Not a model comparison:</b> {ai.metrics.note}</div>}
      {base && ai && (
        <div className="mb-4 grid gap-4 lg:grid-cols-2">
          {[base, ai].map((r) => (
            <Section key={r.id} title={<>{r.pipeline === "ai_assisted" ? "AI-assisted" : "Deterministic baseline"} <Badge variant={r.mode === "live_model" ? "default" : "warning"}>{r.mode === "live_model" ? `${r.provider} · ${r.model}` : r.mode}</Badge></>}>
              <div className="grid grid-cols-2 gap-3 p-4 md:grid-cols-3">
                <Stat label="Header field accuracy" value={`${r.metrics.header_accuracy_pct ?? "—"}%`} />
                <Stat label="Line field accuracy" value={`${r.metrics.line_accuracy_pct ?? "—"}%`} />
                <Stat label="Evidence verified" value={`${r.metrics.evidence_verified_pct ?? "—"}%`} />
                <Stat label="Fields needing review" value={`${r.metrics.fields_needing_review_pct ?? "—"}%`} />
                <Stat label="Injection detected" value={`${r.metrics.injection_detection.detected}/${r.metrics.injection_detection.expected}`} hint={`${r.metrics.injection_detection.false_positives} false positives`} />
                <Stat label="Mean latency / cost" value={`${r.metrics.mean_latency_ms} ms`} hint={`total $${r.metrics.total_cost_usd} (${r.metrics.cases} cases, ${r.metrics.errors} errors)`} />
              </div>
            </Section>
          ))}
        </div>
      )}
      {base?.metrics.pipeline_outcomes && (
        <Section title={<>End-to-end exception recall on processed demo invoices: {base.metrics.pipeline_outcomes.recall_pct ?? "—"}% ({base.metrics.pipeline_outcomes.found}/{base.metrics.pipeline_outcomes.expected})</>} className="mb-4">
          <DataTable rows={base.metrics.pipeline_outcomes.rows} rowKey={(r) => r.scenario} cols={[
            { key: "s", header: "Scenario", cell: (r) => <code className="text-xs">{r.scenario}</code> }, { key: "r", header: "Invoice", cell: (r) => r.reference },
            { key: "st", header: "State", cell: (r) => <StatusBadge value={r.state} /> }, { key: "e", header: "Expected", cell: (r) => r.expected.join(", ") || "none" },
            { key: "m", header: "Missing", cell: (r) => r.missing.length ? <span className="text-destructive">{r.missing.join(", ")}</span> : "—" },
            { key: "x", header: "Also raised", cell: (r) => r.extra.join(", ") || "—" },
          ]} />
        </Section>
      )}
      <Section title="Run history">
        <DataTable rows={list.data?.items} rowKey={(r) => r.id} onRow={(r) => setSel(r.id)} empty="No evaluations yet." cols={[
          { key: "p", header: "Pipeline", cell: (r) => r.pipeline }, { key: "m", header: "Mode", cell: (r) => r.mode }, { key: "pr", header: "Provider/model", cell: (r) => `${r.provider} · ${r.model}` },
          { key: "h", header: "Header acc.", cell: (r) => `${r.metrics.header_accuracy_pct}%` }, { key: "l", header: "Line acc.", cell: (r) => `${r.metrics.line_accuracy_pct}%` },
          { key: "d", header: "Dataset", cell: (r) => `${r.dataset} (${r.dataset_hash.slice(0, 8)})` }, { key: "w", header: "When", cell: (r) => dt(r.created_at) },
        ]} />
      </Section>
      {detail.data?.per_case && (
        <Section title={`Per-case results — ${detail.data.pipeline}`} className="mt-4">
          <DataTable rows={detail.data.per_case} rowKey={(c) => c.scenario} cols={[
            { key: "s", header: "Scenario", cell: (c) => <code className="text-xs">{c.scenario}</code> }, { key: "r", header: "Render", cell: (c) => c.render },
            { key: "h", header: "Header", cell: (c) => c.error ? <span className="text-destructive">{c.error}</span> : `${c.header_correct}/${c.header_total}` },
            { key: "l", header: "Lines", cell: (c) => `${c.line_correct ?? "—"}/${c.line_total ?? "—"}` }, { key: "v", header: "Verified", cell: (c) => `${c.verified ?? "—"}/${c.values ?? "—"}` },
            { key: "m", header: "Misses", cell: (c) => (c.misses || []).map((m: any) => <div key={m.field} className="text-[11px]">{m.field}: got “{m.got ?? "—"}”, expected “{m.expected ?? "—"}”</div>) },
          ]} />
        </Section>
      )}
    </>
  );
}

function pairLatest(items: Run[]): Run[] {
  const b = items.find((r) => r.pipeline === "deterministic_baseline");
  const a = items.find((r) => r.pipeline === "ai_assisted");
  return [b, a].filter(Boolean) as Run[];
}
