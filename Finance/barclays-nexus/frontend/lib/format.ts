const LONDON = "Europe/London";

const wholeFmt = new Intl.NumberFormat("en-GB", { maximumFractionDigits: 0 });
const twoDpFmt = new Intl.NumberFormat("en-GB", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

function num(value: string | number | null | undefined): number | null {
  if (value === null || value === undefined || value === "") return null;
  const n = typeof value === "number" ? value : Number(value);
  return Number.isFinite(n) ? n : null;
}

/** Full amount with thousands separators, no decimals (display only; source values remain strings). */
export function money(value: string | number | null | undefined, ccy?: string | null): string {
  const n = num(value);
  if (n === null) return "—";
  return `${ccy ? `${ccy} ` : ""}${wholeFmt.format(n)}`;
}

export function money2(value: string | number | null | undefined, ccy?: string | null): string {
  const n = num(value);
  if (n === null) return "—";
  return `${ccy ? `${ccy} ` : ""}${twoDpFmt.format(n)}`;
}

/** Compact: 1.06bn, 240.0m, 45k. */
export function compact(value: string | number | null | undefined): string {
  const n = num(value);
  if (n === null) return "—";
  const abs = Math.abs(n);
  if (abs >= 1e9) return `${(n / 1e9).toFixed(2)}bn`;
  if (abs >= 1e6) return `${(n / 1e6).toFixed(1)}m`;
  if (abs >= 1e3) return `${(n / 1e3).toFixed(0)}k`;
  return wholeFmt.format(n);
}

export function compactMoney(value: string | number | null | undefined, symbol = "£"): string {
  const s = compact(value);
  return s === "—" ? s : `${symbol}${s}`;
}

export function date(value: string | null | undefined): string {
  if (!value) return "—";
  const d = value.length === 10 ? new Date(`${value}T12:00:00Z`) : new Date(value);
  return d.toLocaleDateString("en-GB", { day: "2-digit", month: "short", year: "numeric", timeZone: LONDON });
}

export function dateTime(value: string | null | undefined): string {
  if (!value) return "—";
  return new Date(value).toLocaleString("en-GB", {
    day: "2-digit",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    timeZone: LONDON,
  });
}

export function relative(value: string | null | undefined, now: number = Date.now()): string {
  if (!value) return "—";
  const diff = (now - new Date(value).getTime()) / 1000;
  if (diff < 60) return "just now";
  if (diff < 3600) return `${Math.floor(diff / 60)}m ago`;
  if (diff < 86400) return `${Math.floor(diff / 3600)}h ago`;
  if (diff < 86400 * 30) return `${Math.floor(diff / 86400)}d ago`;
  return date(value);
}

export function daysSince(value: string, now: number = Date.now()): number {
  return Math.max(0, Math.floor((now - new Date(value).getTime()) / 86_400_000));
}

export function label(value: string | null | undefined): string {
  if (!value) return "—";
  return value
    .toLowerCase()
    .split("_")
    .map((w) => (w === "fx" || w === "kyc" ? w.toUpperCase() : w.charAt(0).toUpperCase() + w.slice(1)))
    .join(" ");
}

export function londonClock(d: Date): { time: string; date: string } {
  return {
    time: d.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", second: "2-digit", timeZone: LONDON }),
    date: d.toLocaleDateString("en-GB", { day: "2-digit", month: "short", year: "numeric", timeZone: LONDON }),
  };
}

export const PRODUCT_FAMILIES = ["FX", "RATES", "COMMODITIES", "EQUITIES", "CREDIT", "INFLATION", "STRUCTURED", "MULTI_ASSET"];
export const PIPELINE_STAGES = ["ORIGINATION", "STRUCTURING", "PRICING", "RISK_REVIEW", "DOCUMENTATION", "EXECUTION"];
export const ALL_STAGES = [...PIPELINE_STAGES, "LIVE", "MATURED", "TERMINATED", "CLOSED", "CANCELLED"];
export const CLIENT_TYPES = ["CORPORATE", "FINANCIAL_INSTITUTION", "FUND", "PENSION_SCHEME", "INSURER", "SOVEREIGN", "PUBLIC_SECTOR"];
export const CLIENT_STATUSES = ["PROSPECT", "ONBOARDING", "ACTIVE", "SUSPENDED", "OFFBOARDED"];
export const KYC_STATUSES = ["NOT_STARTED", "IN_PROGRESS", "APPROVED", "EXPIRED", "REJECTED"];
export const RISK_CLASSES = ["LOW", "MEDIUM", "HIGH"];
