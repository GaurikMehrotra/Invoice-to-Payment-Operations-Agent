"use client";

import Link from "next/link";
import { useState } from "react";
import { api, tokens } from "@/lib/api";
import { ErrorBox } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Field, Input } from "@/components/ui/input";

export default function RegisterPage() {
  const [f, setF] = useState({ full_name: "", email: "", password: "", organization_name: "", base_currency: "USD", country: "" });
  const [err, setErr] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement>) => setF({ ...f, [k]: e.target.value });

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setErr(null);
    try {
      const r = await api<{ access_token: string; refresh_token: string }>("/api/auth/register", {
        method: "POST", org: false, body: { ...f, country: f.country || null, base_currency: f.base_currency.toUpperCase() },
      });
      tokens.set(r.access_token, r.refresh_token);
      window.location.href = "/dashboard";
    } catch (e) { setErr(e); } finally { setBusy(false); }
  }

  return (
    <div className="flex min-h-screen items-center justify-center p-4">
      <Card className="w-full max-w-md">
        <CardHeader>
          <CardTitle className="text-base">Create an organization</CardTitle>
          <CardDescription>You become its organization administrator. Approvers and clerks are invited afterwards; administrators cannot bypass approval policy.</CardDescription>
        </CardHeader>
        <CardContent>
          <form onSubmit={submit} className="space-y-3">
            <Field label="Your name"><Input required minLength={2} value={f.full_name} onChange={set("full_name")} /></Field>
            <Field label="Work email"><Input type="email" required value={f.email} onChange={set("email")} /></Field>
            <Field label="Password" hint="At least 10 characters with letters and digits."><Input type="password" required minLength={10} autoComplete="new-password" value={f.password} onChange={set("password")} /></Field>
            <Field label="Organization name"><Input required minLength={2} value={f.organization_name} onChange={set("organization_name")} /></Field>
            <div className="grid grid-cols-2 gap-3">
              <Field label="Base currency"><Input maxLength={3} value={f.base_currency} onChange={set("base_currency")} /></Field>
              <Field label="Country (ISO, optional)"><Input maxLength={2} value={f.country} onChange={set("country")} /></Field>
            </div>
            <ErrorBox error={err} />
            <Button type="submit" className="w-full" disabled={busy}>{busy ? "Creating…" : "Create organization"}</Button>
          </form>
          <p className="mt-4 text-xs text-muted-foreground">Already have an account? <Link className="text-primary underline" href="/login">Sign in</Link></p>
        </CardContent>
      </Card>
    </div>
  );
}
