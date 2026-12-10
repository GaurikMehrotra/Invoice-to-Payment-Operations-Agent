/**
 * Display formatting. Money values are decimal strings from the API; they are formatted with string operations only
 * (no binary floating-point) and never summed or converted in the browser. No FX conversion anywhere.
 */

export function money(amount: string | null | undefined, currency?: string | null): string {
  if (amount === null || amount === undefined || amount === "") return "—";
  const neg = amount.startsWith("-");
  const [intRaw, fracRaw = ""] = (neg ? amount.slice(1) : amount).split(".");
  let frac = fracRaw.replace(/0+$/, "");
  if (frac.length < 2) frac = frac.padEnd(2, "0");
  const int = intRaw.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  return `${neg ? "-" : ""}${int}.${frac}${currency ? ` ${currency}` : ""}`;
}

export function qty(v: string | null | undefined): string {
  if (v === null || v === undefined) return "—";
  if (!v.includes(".")) return v;
  const [i, f] = v.split(".");
  const t = f.replace(/0+$/, "");
  return t ? `${i}.${t}` : i;
}

export function dt(v: string | null | undefined): string {
  if (!v) return "—";
  const d = new Date(v);
  if (Number.isNaN(d.getTime())) return v;
  return v.length <= 10 ? v : d.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

export function ago(v: string | null | undefined): string {
  if (!v) return "—";
  const s = (Date.now() - new Date(v).getTime()) / 1000;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return `${Math.floor(s / 86400)} d ago`;
}

export function label(v: string | null | undefined): string {
  if (!v) return "—";
  return v.replace(/[_.]/g, " ").replace(/^\w/, (c) => c.toUpperCase());
}

export function pct(v: number | null | undefined, digits = 0): string {
  if (v === null || v === undefined) return "—";
  return `${(v * 100).toFixed(digits)}%`;
}

export function short(id: string | null | undefined): string {
  return id ? id.slice(0, 8) : "—";
}
