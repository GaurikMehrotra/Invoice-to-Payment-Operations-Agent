"use client";

import Link from "next/link";
import { useState } from "react";
import { api, tokens } from "@/lib/api";
import { ErrorBox } from "@/components/common";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from "@/components/ui/card";
import { Field, Input } from "@/components/ui/input";

const DEMO = ["alice.clerk", "bob.reviewer", "carol.approver", "dan.approver", "erin.admin", "frank.auditor"];

export default function LoginPage() {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [err, setErr] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setErr(null);
    try {
      const r = await api<{ access_token: string; refresh_token: string }>("/api/auth/login", { method: "POST", body: { email, password }, org: false });
      tokens.set(r.access_token, r.refresh_token);
      window.location.href = "/dashboard";
    } catch (e) { setErr(e); } finally { setBusy(false); }
  }

  return (
    <div className="flex min-h-screen items-center justify-center p-4">
      <div className="w-full max-w-md space-y-4">
        <Card>
          <CardHeader>
            <CardTitle className="text-base">Sign in</CardTitle>
            <CardDescription>AP Operations Agent — invoice processing with human approval and simulated payments.</CardDescription>
          </CardHeader>
          <CardContent>
            <form onSubmit={submit} className="space-y-3">
              <Field label="Email"><Input type="email" autoComplete="username" required value={email} onChange={(e) => setEmail(e.target.value)} /></Field>
              <Field label="Password"><Input type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} /></Field>
              <ErrorBox error={err} />
              <Button type="submit" className="w-full" disabled={busy}>{busy ? "Signing in…" : "Sign in"}</Button>
            </form>
            <p className="mt-4 text-xs text-muted-foreground">New organization? <Link className="text-primary underline" href="/register">Create one</Link></p>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="text-xs text-muted-foreground">
            <p className="mb-2 font-medium text-foreground">Local demo accounts (only exist after running the demo seed)</p>
            <div className="flex flex-wrap gap-1">
              {DEMO.map((u) => (
                <button key={u} type="button" className="rounded border px-2 py-0.5 hover:bg-muted" onClick={() => setEmail(`${u}@demo.invoices.local`)}>{u}</button>
              ))}
            </div>
            <p className="mt-2">The demo password is printed by <code>python -m ap_agent.demo.seed</code> and documented in the demo walkthrough.</p>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
