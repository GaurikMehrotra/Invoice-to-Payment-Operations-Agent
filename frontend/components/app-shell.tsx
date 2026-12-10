"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect } from "react";
import {
  Activity, BarChart3, Bot, Boxes, Building2, CheckSquare, ClipboardList, Copy, FileSearch, FileText, FileUp,
  FlaskConical, Gauge, KeyRound, Landmark, LayoutDashboard, ListChecks, LogOut, Mail, Network, PackageCheck,
  Plug, ScrollText, Settings, ShieldCheck, Timer, Truck, Users, Wallet, Wrench,
} from "lucide-react";
import { useAuth } from "@/lib/auth";
import { useApi, Loading } from "@/components/common";
import { cn } from "@/lib/utils";
import { Badge } from "@/components/ui/badge";

type Item = { href: string; label: string; icon: React.ComponentType<{ className?: string }>; perm?: string };
const NAV: { group: string; items: Item[] }[] = [
  { group: "Overview", items: [{ href: "/dashboard", label: "Home", icon: LayoutDashboard }] },
  { group: "Accounts payable", items: [
    { href: "/invoices", label: "Invoices", icon: FileText, perm: "invoice.read" },
    { href: "/invoices/upload", label: "Upload invoices", icon: FileUp, perm: "invoice.upload" },
    { href: "/exceptions", label: "Exceptions", icon: ClipboardList, perm: "exception.read" },
    { href: "/duplicates", label: "Duplicate review", icon: Copy, perm: "exception.read" },
  ] },
  { group: "Approvals & payments", items: [
    { href: "/approvals", label: "Approvals inbox", icon: CheckSquare, perm: "approval.read" },
    { href: "/payments", label: "Payments (simulated)", icon: Wallet, perm: "payment.read" },
    { href: "/finance-simulator", label: "Finance simulator", icon: Landmark, perm: "payment.read" },
  ] },
  { group: "Master data", items: [
    { href: "/suppliers", label: "Suppliers", icon: Building2, perm: "supplier.read" },
    { href: "/purchase-orders", label: "Purchase orders", icon: Boxes, perm: "procurement.read" },
    { href: "/goods-receipts", label: "Goods receipts", icon: PackageCheck, perm: "procurement.read" },
  ] },
  { group: "Intake & integrations", items: [
    { href: "/integrations", label: "Integrations & sync", icon: Plug, perm: "integration.read" },
    { href: "/intake", label: "Intake channels", icon: Mail, perm: "intake.configure" },
  ] },
  { group: "AI & agent", items: [
    { href: "/assistant", label: "Operator assistant", icon: Bot, perm: "ai.invoke" },
    { href: "/agent-runs", label: "Agent runs", icon: FileSearch, perm: "ai.read" },
    { href: "/mcp", label: "MCP tool activity", icon: Network, perm: "mcp.read" },
    { href: "/evaluation", label: "Offline evaluation", icon: FlaskConical, perm: "ai.read" },
  ] },
  { group: "Insights", items: [
    { href: "/dashboards/operations", label: "Operations", icon: Gauge, perm: "invoice.read" },
    { href: "/dashboards/finance", label: "Finance", icon: BarChart3, perm: "finance_dashboard.read" },
    { href: "/dashboards/ai", label: "AI cost & latency", icon: Activity, perm: "ai.read" },
    { href: "/dashboards/workflow", label: "Workflow latency", icon: Timer, perm: "invoice.read" },
  ] },
  { group: "Governance", items: [
    { href: "/audit", label: "Audit trail", icon: ScrollText, perm: "audit.read" },
    { href: "/ops-events", label: "Operational events", icon: ListChecks, perm: "audit.read" },
  ] },
  { group: "Administration", items: [
    { href: "/admin/organization", label: "Organization", icon: Wrench, perm: "org.manage" },
    { href: "/admin/users", label: "Users & roles", icon: Users, perm: "users.manage" },
    { href: "/admin/policies", label: "Approval policies", icon: ShieldCheck, perm: "policy.read" },
    { href: "/admin/settings", label: "Processing settings", icon: Settings, perm: "settings.manage" },
    { href: "/admin/credentials", label: "Credentials", icon: KeyRound, perm: "credential.manage" },
    { href: "/admin/api-tokens", label: "Agent API tokens", icon: Truck, perm: "users.manage" },
  ] },
];

