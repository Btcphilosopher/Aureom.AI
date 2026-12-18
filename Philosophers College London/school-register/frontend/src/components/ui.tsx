import { useEffect, useId, useRef, type ButtonHTMLAttributes, type InputHTMLAttributes, type ReactNode, type SelectHTMLAttributes, type TextareaHTMLAttributes } from "react";
import { Link } from "react-router-dom";
import { cls, humanise } from "../lib/format";

/* ---------- layout ---------- */

export function PageHeader({ title, subtitle, actions }: { title: string; subtitle?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="mb-5 flex flex-wrap items-end justify-between gap-3 border-b border-rule pb-4">
      <div>
        <h1 className="text-xl font-semibold text-graphite-900">{title}</h1>
        {subtitle && <p className="mt-1 text-sm text-graphite-500">{subtitle}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

export function Card({ title, actions, children, className, padded = true }: { title?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string; padded?: boolean }) {
  return (
    <section className={cls("rounded-md border border-rule bg-white", className)}>
      {(title || actions) && (
        <header className="flex items-center justify-between gap-2 border-b border-rule px-4 py-2.5">
          <h2 className="text-sm font-semibold text-graphite-900">{title}</h2>
          {actions && <div className="flex items-center gap-2">{actions}</div>}
        </header>
      )}
      <div className={padded ? "p-4" : ""}>{children}</div>
    </section>
  );
}

export function Grid({ children, cols = 2 }: { children: ReactNode; cols?: 2 | 3 | 4 }) {
  const c = { 2: "lg:grid-cols-2", 3: "lg:grid-cols-3", 4: "md:grid-cols-2 xl:grid-cols-4" }[cols];
  return <div className={cls("grid grid-cols-1 gap-4", c)}>{children}</div>;
}

export function DefList({ items }: { items: [string, ReactNode][] }) {
  return (
    <dl className="grid grid-cols-1 gap-x-6 gap-y-2 sm:grid-cols-2">
      {items.map(([k, v]) => (
        <div key={k} className="flex flex-col border-b border-table-100 pb-1.5">
          <dt className="text-xs text-graphite-500">{k}</dt>
          <dd className="text-sm text-graphite-900">{v ?? "—"}</dd>
        </div>
      ))}
    </dl>
  );
}

/* ---------- controls ---------- */

type BtnVariant = "primary" | "secondary" | "ghost" | "danger";

export function Button({ variant = "secondary", className, children, ...rest }: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: BtnVariant }) {
  const v: Record<BtnVariant, string> = {
    primary: "bg-steel-700 text-white hover:bg-steel-800 border-steel-700",
    secondary: "bg-white text-graphite-900 hover:bg-table-50 border-graphite-300",
    ghost: "bg-transparent text-steel-700 hover:bg-steel-50 border-transparent",
    danger: "bg-white text-alert-700 hover:bg-alert-50 border-alert-600",
  };
  return (
    <button
      type="button"
      {...rest}
      className={cls(
        "inline-flex h-8 items-center gap-1.5 rounded border px-3 text-sm font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-50",
        v[variant],
        className,
      )}
    >
      {children}
    </button>
  );
}

export function Field({ label, hint, children, error }: { label: string; hint?: string; children: (id: string) => ReactNode; error?: string | null }) {
  const id = useId();
  return (
    <div className="flex flex-col gap-1">
      <label htmlFor={id} className="text-xs font-medium text-graphite-700">
        {label}
      </label>
      {children(id)}
      {hint && <p className="text-xs text-graphite-500">{hint}</p>}
      {error && <p className="text-xs text-alert-700">{error}</p>}
    </div>
  );
}

const inputCls = "h-8 w-full rounded border border-graphite-300 bg-white px-2 text-sm text-graphite-900 placeholder:text-graphite-400 focus:border-steel-600 focus:outline-none";

export function Input(props: InputHTMLAttributes<HTMLInputElement>) {
  return <input {...props} className={cls(inputCls, props.className)} />;
}

export function Textarea(props: TextareaHTMLAttributes<HTMLTextAreaElement>) {
  return <textarea rows={3} {...props} className={cls(inputCls, "h-auto py-1.5", props.className)} />;
}

export function Select({ options, placeholder, ...rest }: SelectHTMLAttributes<HTMLSelectElement> & { options: { value: string; label: string }[]; placeholder?: string }) {
  return (
    <select {...rest} className={cls(inputCls, "pr-6", rest.className)}>
      {placeholder !== undefined && <option value="">{placeholder}</option>}
      {options.map((o) => (
        <option key={o.value} value={o.value}>
          {o.label}
        </option>
      ))}
    </select>
  );
}

export function Checkbox({ label, checked, onChange }: { label: string; checked: boolean; onChange: (v: boolean) => void }) {
  return (
    <label className="inline-flex items-center gap-2 text-sm text-graphite-700">
      <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} className="h-4 w-4 accent-steel-700" />
      {label}
    </label>
  );
}

/** Simple labelled form row helpers bound to a state object. */
export function TextField({ label, value, onChange, type = "text", required, hint, placeholder }: { label: string; value: string; onChange: (v: string) => void; type?: string; required?: boolean; hint?: string; placeholder?: string }) {
  return (
    <Field label={label + (required ? " *" : "")} hint={hint}>
      {(id) => <Input id={id} type={type} value={value} required={required} placeholder={placeholder} onChange={(e) => onChange(e.target.value)} />}
    </Field>
  );
}

export function SelectField({ label, value, onChange, options, placeholder, required }: { label: string; value: string; onChange: (v: string) => void; options: { value: string; label: string }[]; placeholder?: string; required?: boolean }) {
  return (
    <Field label={label + (required ? " *" : "")}>
      {(id) => <Select id={id} value={value} required={required} placeholder={placeholder} options={options} onChange={(e) => onChange(e.target.value)} />}
    </Field>
  );
}

/* ---------- feedback ---------- */

export function Loading({ label = "Loading…" }: { label?: string }) {
  return (
    <div className="flex items-center gap-2 py-6 text-sm text-graphite-500" role="status">
      <span className="h-3 w-3 animate-spin rounded-full border-2 border-graphite-300 border-t-steel-600" />
      {label}
    </div>
  );
}

export function ErrorNote({ error }: { error: string | null | undefined }) {
  if (!error) return null;
  return (
    <div role="alert" className="my-2 flex items-start gap-2 rounded border border-alert-600/40 bg-alert-50 px-3 py-2 text-sm text-alert-700">
      <span aria-hidden className="font-bold">!</span>
      <span>{error}</span>
    </div>
  );
}

export function Notice({ tone = "info", children }: { tone?: "info" | "warning" | "success"; children: ReactNode }) {
  const t = {
    info: "border-steel-100 bg-steel-50 text-steel-800",
    warning: "border-amber-600/40 bg-amber-50 text-amber-700",
    success: "border-good-700/30 bg-good-50 text-good-700",
  }[tone];
  const icon = { info: "i", warning: "▲", success: "✓" }[tone];
  return (
    <div className={cls("my-2 flex items-start gap-2 rounded border px-3 py-2 text-sm", t)}>
      <span aria-hidden className="font-bold">{icon}</span>
      <div>{children}</div>
    </div>
  );
}

export function Empty({ children = "No records to show." }: { children?: ReactNode }) {
  return <p className="py-6 text-center text-sm text-graphite-500">{children}</p>;
}

/* ---------- status ---------- */

const GOOD = ["ACTIVE", "APPROVED", "COMPLETED", "PUBLISHED", "APPLIED", "VALIDATED", "CURRENT", "GRANTED", "VERIFIED", "OPEN_OK"];
const WARN = ["DUPLICATE_REVIEW", "WAITING_LIST", "SUBMITTED", "REQUESTED", "UNDER_REVIEW", "DRAFT", "PENDING", "HOLD", "REPEAT", "OPEN", "RECEIVED", "VERIFYING", "IN_PROGRESS", "EXTENDED", "LEAVE"];
const BAD = ["REJECTED", "CANCELLED", "WITHDRAWN", "MERGED", "REFUSED", "LOCKED", "OVERDUE"];

export function StatusPill({ value, label }: { value: string | null | undefined; label?: string }) {
  if (!value) return <span className="text-graphite-400">—</span>;
  const v = value.toUpperCase();
  const tone = GOOD.includes(v)
    ? "bg-good-50 text-good-700 border-good-700/25"
    : WARN.includes(v)
      ? "bg-amber-50 text-amber-700 border-amber-600/30"
      : BAD.includes(v)
        ? "bg-alert-50 text-alert-700 border-alert-600/30"
        : "bg-table-100 text-graphite-700 border-rule";
  return <span className={cls("inline-flex items-center whitespace-nowrap rounded border px-1.5 py-0.5 text-xs font-medium", tone)}>{label ?? humanise(value)}</span>;
}

export function ChildId({ id, studentId, large }: { id: string; studentId?: string; large?: boolean }) {
  const inner = <span className={cls("child-id whitespace-nowrap", large ? "text-2xl font-semibold text-navy-900" : "text-[13px] text-steel-800")}>{id}</span>;
  return studentId ? (
    <Link to={`/students/${studentId}`} className="hover:underline">
      {inner}
    </Link>
  ) : (
    inner
  );
}

export function DemoTag() {
  return <span className="rounded border border-amber-600/40 bg-amber-50 px-1 text-[10px] font-semibold tracking-wide text-amber-700">DEMO</span>;
}

/* ---------- modal & tabs ---------- */

export function Modal({ open, title, onClose, children, footer, wide }: { open: boolean; title: string; onClose: () => void; children: ReactNode; footer?: ReactNode; wide?: boolean }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    ref.current?.querySelector<HTMLElement>("input,select,textarea,button")?.focus();
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-navy-950/40 p-6" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div ref={ref} role="dialog" aria-modal="true" aria-label={title} className={cls("mt-10 w-full rounded-md bg-white shadow-xl", wide ? "max-w-4xl" : "max-w-xl")}>
        <header className="flex items-center justify-between border-b border-rule px-5 py-3">
          <h2 className="text-base font-semibold">{title}</h2>
          <button type="button" onClick={onClose} aria-label="Close" className="text-graphite-500 hover:text-graphite-900">
            ✕
          </button>
        </header>
        <div className="max-h-[70vh] overflow-y-auto px-5 py-4">{children}</div>
        {footer && <footer className="flex justify-end gap-2 border-t border-rule px-5 py-3">{footer}</footer>}
      </div>
    </div>
  );
}

