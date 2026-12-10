"use client";

import { useEffect, useState } from "react";
import { useAuth } from "@/lib/auth";
import { dt } from "@/lib/format";
import { ErrorBox, KV, Loading, PageHeader, Section, useAction, useApi } from "@/components/common";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Field, Input } from "@/components/ui/input";

type Org = { id: string; name: string; slug: string; base_currency: string; country: string | null; onboarding_completed: boolean; is_demo: boolean; created_at: string };

export default function Organization() {
  const { reload } = useAuth();
  const { data, error, isLoading } = useApi<Org>("/api/org");
  const stats = useApi<{ members: number }>("/api/org/stats");
  const save = useAction<Partial<Org>>("PATCH", "/api/org");
  const [f, setF] = useState({ name: "", base_currency: "", country: "" });
  useEffect(() => { if (data) setF({ name: data.name, base_currency: data.base_currency, country: data.country || "" }); }, [data]);
  if (isLoading) return <Loading />;
  if (!data) return <ErrorBox error={error} />;
  return (
    <>
      <PageHeader title="Organization" description="Tenant profile. All data is isolated per organization by PostgreSQL row-level security." />
      <div className="grid gap-4 lg:grid-cols-2">
        <Section title="Profile">
          <div className="space-y-3 p-4">
            <Field label="Name"><Input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
            <Field label="Base currency" hint="Used for display defaults only; invoices keep their own currency and are never converted."><Input maxLength={3} value={f.base_currency} onChange={(e) => setF({ ...f, base_currency: e.target.value.toUpperCase() })} /></Field>
            <Field label="Country"><Input maxLength={2} value={f.country} onChange={(e) => setF({ ...f, country: e.target.value.toUpperCase() })} /></Field>
            <ErrorBox error={save.error} />
            <Button disabled={save.isPending} onClick={() => save.mutate({ name: f.name, base_currency: f.base_currency, country: f.country || null, onboarding_completed: true }, { onSuccess: () => void reload() })}>Save</Button>
          </div>
        </Section>
        <Section title="Facts">
          <div className="p-4"><KV rows={[["Organization id", <code className="text-xs">{data.id}</code>], ["Slug", data.slug], ["Members", stats.data?.members], ["Demo tenant", data.is_demo ? <Badge variant="warning">yes — labelled demo data</Badge> : "no"], ["Created", dt(data.created_at)]]} /></div>
        </Section>
      </div>
    </>
  );
}