function AIModeBadge() {
  const { data } = useApi<{ is_demo: boolean; label: string; note: string | null }>("/api/ai/status");
  if (!data) return null;
  return (
    <Badge variant={data.is_demo ? "warning" : "default"} title={data.note || undefined}>
      <Bot className="h-3 w-3" /> {data.is_demo ? "AI: DEMO mode (deterministic)" : `AI: ${data.label}`}
    </Badge>
  );
}

export function AppShell({ children }: { children: React.ReactNode }) {
  const { me, org, loading, can, logout, switchOrg } = useAuth();
  const path = usePathname();
  const router = useRouter();
  useEffect(() => { if (!loading && !me) router.replace("/login"); }, [loading, me, router]);
  if (loading || !me) return <Loading text="Signing in…" />;
  if (!org) return <div className="p-8 text-sm">You are not a member of any organization. <Link className="text-primary underline" href="/register">Create one</Link>.</div>;

  return (
    <div className="flex min-h-screen">
      <aside className="sticky top-0 hidden h-screen w-60 shrink-0 overflow-y-auto border-r bg-card md:block">
        <div className="border-b px-4 py-3">
          <div className="text-sm font-semibold">AP Operations Agent</div>
          <div className="text-[11px] text-muted-foreground">Invoice → approval → simulated payment</div>
        </div>
        <nav className="px-2 py-2 text-sm" aria-label="Main">
          {NAV.map((g) => {
            const items = g.items.filter((i) => !i.perm || can(i.perm));
            if (!items.length) return null;
            return (
              <div key={g.group} className="mb-2">
                <div className="px-2 pb-1 pt-2 text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">{g.group}</div>
                {items.map((i) => {
                  const active = path === i.href || (i.href !== "/invoices" && i.href !== "/dashboard" && path.startsWith(i.href + "/")) || (i.href === "/invoices" && /^\/invoices\/(?!upload)/.test(path));
                  return (
                    <Link key={i.href} href={i.href} className={cn("flex items-center gap-2 rounded-md px-2 py-1.5", active ? "bg-primary/10 font-medium text-primary" : "hover:bg-muted")}>
                      <i.icon className="h-4 w-4" /> {i.label}
                    </Link>
                  );
                })}
              </div>
            );
          })}
        </nav>
      </aside>
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-10 flex flex-wrap items-center justify-between gap-2 border-b bg-card/95 px-5 py-2 backdrop-blur">
          <div className="flex items-center gap-2 text-sm">
            {me.organizations.length > 1 ? (
              <select aria-label="Organization" className="rounded border bg-card px-2 py-1 text-sm" value={org.org_id} onChange={(e) => switchOrg(e.target.value)}>
                {me.organizations.map((o) => <option key={o.org_id} value={o.org_id}>{o.org_name}</option>)}
              </select>
            ) : <span className="font-medium">{org.org_name}</span>}
            {org.is_demo && <Badge variant="warning">DEMO DATA</Badge>}
            <AIModeBadge />
          </div>
          <div className="flex items-center gap-3 text-xs text-muted-foreground">
            <span>{me.user.full_name} · {org.roles.map((r) => r.replace(/_/g, " ")).join(", ")}</span>
            <button onClick={() => void logout()} className="flex items-center gap-1 rounded px-2 py-1 hover:bg-muted"><LogOut className="h-3.5 w-3.5" /> Sign out</button>
          </div>
        </header>
        <main className="mx-auto w-full max-w-[1500px] flex-1 p-5">{children}</main>
      </div>
    </div>
  );
}
