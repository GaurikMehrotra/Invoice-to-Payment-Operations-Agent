"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { api, tokens } from "./api";

export type OrgMembership = {
  org_id: string;
  org_name: string;
  slug: string;
  is_demo: boolean;
  onboarding_completed: boolean;
  roles: string[];
  permissions: string[];
  approval_limit: string | null;
  approval_limit_currency: string | null;
};
export type Me = { user: { id: string; email: string; full_name: string }; organizations: OrgMembership[] };

type AuthCtx = {
  me: Me | null;
  org: OrgMembership | null;
  loading: boolean;
  can: (perm: string) => boolean;
  switchOrg: (id: string) => void;
  reload: () => Promise<void>;
  logout: () => Promise<void>;
};

const Ctx = createContext<AuthCtx | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [orgId, setOrgId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const reload = useCallback(async () => {
    if (!tokens.access && !tokens.refresh) { setLoading(false); return; }
    try {
      const m = await api<Me>("/api/auth/me", { org: false });
      setMe(m);
      const stored = tokens.org;
      const pick = m.organizations.find((o) => o.org_id === stored) || m.organizations[0];
      if (pick) { tokens.setOrg(pick.org_id); setOrgId(pick.org_id); }
    } catch {
      setMe(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void reload(); }, [reload]);

  const org = useMemo(() => me?.organizations.find((o) => o.org_id === orgId) || null, [me, orgId]);
  const value: AuthCtx = {
    me, org, loading, reload,
    can: (perm) => !!org?.permissions.includes(perm),
    switchOrg: (id) => { tokens.setOrg(id); setOrgId(id); window.location.href = "/dashboard"; },
    logout: async () => {
      try { await api("/api/auth/logout", { method: "POST", body: { refresh_token: tokens.refresh || "" }, org: false }); } catch { /* ignore */ }
      tokens.clear();
      window.location.href = "/login";
    },
  };
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useAuth(): AuthCtx {
  const c = useContext(Ctx);
  if (!c) throw new Error("useAuth outside AuthProvider");
  return c;
}
