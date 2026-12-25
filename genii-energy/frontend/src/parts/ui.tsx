import { AlertTriangle, CheckCircle2, ChevronDown, CircleAlert, Info, LoaderCircle, X } from 'lucide-react'
import { createContext, useCallback, useContext, useEffect, useRef, useState, type ButtonHTMLAttributes, type ReactNode } from 'react'
import { num, unit } from '../lib/format'
import type { Column, Kpi } from '../lib/types'

export type Tone = 'neutral' | 'info' | 'good' | 'warning' | 'critical'
const ICONS = { good: CheckCircle2, warning: AlertTriangle, critical: CircleAlert, info: Info, neutral: Info }

export function Button({ kind = 'plain', busy = false, icon, children, ...rest }: ButtonHTMLAttributes<HTMLButtonElement> & { kind?: 'primary' | 'plain' | 'quiet' | 'danger'; busy?: boolean; icon?: ReactNode }) {
  return <button type="button" {...rest} className={`btn ${kind} ${rest.className ?? ''}`} disabled={rest.disabled || busy}>{busy ? <LoaderCircle size={15} className="spin" /> : icon}{children}</button>
}
export function IconButton({ label, children, ...rest }: ButtonHTMLAttributes<HTMLButtonElement> & { label: string }) {
  return <button type="button" {...rest} className={`icon-btn ${rest.className ?? ''}`} aria-label={label} title={label}>{children}</button>
}

export function Badge({ tone = 'neutral', children, title }: { tone?: Tone; children: ReactNode; title?: string }) {
  const Icon = tone === 'neutral' ? null : ICONS[tone]
  return <span className={`badge ${tone}`} title={title}>{Icon && <Icon size={12} />}{children}</span>
}
export function Note({ tone = 'info', children, action }: { tone?: Tone; children: ReactNode; action?: ReactNode }) {
  const Icon = ICONS[tone]
  return <div className={`note ${tone}`} role={tone === 'critical' ? 'alert' : undefined}><Icon size={16} /><div>{children}</div>{action}</div>
}

export function Panel({ title, side, children, className = '', flush = false }: { title?: ReactNode; side?: ReactNode; children: ReactNode; className?: string; flush?: boolean }) {
  return <section className={`panel ${flush ? 'flush' : ''} ${className}`}>{(title || side) && <header><h2>{title}</h2><span className="grow" />{side}</header>}<div className="panel-body">{children}</div></section>
}

export function Tabs<T extends string>({ value, onChange, options, label }: { value: T; onChange: (v: T) => void; options: { value: T; label: ReactNode; hint?: string }[]; label: string }) {
  return (
    <div className="tabs" role="tablist" aria-label={label}>
      {options.map((o) => <button key={o.value} type="button" role="tab" aria-selected={o.value === value} title={o.hint} onClick={() => onChange(o.value)}>{o.label}</button>)}
    </div>
  )
}
export function Segments<T extends string>({ value, onChange, options, label }: { value: T; onChange: (v: T) => void; options: { value: T; label: ReactNode; hint?: string }[]; label: string }) {
  return <div className="segments" role="radiogroup" aria-label={label}>{options.map((o) => <button key={o.value} type="button" role="radio" aria-checked={o.value === value} title={o.hint} onClick={() => onChange(o.value)}>{o.label}</button>)}</div>
}

export function Empty({ title, children, action }: { title: string; children?: ReactNode; action?: ReactNode }) {
  return <div className="empty"><h3>{title}</h3>{children && <p>{children}</p>}{action}</div>
}
export const Loading = ({ what = 'Loading' }: { what?: string }) => <div className="loading"><LoaderCircle size={16} className="spin" />{what}…</div>
export function Failed({ error }: { error: unknown }) {
  return error ? <Note tone="critical">{error instanceof Error ? error.message : String(error)}</Note> : null
}

export function Value({ value, unit: u, big = false }: { value: unknown; unit?: string; big?: boolean }) {
  const pound = u === 'GBP'
  return <span className={big ? 'value big' : 'value'}>{pound && typeof value === 'number' && '£'}{num(value)}{u && !pound && <small>{unit(u)}</small>}</span>
}
export function Tile({ kpi }: { kpi: Kpi }) {
  const Icon = kpi.tone === 'neutral' ? null : ICONS[kpi.tone]
  return <div className={`tile ${kpi.tone}`} title={kpi.note || undefined}><span className="tile-label">{Icon && <Icon size={13} />}{kpi.label}</span><Value value={kpi.value} unit={kpi.unit} big />{kpi.note && <span className="tile-note">{kpi.note}</span>}</div>
}

