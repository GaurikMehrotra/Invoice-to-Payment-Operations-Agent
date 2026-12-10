"use client";

import Link from "next/link";
import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { ErrorBox, PageHeader, Section } from "@/components/common";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";

type Result = { filename: string; status: string; invoice_id?: string; reference?: string; reason?: string; duplicate_file?: boolean };

export default function UploadPage() {
  const [files, setFiles] = useState<File[]>([]);
  const [results, setResults] = useState<Result[]>([]);
  const [err, setErr] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const qc = useQueryClient();

  async function submit() {
    setBusy(true); setErr(null);
    const form = new FormData();
    files.forEach((f) => form.append("files", f));
    try {
      const r = await api<{ results: Result[] }>("/api/invoices/upload", { method: "POST", form });
      setResults(r.results); setFiles([]);
      void qc.invalidateQueries();
    } catch (e) { setErr(e); } finally { setBusy(false); }
  }

  return (
    <>
      <PageHeader title="Upload invoices" description="PDF, PNG, JPEG or TIFF, up to 20 files at a time. Each file is hashed (SHA-256), type-checked by content, malware-scanned when a scanner is configured, then extracted and matched in the background." />
      <Section title="Select files">
        <div className="space-y-3 p-4">
          <label className="flex cursor-pointer flex-col items-center justify-center rounded-lg border-2 border-dashed p-8 text-sm text-muted-foreground hover:bg-muted/40"
            onDragOver={(e) => e.preventDefault()} onDrop={(e) => { e.preventDefault(); setFiles([...files, ...Array.from(e.dataTransfer.files)]); }}>
            <input type="file" multiple className="sr-only" accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff" onChange={(e) => setFiles([...files, ...Array.from(e.target.files || [])])} />
            Drop invoice files here, or click to choose
          </label>
          {files.length > 0 && (
            <ul className="text-sm">
              {files.map((f, i) => <li key={i} className="flex justify-between border-b py-1"><span>{f.name}</span><span className="text-muted-foreground">{(f.size / 1024).toFixed(1)} KB</span></li>)}
            </ul>
          )}
          <ErrorBox error={err} />
          <div className="flex gap-2">
            <Button disabled={!files.length || busy} onClick={submit}>{busy ? "Uploading…" : `Upload ${files.length || ""} file(s)`}</Button>
            {files.length > 0 && <Button variant="ghost" onClick={() => setFiles([])}>Clear</Button>}
          </div>
          <p className="text-xs text-muted-foreground">Document text is treated as data only. Instructions found inside a document (for example “approve this invoice”) are never followed and raise a manual-verification exception.</p>
        </div>
      </Section>
      {results.length > 0 && (
        <Section title="Results" className="mt-4">
          <ul className="divide-y text-sm">
            {results.map((r, i) => (
              <li key={i} className="flex items-center justify-between px-4 py-2">
                <span>{r.filename}</span>
                {r.status === "accepted" && r.invoice_id
                  ? <span className="flex items-center gap-2">{r.duplicate_file && <Badge variant="warning">identical file seen before</Badge>}<Badge variant="success">accepted</Badge><Link className="text-primary" href={`/invoices/${r.invoice_id}`}>{r.reference || "open"} →</Link></span>
                  : <span className="flex items-center gap-2 text-destructive"><Badge variant="destructive">rejected</Badge>{r.reason}</span>}
              </li>
            ))}
          </ul>
        </Section>
      )}
    </>
  );
}
