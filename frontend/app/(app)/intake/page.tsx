"use client";

import Link from "next/link";
import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { api, API_URL } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { dt } from "@/lib/format";
import { DataTable, ErrorBox, Json, PageHeader, Section, StatusBadge, useAction, useApi } from "@/components/common";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Field, Input } from "@/components/ui/input";

type Ep = { id: string; name: string; enabled: boolean; tolerance_seconds: number; created_at: string; url: string };
type Del = { id: string; endpoint_id: string; event_id: string; event_type: string; status: string; detail: string | null; document_id: string | null; created_at: string };
type Msg = { id: string; message_id: string; from_address: string; subject: string; attachment_count: number; status: string; detail: string | null; received_at: string };

export default function Intake() {
  const { can } = useAuth();
  const qc = useQueryClient();
  const hooks = useApi<{ endpoints: Ep[]; deliveries: Del[] }>("/api/intake/webhooks");
  const mail = useApi<{ address: string; messages: Msg[] }>("/api/intake/mailbox");
  const create = useAction<{ name: string; tolerance_seconds: number }, Record<string, unknown>>("POST", "/api/intake/webhooks");
  const [name, setName] = useState("");
  const [sender, setSender] = useState("billing@supplier.example");
  const [subject, setSubject] = useState("Invoice attached");
  const [files, setFiles] = useState<File[]>([]);
  const [mailRes, setMailRes] = useState<unknown>(null);
  const [mailErr, setMailErr] = useState<unknown>(null);

  async function sendMail() {
    setMailErr(null);
    const form = new FormData();
    form.append("sender", sender); form.append("subject", subject);
    files.forEach((f) => form.append("files", f));
    try { setMailRes(await api("/api/intake/mailbox/simulate", { method: "POST", form })); setFiles([]); void qc.invalidateQueries(); } catch (e) { setMailErr(e); }
  }

  return (
    <>
      <PageHeader title="Intake channels" description="Besides manual upload, invoices arrive by a simulated AP mailbox and by HMAC-signed webhooks (verified with integration-core's webhook verifier, with replay protection). All channels feed the same pipeline." />
      <div className="grid gap-4 lg:grid-cols-2">
        <Section title={<>Simulated mailbox <Badge variant="warning">SIMULATED</Badge></>}>
          <div className="space-y-3 p-4">
            <p className="text-sm">Address: <code>{mail.data?.address}</code>. No real mail server is connected: this form drops an RFC 822 message into the tenant's local inbox folder, which the poller then ingests.</p>
            <Field label="From"><Input value={sender} onChange={(e) => setSender(e.target.value)} /></Field>
            <Field label="Subject"><Input value={subject} onChange={(e) => setSubject(e.target.value)} /></Field>
            <Field label="Attachments"><Input type="file" multiple accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff" onChange={(e) => setFiles(Array.from(e.target.files || []))} /></Field>
            <ErrorBox error={mailErr} />
            {mailRes ? <Json value={mailRes} /> : null}
            <Button disabled={!files.length || !can("invoice.upload")} onClick={() => void sendMail()}>Send simulated email</Button>
          </div>
          <DataTable rows={mail.data?.messages} rowKey={(m) => m.id} empty="No messages yet." cols={[
            { key: "f", header: "From", cell: (m) => m.from_address }, { key: "s", header: "Subject", cell: (m) => m.subject },
            { key: "a", header: "Attachments", cell: (m) => m.attachment_count }, { key: "st", header: "Status", cell: (m) => <StatusBadge value={m.status} /> },
            { key: "t", header: "Received", cell: (m) => dt(m.received_at) },
          ]} />
        </Section>
        <Section title="Signed webhooks">
          <div className="space-y-3 p-4 text-sm">
            <p>POST <code>{API_URL}/api/public/webhooks/&lt;org&gt;/&lt;endpoint&gt;</code> with header <code>X-EIP-Signature: t=&lt;unix&gt;,v1=&lt;hex HMAC-SHA256 of “t.body”&gt;</code> and a JSON body <code>{`{"event_id","event_type":"invoice.received","data":{"filename","content_base64"}}`}</code> (1 MiB limit).</p>
            {can("intake.configure") && (
              <div className="flex items-end gap-2">
                <Field label="New endpoint name"><Input value={name} onChange={(e) => setName(e.target.value)} placeholder="scanner-gateway" /></Field>
                <Button disabled={name.length < 2 || create.isPending} onClick={() => create.mutate({ name, tolerance_seconds: 300 })}>Create</Button>
              </div>
            )}
            <ErrorBox error={create.error} />
            {create.data && (
              <div className="rounded-md border-2 border-warning bg-warning/10 p-3 text-xs">
                <b>Copy the signing secret now — it is shown once and stored encrypted.</b>
                <Json value={create.data} />
              </div>
            )}
          </div>
          <DataTable rows={hooks.data?.endpoints} rowKey={(e) => e.id} empty="No endpoints." cols={[
            { key: "n", header: "Endpoint", cell: (e) => e.name }, { key: "u", header: "URL", cell: (e) => <code className="break-all text-[11px]">{e.url}</code> },
            { key: "t", header: "Tolerance", cell: (e) => `${e.tolerance_seconds}s` }, { key: "s", header: "Enabled", cell: (e) => e.enabled ? "yes" : "no" },
          ]} />
          <div className="border-t">
            <DataTable rows={hooks.data?.deliveries} rowKey={(d) => d.id} empty="No deliveries yet." cols={[
              { key: "e", header: "Event", cell: (d) => <code className="text-[11px]">{d.event_id}</code> }, { key: "ty", header: "Type", cell: (d) => d.event_type },
              { key: "s", header: "Status", cell: (d) => <StatusBadge value={d.status} /> }, { key: "d", header: "Detail", cell: (d) => d.detail || "—" },
              { key: "doc", header: "Document", cell: (d) => d.document_id ? <Link className="text-primary" href={`/invoices?q=`}>ingested</Link> : "—" },
              { key: "t", header: "When", cell: (d) => dt(d.created_at) },
            ]} />
          </div>
        </Section>
      </div>
    </>
  );
}