/** The requested tab if it is visible to this user, otherwise the first visible one. */
export function visibleTab<T extends string>(requested: string | null, tabs: { id: T; hidden?: boolean }[]): T {
  const shown = tabs.filter((t) => !t.hidden);
  return (shown.find((t) => t.id === requested) ?? shown[0] ?? tabs[0]).id;
}

export function Tabs<T extends string>({ tabs, value, onChange }: { tabs: { id: T; label: string; hidden?: boolean }[]; value: T; onChange: (t: T) => void }) {
  return (
    <div role="tablist" className="mb-4 flex flex-wrap gap-0.5 border-b border-rule">
      {tabs
        .filter((t) => !t.hidden)
        .map((t) => (
          <button
            key={t.id}
            role="tab"
            type="button"
            aria-selected={value === t.id}
            onClick={() => onChange(t.id)}
            className={cls(
              "-mb-px border-b-2 px-3 py-2 text-sm",
              value === t.id ? "border-steel-700 font-semibold text-steel-800" : "border-transparent text-graphite-500 hover:text-graphite-900",
            )}
          >
            {t.label}
          </button>
        ))}
    </div>
  );
}

export function Segmented<T extends string>({ options, value, onChange, label }: { options: { id: T; label: string }[]; value: T; onChange: (v: T) => void; label: string }) {
  return (
    <div role="radiogroup" aria-label={label} className="inline-flex rounded border border-graphite-300 bg-white p-0.5">
      {options.map((o) => (
        <button
          key={o.id}
          type="button"
          role="radio"
          aria-checked={value === o.id}
          onClick={() => onChange(o.id)}
          className={cls("rounded px-2.5 py-1 text-xs font-medium", value === o.id ? "bg-navy-900 text-white" : "text-graphite-700 hover:bg-table-50")}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

export function FilterBar({ children }: { children: ReactNode }) {
  return <div className="mb-4 flex flex-wrap items-end gap-3 rounded-md border border-rule bg-table-50 px-3 py-2.5">{children}</div>;
}
