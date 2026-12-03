"use client";

import clsx from "clsx";
import Link from "next/link";
import { useEffect, useRef } from "react";

import type { ApiError } from "@/lib/api";
import { label } from "@/lib/format";

// --- Layout --------------------------------------------------------------------------------------------------

export function PageHeader({
  title,
  subtitle,
  actions,
  eyebrow,
}: {
  title: React.ReactNode;
  subtitle?: React.ReactNode;
  actions?: React.ReactNode;
  eyebrow?: React.ReactNode;
}) {
  return (
    <div className="mb-4 flex items-end justify-between gap-4">
      <div className="min-w-0">
        {eyebrow && <div className="nx-label mb-1">{eyebrow}</div>}
        <h1 className="truncate text-[20px] font-semibold tracking-tight text-white">{title}</h1>
        {subtitle && <div className="mt-0.5 text-[12.5px] text-steel">{subtitle}</div>}
      </div>
      {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
    </div>
  );
}

export function Panel({
  title,
  actions,
  children,
  className,
  bodyClassName,
  note,
}: {
  title?: React.ReactNode;
  actions?: React.ReactNode;
  children: React.ReactNode;
  className?: string;
  bodyClassName?: string;
  note?: React.ReactNode;
}) {
  return (
    <section className={clsx("flex min-w-0 flex-col rounded-md border border-line bg-panel", className)}>
      {(title || actions) && (
        <header className="flex items-center justify-between gap-3 border-b border-line px-3.5 py-2.5">
          <div className="min-w-0">
            <h2 className="truncate text-[12.5px] font-semibold tracking-wide text-fog">{title}</h2>
            {note && <div className="mt-0.5 text-[11px] text-steel-2">{note}</div>}
          </div>
          {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
        </header>
      )}
      <div className={clsx("min-h-0 flex-1", bodyClassName ?? "p-3.5")}>{children}</div>
    </section>
  );
}

// --- Controls ------------------------------------------------------------------------------------------------

type ButtonVariant = "primary" | "secondary" | "ghost" | "danger" | "approve";

export function Button({
  variant = "secondary",
  size = "md",
  className,
  ...props
}: React.ButtonHTMLAttributes<HTMLButtonElement> & { variant?: ButtonVariant; size?: "sm" | "md" }) {
  return (
    <button
      {...props}
      className={clsx(
        "inline-flex items-center justify-center gap-1.5 rounded border font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-45",
        size === "sm" ? "h-7 px-2.5 text-[12px]" : "h-8 px-3.5 text-[12.5px]",
        variant === "primary" && "border-brand bg-brand text-ink-950 hover:bg-brand-600 hover:border-brand-600",
        variant === "secondary" && "border-line-2 bg-panel-2 text-fog hover:border-brand/60 hover:text-white",
        variant === "ghost" && "border-transparent bg-transparent text-steel hover:bg-panel-2 hover:text-white",
        variant === "danger" && "border-down/60 bg-down/10 text-[#f2a3a6] hover:bg-down/20",
        variant === "approve" && "border-up/60 bg-up/15 text-[#9be3bd] hover:bg-up/25",
        className,
      )}
    />
  );
}

export function ButtonLink({ href, children, variant = "secondary" }: { href: string; children: React.ReactNode; variant?: ButtonVariant }) {
  return (
    <Link
      href={href}
      className={clsx(
        "inline-flex h-8 items-center gap-1.5 rounded border px-3.5 text-[12.5px] font-medium",
        variant === "primary"
          ? "border-brand bg-brand text-ink-950 hover:bg-brand-600"
          : "border-line-2 bg-panel-2 text-fog hover:border-brand/60 hover:text-white",
      )}
    >
      {children}
    </Link>
  );
}

export function Field({ label: text, hint, children, className }: { label: string; hint?: React.ReactNode; children: React.ReactNode; className?: string }) {
  return (
    <label className={clsx("block", className)}>
      <span className="nx-label mb-1 block">{text}</span>
      {children}
      {hint && <span className="mt-1 block text-[11px] text-steel-2">{hint}</span>}
    </label>
  );
}

export function Input(props: React.InputHTMLAttributes<HTMLInputElement>) {
  return <input {...props} className={clsx("nx-input", props.className)} />;
}

export function Select(props: React.SelectHTMLAttributes<HTMLSelectElement>) {
  return <select {...props} className={clsx("nx-input", props.className)} />;
}

export function Textarea(props: React.TextareaHTMLAttributes<HTMLTextAreaElement>) {
  return <textarea {...props} className={clsx("nx-input min-h-[72px]", props.className)} />;
}

// --- Status --------------------------------------------------------------------------------------------------

const STAGE_TONES: Record<string, string> = {
  ORIGINATION: "border-steel-2/50 bg-steel-2/10 text-fog",
  STRUCTURING: "border-[#6d7cf0]/50 bg-[#6d7cf0]/10 text-[#b5bdfa]",
  PRICING: "border-[#9b7bea]/50 bg-[#9b7bea]/10 text-[#cdb9f7]",
  RISK_REVIEW: "border-warn/50 bg-warn/10 text-[#f1cd85]",
  DOCUMENTATION: "border-info/50 bg-info/10 text-[#a9d2f3]",
  EXECUTION: "border-cyan/50 bg-cyan/10 text-cyan",
  LIVE: "border-up/50 bg-up/10 text-[#8fdcb4]",
  MATURED: "border-[#3fb5a8]/50 bg-[#3fb5a8]/10 text-[#90ddd3]",
  TERMINATED: "border-[#e08a40]/50 bg-[#e08a40]/10 text-[#f1bd8d]",
  CLOSED: "border-line-2 bg-panel-3 text-steel",
  CANCELLED: "border-down/40 bg-down/10 text-[#e9a0a3]",
};

export function StagePill({ stage, className }: { stage: string; className?: string }) {
  return (
    <span
      className={clsx(
        "inline-flex items-center whitespace-nowrap rounded-sm border px-1.5 py-[1px] text-[10.5px] font-semibold uppercase tracking-wide",
        STAGE_TONES[stage] ?? STAGE_TONES.CLOSED,
        className,
      )}
    >
      {label(stage)}
    </span>
  );
}

export type Tone = "neutral" | "good" | "bad" | "warn" | "info" | "brand";

const TONES: Record<Tone, string> = {
  neutral: "border-line-2 bg-panel-3 text-fog",
  good: "border-up/50 bg-up/10 text-[#8fdcb4]",
  bad: "border-down/50 bg-down/10 text-[#efa3a6]",
  warn: "border-warn/50 bg-warn/10 text-[#f1cd85]",
  info: "border-info/50 bg-info/10 text-[#a9d2f3]",
  brand: "border-brand/50 bg-brand/10 text-brand",
};

export function Pill({ tone = "neutral", children, className, title }: { tone?: Tone; children: React.ReactNode; className?: string; title?: string }) {
  return (
    <span
      title={title}
      className={clsx(
        "inline-flex items-center gap-1 whitespace-nowrap rounded-sm border px-1.5 py-[1px] text-[10.5px] font-semibold uppercase tracking-wide",
        TONES[tone],
        className,
      )}
    >
      {children}
    </span>
  );
}

export function statusTone(value: string): Tone {
  switch (value) {
    case "APPROVED":
    case "ACTIVE":
    case "SUCCESS":
    case "LOW":
      return "good";
    case "REJECTED":
    case "EXPIRED":
    case "DENIED":
    case "FAILURE":
    case "SUSPENDED":
    case "OFFBOARDED":
    case "HIGH":
    case "CRITICAL":
      return "bad";
    case "PENDING":
    case "IN_PROGRESS":
    case "ONBOARDING":
    case "MEDIUM":
    case "WARNING":
      return "warn";
    case "PROSPECT":
    case "NOT_STARTED":
    case "INFO":
      return "info";
    default:
      return "neutral";
  }
}

export function StatusPill({ value, className }: { value: string; className?: string }) {
  return (
    <Pill tone={statusTone(value)} className={className}>
      {label(value)}
    </Pill>
  );
}

export function SyntheticBadge() {
  return (
    <Pill tone="warn" title="Fictional record generated for development">
      Synthetic
    </Pill>
  );
}

export function LockIcon({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 16 16" className={clsx("inline h-3.5 w-3.5", className)} fill="none" stroke="currentColor" strokeWidth="1.5" aria-label="Restricted">
      <rect x="3" y="7" width="10" height="7" rx="1" />
      <path d="M5 7V5a3 3 0 0 1 6 0v2" />
    </svg>
  );
}

// --- Feedback ------------------------------------------------------------------------------------------------

export function ErrorBox({ error, className }: { error: ApiError | undefined; className?: string }) {
  if (!error) return null;
  const p = error.problem;
  const list = p.blockers ?? p.conflicts ?? [];
  return (
    <div role="alert" className={clsx("rounded border border-down/50 bg-down/10 px-3 py-2 text-[12.5px] text-[#f3b9bb]", className)}>
      <div className="font-medium">
        {p.code === "STALE_VERSION"
          ? "This record was changed by someone else. Reload the page and re-apply your change."
          : p.detail}
      </div>
      {list.length > 0 && p.detail !== list.join("; ") && (
        <ul className="mt-1 list-disc pl-5 text-[12px] text-[#efc2c4]">
          {list.map((b) => (
            <li key={b}>{b}</li>
          ))}
        </ul>
      )}
      {p.errors && p.errors.length > 0 && (
        <ul className="mt-1 list-disc pl-5 text-[12px] text-[#efc2c4]">
          {p.errors.map((e, i) => (
            <li key={i}>
              {e.loc.filter((l) => l !== "body").join(".")}: {e.msg}
            </li>
          ))}
        </ul>
      )}
      <div className="mt-1 text-[10.5px] uppercase tracking-wider text-[#c98a8d]">
        {p.code}
        {p.request_id ? ` · request ${p.request_id}` : ""}
      </div>
    </div>
  );
}

export function Loading({ label: text = "Loading" }: { label?: string }) {
  return (
    <div className="flex items-center gap-2 p-4 text-steel">
      <span className="h-3 w-3 animate-spin rounded-full border-2 border-line-2 border-t-brand" />
      {text}…
    </div>
  );
}

export function Empty({ children }: { children: React.ReactNode }) {
  return <div className="px-4 py-6 text-center text-[12.5px] text-steel-2">{children}</div>;
}

export function Kpi({
  label: text,
  value,
  sub,
  tone,
  href,
}: {
  label: string;
  value: React.ReactNode;
  sub?: React.ReactNode;
  tone?: "warn" | "bad" | "good";
  href?: string;
}) {
  const body = (
    <div className="h-full rounded-md border border-line bg-panel px-3.5 py-3 transition-colors hover:border-line-2">
      <div className="nx-label">{text}</div>
      <div
        className={clsx(
          "nx-num mt-1.5 text-[22px] font-semibold leading-none tracking-tight",
          tone === "warn" ? "text-warn" : tone === "bad" ? "text-down" : tone === "good" ? "text-up" : "text-white",
        )}
      >
        {value}
      </div>
      {sub && <div className="mt-1.5 text-[11.5px] leading-snug text-steel">{sub}</div>}
    </div>
  );
  return href ? (
    <Link href={href} className="block">
      {body}
    </Link>
  ) : (
    body
  );
}

export function Pagination({ page, pageSize, total, onPage }: { page: number; pageSize: number; total: number; onPage: (p: number) => void }) {
  const pages = Math.max(1, Math.ceil(total / pageSize));
  const from = total === 0 ? 0 : (page - 1) * pageSize + 1;
  const to = Math.min(total, page * pageSize);
  return (
    <div className="flex items-center justify-between border-t border-line px-3 py-2 text-[12px] text-steel">
      <span className="nx-num">
        {from}–{to} of {total}
      </span>
      <div className="flex items-center gap-1">
        <Button size="sm" variant="ghost" disabled={page <= 1} onClick={() => onPage(page - 1)}>
          ‹ Prev
        </Button>
        <span className="nx-num px-2">
          {page} / {pages}
        </span>
        <Button size="sm" variant="ghost" disabled={page >= pages} onClick={() => onPage(page + 1)}>
          Next ›
        </Button>
      </div>
    </div>
  );
}

// --- Modal ---------------------------------------------------------------------------------------------------

export function Modal({
  open,
  title,
  onClose,
  children,
  footer,
  width = 520,
}: {
  open: boolean;
  title: React.ReactNode;
  onClose: () => void;
  children: React.ReactNode;
  footer?: React.ReactNode;
  width?: number;
}) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    const first = ref.current?.querySelector<HTMLElement>("textarea, input, select, button");
    first?.focus();
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center bg-ink-950/70 p-6 pt-[12vh] backdrop-blur-sm" onMouseDown={onClose}>
      <div
        ref={ref}
        role="dialog"
        aria-modal="true"
        style={{ width }}
        className="max-w-full rounded-md border border-line-2 bg-panel shadow-2xl shadow-black/50"
        onMouseDown={(e) => e.stopPropagation()}
      >
        <header className="flex items-center justify-between border-b border-line px-4 py-3">
          <h3 className="text-[14px] font-semibold text-white">{title}</h3>
          <button aria-label="Close" className="text-steel hover:text-white" onClick={onClose}>
            ✕
          </button>
        </header>
        <div className="space-y-3 px-4 py-3.5">{children}</div>
        {footer && <footer className="flex justify-end gap-2 border-t border-line px-4 py-3">{footer}</footer>}
      </div>
    </div>
  );
}

export function KeyValue({ items, cols = 2 }: { items: [string, React.ReactNode][]; cols?: 1 | 2 | 3 }) {
  return (
    <dl className={clsx("grid gap-x-5 gap-y-2.5", cols === 1 ? "grid-cols-1" : cols === 2 ? "grid-cols-2" : "grid-cols-3")}>
      {items.map(([k, v]) => (
        <div key={k} className="min-w-0">
          <dt className="nx-label">{k}</dt>
          <dd className="nx-num mt-0.5 truncate text-[13px] text-fog">{v ?? "—"}</dd>
        </div>
      ))}
    </dl>
  );
}
