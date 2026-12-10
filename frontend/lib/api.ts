/**
 * API client for the FastAPI backend.
 *
 * - The browser only ever calls documented REST endpoints; it never changes workflow state directly. Every
 *   state change goes through a server-side action that enforces RBAC, separation of duties and the state machine.
 * - Access tokens are short-lived; a 401 triggers one refresh-token rotation and a single retry.
 * - Money arrives as decimal strings and is never parsed into binary floats for arithmetic.
 */

export const API_URL = (process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000").replace(/\/$/, "");

const K_ACCESS = "ap.access";
const K_REFRESH = "ap.refresh";
const K_ORG = "ap.org";

export class ApiError extends Error {
  status: number;
  code: string;
  details: Record<string, unknown>;
  correlationId?: string;
  constructor(status: number, code: string, message: string, details: Record<string, unknown> = {}, cid?: string) {
    super(message);
    this.status = status;
    this.code = code;
    this.details = details;
    this.correlationId = cid;
  }
}

const isBrowser = () => typeof window !== "undefined";

export const tokens = {
  get access() { return isBrowser() ? sessionStorage.getItem(K_ACCESS) : null; },
  get refresh() { return isBrowser() ? localStorage.getItem(K_REFRESH) : null; },
  get org() { return isBrowser() ? localStorage.getItem(K_ORG) : null; },
  set(access: string, refresh?: string) {
    sessionStorage.setItem(K_ACCESS, access);
    if (refresh) localStorage.setItem(K_REFRESH, refresh);
  },
  setOrg(id: string) { localStorage.setItem(K_ORG, id); },
  clear() {
    sessionStorage.removeItem(K_ACCESS);
    localStorage.removeItem(K_REFRESH);
  },
};

let refreshing: Promise<boolean> | null = null;

async function refresh(): Promise<boolean> {
  const rt = tokens.refresh;
  if (!rt) return false;
  refreshing ??= (async () => {
    try {
      const r = await fetch(`${API_URL}/api/auth/refresh`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ refresh_token: rt }),
      });
      if (!r.ok) { tokens.clear(); return false; }
      const j = await r.json();
      tokens.set(j.access_token, j.refresh_token);
      return true;
    } finally {
      setTimeout(() => { refreshing = null; }, 0);
    }
  })();
  return refreshing;
}

type Opts = { method?: string; body?: unknown; form?: FormData; query?: Record<string, unknown>; org?: boolean };

function buildUrl(path: string, query?: Record<string, unknown>) {
  const u = new URL(`${API_URL}${path}`);
  if (query) for (const [k, v] of Object.entries(query)) {
    if (v !== undefined && v !== null && v !== "") u.searchParams.set(k, String(v));
  }
  return u.toString();
}

async function raw(path: string, opts: Opts = {}, retried = false): Promise<Response> {
  const headers: Record<string, string> = {};
  if (tokens.access) headers["Authorization"] = `Bearer ${tokens.access}`;
  if (opts.org !== false && tokens.org) headers["X-Org-Id"] = tokens.org;
  let body: BodyInit | undefined;
  if (opts.form) body = opts.form;
  else if (opts.body !== undefined) { headers["Content-Type"] = "application/json"; body = JSON.stringify(opts.body); }
  const r = await fetch(buildUrl(path, opts.query), { method: opts.method || "GET", headers, body });
  if (r.status === 401 && !retried && (await refresh())) return raw(path, opts, true);
  if (!r.ok) {
    let j: { error?: { code?: string; message?: string; details?: Record<string, unknown>; correlation_id?: string } } = {};
    try { j = await r.json(); } catch { /* not JSON */ }
    const e = j.error || {};
    if (r.status === 401 && isBrowser() && !path.startsWith("/api/auth/login")) {
      tokens.clear();
      window.location.href = "/login";
    }
    throw new ApiError(r.status, e.code || "http_error", e.message || r.statusText, e.details || {}, e.correlation_id);
  }
  return r;
}

export async function api<T = unknown>(path: string, opts: Opts = {}): Promise<T> {
  const r = await raw(path, opts);
  if (r.status === 204) return undefined as T;
  return (await r.json()) as T;
}

/** Authenticated binary download (document originals, page renders) as an object URL. */
export async function apiBlobUrl(path: string): Promise<string> {
  const r = await raw(path);
  return URL.createObjectURL(await r.blob());
}

export type Paged<T> = { items: T[]; total: number; limit: number; offset: number };

export function errorMessage(e: unknown): string {
  if (e instanceof ApiError) {
    const errs = (e.details?.errors as { loc: string[]; msg: string }[] | undefined) || [];
    const extra = errs.length ? ` — ${errs.map((x) => `${x.loc.slice(1).join(".")}: ${x.msg}`).join("; ")}` : "";
    return `${e.message}${extra}${e.correlationId ? ` (ref ${e.correlationId.slice(0, 8)})` : ""}`;
  }
  return e instanceof Error ? e.message : String(e);
}
