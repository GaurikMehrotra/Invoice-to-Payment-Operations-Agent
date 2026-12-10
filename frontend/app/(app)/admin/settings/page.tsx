"use client";

import { useEffect, useState } from "react";
import { label } from "@/lib/format";
import { ErrorBox, Json, Loading, PageHeader, Section, useAction, useApi } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/input";

type S = { overrides: Record<string, unknown>; effective: Record<string, unknown>; defaults: Record<string, unknown> };

export default function Settings() {
  const { data, error, isLoading } = useApi<S>("/api/org/settings");
  const save = useAction<{ settings: Record<string, unknown> }>("PUT", "/api/org/settings");
  const [sel, setSel] = useState<string | null>(null);
  const [text, setText] = useState("");
  const [jsonErr, setJsonErr] = useState<string | null>(null);
  useEffect(() => { if (data && sel) setText(JSON.stringify((data.effective as Record<string, unknown>)[sel], null, 2)); }, [data, sel]);
  if (isLoading) return <Loading />;
  if (!data) return <ErrorBox error={error} />;
  return (
    <>
      <PageHeader title="Processing settings" description="Tenant policy for rounding, tax-rate checks, PO requirements, matching tolerances, duplicate thresholds, date rules and extraction review. Tax checks are configured tenant checks only — not legal or tax advice. Secrets are rejected here; use Credentials." />
      <div className="grid gap-4 lg:grid-cols-3">
        <Section title="Sections">
          <ul className="divide-y text-sm">
            {Object.keys(data.effective).map((k) => (
              <li key={k}><button className={`w-full px-4 py-2 text-left hover:bg-muted ${sel === k ? "bg-primary/10 font-medium" : ""}`} onClick={() => setSel(k)}>{label(k)}{k in data.overrides && <span className="ml-2 text-[11px] text-primary">overridden</span>}</button></li>
            ))}
          </ul>
        </Section>
        <Section title={sel ? `Edit ${label(sel)}` : "Select a section"} className="lg:col-span-2">
          {sel ? (
            <div className="space-y-3 p-4">
              <Textarea className="font-mono text-xs" rows={16} value={text} onChange={(e) => setText(e.target.value)} />
              {jsonErr && <p className="text-sm text-destructive">{jsonErr}</p>}
              <ErrorBox error={save.error} />
              {save.isSuccess && <p className="text-sm text-[oklch(0.45_0.11_155)]">Saved. New invoices and rechecks use these values; existing results are not rewritten.</p>}
              <Button disabled={save.isPending} onClick={() => {
                try { const v = JSON.parse(text); setJsonErr(null); save.mutate({ settings: { [sel]: v } }); } catch { setJsonErr("Invalid JSON"); }
              }}>Save section</Button>
              <details><summary className="cursor-pointer text-xs">Built-in default</summary><Json value={(data.defaults as Record<string, unknown>)?.[sel]} /></details>
            </div>
          ) : <p className="p-4 text-sm text-muted-foreground">Choose a section on the left.</p>}
        </Section>
      </div>
    </>
  );
}