export function DataTable({ columns, rows, onRow, marked, max = 200 }: { columns: Column[]; rows: Record<string, unknown>[]; onRow?: (row: Record<string, unknown>) => void; marked?: string | null; max?: number }) {
  const [sort, setSort] = useState<{ key: string; down: boolean } | null>(null)
  const [all, setAll] = useState(false)
  const numeric = (c: Column) => rows.some((r) => typeof r[c.key] === 'number') && !rows.some((r) => typeof r[c.key] === 'string')
  let list = rows
  if (sort) list = [...rows].sort((a, b) => {
    const [x, y] = [a[sort.key], b[sort.key]]
    const d = typeof x === 'number' && typeof y === 'number' ? x - y : String(x ?? '').localeCompare(String(y ?? ''))
    return sort.down ? -d : d
  })
  const seen = all ? list : list.slice(0, max)
  return (
    <div className="scroll">
      <table className="grid">
        <thead><tr>{columns.map((c) => <th key={c.key} className={numeric(c) ? 'n' : ''} aria-sort={sort?.key === c.key ? (sort.down ? 'descending' : 'ascending') : undefined}>
          <button type="button" onClick={() => setSort({ key: c.key, down: sort?.key === c.key ? !sort.down : numeric(c) })}>{c.label}{c.unit && <small>{unit(c.unit)}</small>}</button></th>)}</tr></thead>
        <tbody>{seen.map((r, i) => <tr key={i} className={`${onRow ? 'pick' : ''} ${marked && r.id === marked ? 'on' : ''}`} tabIndex={onRow ? 0 : undefined} onClick={onRow && (() => onRow(r))} onKeyDown={onRow && ((e) => e.key === 'Enter' && onRow(r))}>
          {columns.map((c) => { const v = r[c.key]; const above = c.limit !== null && typeof v === 'number' && v > c.limit; return <td key={c.key} className={`${numeric(c) ? 'n' : ''} ${above ? 'above' : ''} ${typeof v === 'string' && v.length > 60 ? 'wrap' : ''}`} title={above ? `Above the limit of ${num(c.limit)}` : undefined}>{above && <CircleAlert size={12} />}{cell(v)}</td> })}</tr>)}</tbody>
      </table>
      {rows.length === 0 && <p className="muted pad">No rows</p>}
      {seen.length < rows.length && <Button kind="quiet" onClick={() => setAll(true)}>Show all {rows.length.toLocaleString('en-GB')} rows</Button>}
    </div>
  )
}
const cell = (v: unknown): ReactNode => (Array.isArray(v) ? v.join(', ') : v !== null && typeof v === 'object' ? JSON.stringify(v) : num(v))

export function Fold({ title, children, open = false, count }: { title: ReactNode; children: ReactNode; open?: boolean; count?: number }) {
  return <details className="fold" open={open}><summary><ChevronDown size={14} />{title}{count !== undefined && <span className="count">{count}</span>}</summary><div>{children}</div></details>
}

export function Dialog({ title, onClose, children, wide = false, foot }: { title: string; onClose: () => void; children: ReactNode; wide?: boolean; foot?: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const d = ref.current
    if (d && !d.open) d.showModal()
  }, [])
  return (
    <dialog ref={ref} className={wide ? 'dialog wide' : 'dialog'} onClose={onClose} onCancel={onClose} aria-label={title}>
      <header><h2>{title}</h2><IconButton label="Close" onClick={onClose}><X size={16} /></IconButton></header>
      <div className="dialog-body">{children}</div>
      {foot && <footer>{foot}</footer>}
    </dialog>
  )
}

export function Field({ label, hint, error, children, unit: u }: { label: ReactNode; hint?: ReactNode; error?: string; children: ReactNode; unit?: string }) {
  return <label className="field"><span className="field-label">{label}{u && <small>{unit(u)}</small>}</span>{children}{hint && <span className="field-hint">{hint}</span>}{error && <span className="field-error">{error}</span>}</label>
}

// --- Messages in the corner ---

type Toast = { id: number; tone: Tone; text: string }
const Say = createContext<(text: string, tone?: Tone) => void>(() => undefined)
export const useSay = () => useContext(Say)
/** Says what went wrong. For use as `onError` of a mutation. */
export function useComplain() {
  const say = useSay()
  return useCallback((e: unknown) => say(e instanceof Error ? e.message : String(e), 'critical'), [say])
}
export function Toasts({ children }: { children: ReactNode }) {
  const [list, setList] = useState<Toast[]>([])
  const next = useRef(1)
  const drop = (id: number) => setList((l) => l.filter((t) => t.id !== id))
  const say = useCallback((text: string, tone: Tone = 'info') => {
    const id = next.current++
    setList((l) => [...l.slice(-3), { id, tone, text }])
    window.setTimeout(() => drop(id), tone === 'critical' ? 12_000 : 5000)
  }, [])
  return <Say value={say}>{children}<div className="toasts" role="status">{list.map((t) => <div key={t.id} className={`toast ${t.tone}`}><span>{t.text}</span><IconButton label="Dismiss" onClick={() => drop(t.id)}><X size={14} /></IconButton></div>)}</div></Say>
}
