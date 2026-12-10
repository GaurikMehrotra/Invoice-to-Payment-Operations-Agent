"use client";

import { useState } from "react";
import { dt } from "@/lib/format";
import { DataTable, ErrorBox, PageHeader, Section, useAction, useApi } from "@/components/common";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Field, Input } from "@/components/ui/input";

type T = { id: string; name: string; principal_kind: string; roles: string[]; token_prefix: string; last_used_at: string | null; revoked_at: string | null; created_at: string };

export default function ApiTokens() {
  const { data, error } = useApi<T[]>("/api/org/api-tokens");
  const create = useAction<{ name: string }, { token: string; note: string }>("POST", "/api/org/api-tokens");
  const revoke = useAction<string>("DELETE", (id) => `/api/org/api-tokens/${id}`);
  const [name, setName] = useState("");
  return (
    <>
      <PageHeader title="Agent API tokens" description="Tokens for the MCP server. Every token is an 'agent' service principal: it can call the five bounded tools and request approval, and can never approve, reject or pay. Only a hash of the token is stored." />
      <Section title="Create token">
        <div className="flex flex-wrap items-end gap-2 p-4">
          <Field label="Name"><Input value={name} onChange={(e) => setName(e.target.value)} placeholder="Claude Desktop MCP" /></Field>
          <Button disabled={name.length < 2 || create.isPending} onClick={() => create.mutate({ name }, { onSuccess: () => setName("") })}>Create</Button>
        </div>
        {create.data && <div className="mx-4 mb-4 rounded-md border-2 border-warning bg-warning/10 p-3 text-sm"><b>{create.data.note}</b><code className="mt-2 block break-all rounded bg-card p-2 text-xs">{create.data.token}</code><p className="mt-2 text-xs">Use it as <code>AP_MCP_TOKEN</code> for the stdio server, or as a Bearer token for the HTTP transport.</p></div>}
        <div className="px-4"><ErrorBox error={create.error || revoke.error} /></div>
      </Section>
      <ErrorBox error={error} />
      <Section title="Tokens" className="mt-4">
        <DataTable rows={data} rowKey={(t) => t.id} empty="No tokens." cols={[
          { key: "n", header: "Name", cell: (t) => t.name }, { key: "p", header: "Prefix", cell: (t) => <code className="text-xs">{t.token_prefix}…</code> },
          { key: "r", header: "Principal", cell: (t) => `${t.principal_kind} (${t.roles.join(", ")})` }, { key: "u", header: "Last used", cell: (t) => dt(t.last_used_at) },
          { key: "s", header: "Status", cell: (t) => t.revoked_at ? <Badge variant="destructive">revoked {dt(t.revoked_at)}</Badge> : <Badge variant="success">active</Badge> },
          { key: "a", header: "", cell: (t) => !t.revoked_at && <Button size="sm" variant="outline" onClick={() => revoke.mutate(t.id)}>Revoke</Button> },
        ]} />
      </Section>
    </>
  );
}
