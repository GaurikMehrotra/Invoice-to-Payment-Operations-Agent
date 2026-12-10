"use client";

import { useState } from "react";
import { dt } from "@/lib/format";
import { DataTable, ErrorBox, PageHeader, Section, useAction, useApi } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, Input, Select } from "@/components/ui/input";

type C = { id: string; name: string; kind: string; fingerprint: string; created_by: string; rotated_at: string | null; created_at: string };

export default function Credentials() {
  const { data, error } = useApi<C[]>("/api/credentials");
  const [edit, setEdit] = useState<C | "new" | null>(null);
  return (
    <>
      <PageHeader title="Credentials" description="Secrets are write-only: encrypted at rest (AES-GCM, bound to tenant and credential id), never returned by the API, and redacted from logs and audit details. Only a short fingerprint is shown." actions={<Button onClick={() => setEdit("new")}>Add credential</Button>} />
      <ErrorBox error={error} />
      <Section title="Stored credentials">
        <DataTable rows={data} rowKey={(c) => c.id} empty="No credentials." cols={[
          { key: "n", header: "Name", cell: (c) => c.name }, { key: "k", header: "Kind", cell: (c) => c.kind },
          { key: "f", header: "Fingerprint", cell: (c) => <code className="text-xs">{c.fingerprint}</code> }, { key: "b", header: "Created by", cell: (c) => c.created_by },
          { key: "r", header: "Rotated", cell: (c) => dt(c.rotated_at) }, { key: "t", header: "Created", cell: (c) => dt(c.created_at) },
          { key: "a", header: "", cell: (c) => <Button size="sm" variant="outline" onClick={() => setEdit(c)}>Rotate</Button> },
        ]} />
      </Section>
      {edit && <CredDialog c={edit === "new" ? null : edit} onClose={() => setEdit(null)} />}
    </>
  );
}

function CredDialog({ c, onClose }: { c: C | null; onClose: () => void }) {
  const [name, setName] = useState(c?.name || "");
  const [kind, setKind] = useState(c?.kind || "api_key");
  const [secret, setSecret] = useState("");
  const [user, setUser] = useState("");
  const act = useAction<Record<string, unknown>>(c ? "PUT" : "POST", c ? `/api/credentials/${c.id}` : "/api/credentials");
  const body = () => ({ name, secret: kind === "basic" ? { kind, username: user, password: secret } : kind === "hmac_secret" ? { kind, secret } : { kind, api_key: secret } });
  return (
    <Dialog open onClose={onClose} title={c ? `Rotate ${c.name}` : "Add credential"}>
      <div className="space-y-3">
        <Field label="Name"><Input value={name} onChange={(e) => setName(e.target.value)} /></Field>
        <Field label="Kind"><Select value={kind} disabled={!!c} onChange={(e) => setKind(e.target.value)}><option value="api_key">API key</option><option value="basic">Username & password</option><option value="hmac_secret">HMAC signing secret</option></Select></Field>
        {kind === "basic" && <Field label="Username"><Input autoComplete="off" value={user} onChange={(e) => setUser(e.target.value)} /></Field>}
        <Field label="Secret value" hint="Write-only. It will never be displayed again."><Input type="password" autoComplete="new-password" value={secret} onChange={(e) => setSecret(e.target.value)} /></Field>
        <ErrorBox error={act.error} />
        <div className="flex justify-end gap-2"><Button variant="ghost" onClick={onClose}>Close</Button><Button disabled={!name || !secret || act.isPending} onClick={() => act.mutate(body(), { onSuccess: onClose })}>Save</Button></div>
      </div>
    </Dialog>
  );
}
