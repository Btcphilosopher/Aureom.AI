import { createContext, useCallback, useContext, useEffect, useId, useRef, useState, type ReactNode } from 'react'
import { useSearchParams } from 'react-router-dom'
import { useI18n, type UiKey } from '../i18n'
import { ApiError, useApi, useSend } from '../lib/api'
import { useCan } from '../lib/session'

/* ---- status: colour, icon and word together ---- */
const GOOD = 'ACTIVE VERIFIED SETTLED APPROVED COMPLETED POSTED PAID REPAID DONE OK MATCHED EXPLAINED CLEAR FALSE_POSITIVE OPEN_ACCOUNT ISSUED DISBURSED VALIDATED EXPORTED APPROVE RESOLVED MITIGATED LOW'
const BAD = 'FAILED REJECTED BREACH BLOCKED OVERDUE DECLINED CONFIRMED PROHIBITED CRITICAL WRITTEN_OFF LOCKED DECLINE UNMATCHED DEFAULT HIGH'
const WARN = 'PENDING PENDING_APPROVAL IN_APPROVAL HELD WARNING IN_REVIEW UNVERIFIED EXPIRED POTENTIAL_MATCH OPEN INVESTIGATING PARTIAL REFER MEDIUM FROZEN DORMANT RETURNED UNASSESSED REPORTED SUBMITTED ASSESSED DUE'
const tones = new Map([...GOOD.split(' ').map(s => [s, 'good'] as const), ...BAD.split(' ').map(s => [s, 'bad'] as const), ...WARN.split(' ').map(s => [s, 'warn'] as const)])
const ICONS = { good: 'M2.500 6.500l2.500 2.500 5-6', bad: 'M3 3l6 6M9 3l-6 6', warn: 'M6 2v5M6 9.500v.2', idle: 'M3 6h6' }
export type Tone = keyof typeof ICONS

export function Status({ code, tone, children }: { code?: string | null; tone?: Tone; children?: ReactNode }) {
  const { v } = useI18n()
  const kind = tone ?? tones.get(code ?? '') ?? 'idle'
  return (
    <span className={`status ${kind}`}>
      <svg viewBox="0 0 12 12" aria-hidden><path d={ICONS[kind]} /></svg>
      {children ?? v(code)}
    </span>
  )
}

/* ---- notices ---- */
const Toasts = createContext<(text: string, bad?: boolean) => void>(() => {})
export const useToast = () => useContext(Toasts)
export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<{ id: number; text: string; bad?: boolean }[]>([])
  const next = useRef(0)
  const add = useCallback((text: string, bad?: boolean) => {
    const id = ++next.current
    setItems(x => [...x.slice(-3), { id, text, bad }])
    setTimeout(() => setItems(x => x.filter(i => i.id !== id)), bad ? 9000 : 5000)
  }, [])
  return (
    <Toasts.Provider value={add}>
      {children}
      <div className="toasts" role="status" aria-live="polite">
        {items.map(i => (
          <div key={i.id} className={i.bad ? 'toast bad' : 'toast'}>
            {i.text}
            <button className="x" aria-label="×" onClick={() => setItems(x => x.filter(j => j.id !== i.id))}>×</button>
          </div>
        ))}
      </div>
    </Toasts.Provider>
  )
}

export function ErrorNote({ error }: { error: unknown }) {
  const { t, f, v } = useI18n()
  if (!error) return null
  const e = error instanceof ApiError ? error : new ApiError(0, 'INTERNAL', String((error as Error).message ?? error))
  const d = e.details ?? {}
  const extra: string[] = []
  if (d.available !== undefined) extra.push(`${f('available')}: ${d.available}`)
  if (d.limit !== undefined) extra.push(`${f('limit')}: ${typeof d.limit === 'string' ? v(d.limit) : d.limit}`)
  if (d.maximum !== undefined) extra.push(`${f('maximum')}: ${d.maximum}`)
  if (Array.isArray(d.failed)) extra.push(d.failed.map((x: string) => v(x)).join(', '))
  if (Array.isArray(d.missing)) extra.push(d.missing.map((x: string) => v(x)).join(', '))
  if (Array.isArray(d.errors)) extra.push(d.errors.slice(0, 5).map((x: any) => `${t('line')} ${x.line}: ${v(x.error ?? x.code)}`).join('; '))
  return (
    <div className="error" role="alert">
      <strong>{e.message}</strong>
      {extra.length > 0 && <span>{extra.join(' · ')}</span>}
      {e.requestId && e.status >= 500 && <small>{t('requestId')}: {e.requestId}</small>}
    </div>
  )
}

/* ---- states of a query ---- */
type Render = (data: any) => ReactNode
interface Query { data: any; error: unknown; isPending?: boolean; isPlaceholderData?: boolean }
/** Shows data once it has arrived: either of a query that the caller holds, or of the given path. */
export function Load(p: { children: Render } & ({ of: Query; path?: undefined } | { of?: undefined; path: string; options?: { refetchInterval?: number } })) {
  return p.path === undefined ? <Loaded of={p.of}>{p.children}</Loaded> : <LoadPath {...p} />
}
function LoadPath({ path, options, children }: { path: string; options?: { refetchInterval?: number }; children: Render }) {
  return <Loaded of={useApi(path, options)}>{children}</Loaded>
}
function Loaded({ of, children }: { of: Query; children: Render }) {
  const { t } = useI18n()
  if (of.error) return <ErrorNote error={of.error} />
  if (of.data === undefined) return <div className="loading" role="status"><i /><i /><i /><span className="sr">{t('loading')}</span></div>
  return <div className={of.isPlaceholderData ? 'stale' : undefined}>{children(of.data)}</div>
}

/* ---- layout pieces ---- */
export function Page({ title, sub, actions, children }: { title: ReactNode; sub?: ReactNode; actions?: ReactNode; children: ReactNode }) {
  useEffect(() => {
    if (typeof title === 'string') document.title = `${title} · Bank Polski`
  }, [title])
  return (
    <div className="page">
      <header className="page-head">
        <div><h1>{title}</h1>{sub && <div className="sub">{sub}</div>}</div>
        {actions && <div className="actions">{actions}</div>}
      </header>
      {children}
    </div>
  )
}

export function Panel({ title, actions, children, flush }: { title?: ReactNode; actions?: ReactNode; children: ReactNode; flush?: boolean }) {
  return (
    <section className={flush ? 'panel flush' : 'panel'}>
      {(title || actions) && <header><h2>{title}</h2>{actions && <div className="actions">{actions}</div>}</header>}
      {children}
    </section>
  )
}

export const Grid = ({ cols = 2, children }: { cols?: 1 | 2 | 3 | 4; children: ReactNode }) => <div className={`grid g${cols}`}>{children}</div>

/** Tabs kept in the address, so that a view can be bookmarked and shared. */
export function Tabs({ tabs, name = 'tab' }: { tabs: { key: string; label: string; show?: boolean; body: () => ReactNode }[]; name?: string }) {
  const [params, set] = useSearchParams()
  const shown = tabs.filter(t => t.show !== false)
  const active = shown.find(t => t.key === params.get(name)) ?? shown[0]
  if (!active) return null
  return (
    <>
      <nav className="tabs" role="tablist">
        {shown.map(tab => (
          <button key={tab.key} role="tab" aria-selected={tab === active} onClick={() => set(p => { const n = new URLSearchParams(p); n.set(name, tab.key); return n }, { replace: true })}>
            {tab.label}
          </button>
        ))}
      </nav>
      <div role="tabpanel"><TabBody key={active.key} body={active.body} /></div>
    </>
  )
}

/** A component of its own, so that the hooks of one tab never mix with those of another. */
const TabBody = ({ body }: { body: () => ReactNode }) => body()

export function Modal({ title, onClose, children, wide }: { title: ReactNode; onClose: () => void; children: ReactNode; wide?: boolean }) {
  const ref = useRef<HTMLDialogElement>(null)
  const id = useId()
  const { t } = useI18n()
  useEffect(() => {
    const d = ref.current!
    if (!d.open) d.showModal()
    return () => d.close()
  }, [])
  return (
    <dialog ref={ref} className={wide ? 'wide' : undefined} aria-labelledby={id} onCancel={e => { e.preventDefault(); onClose() }}>
      <header><h2 id={id}>{title}</h2><button type="button" className="x" aria-label={t('close')} onClick={onClose}>×</button></header>
      {children}
    </dialog>
  )
}

/** A button that sends one change, after confirmation, and only for users who hold the permission. */
export function Action({ label, path, method, body, perm, confirm, danger, primary, small, onDone, disabled }: {
  label: string; path: string; method?: string; body?: unknown; perm?: string | string[]; confirm?: string; danger?: boolean; primary?: boolean; small?: boolean
  onDone?: (r: any) => void; disabled?: boolean
}) {
  const { t } = useI18n()
  const can = useCan()
  const { run, busy } = useSend()
  const toast = useToast()
  const [asking, setAsking] = useState(false)
  const [error, setError] = useState<unknown>(null)
  if (perm && !can(...[perm].flat())) return null
  const go = async () => {
    setError(null)
    try {
      const r = await run(path, body, method)
      setAsking(false)
      if (onDone) onDone(r)
      else toast(r?.status === 'IN_APPROVAL' || r?.approval ? t('sentForApproval') : t('done'))
    } catch (e) {
      if (asking) setError(e)
      else toast((e as Error).message, true)
    }
  }
  const cls = [danger && 'danger', primary && 'primary', small && 'small'].filter(Boolean).join(' ')
  return (
    <>
      <button type="button" className={cls} disabled={busy || disabled} onClick={e => { e.stopPropagation(); if (confirm) setAsking(true); else void go() }}>{label}</button>
      {asking && (
        <Modal title={label} onClose={() => setAsking(false)}>
          <p>{confirm}</p>
          <ErrorNote error={error} />
          <footer><button type="button" onClick={() => setAsking(false)}>{t('cancel')}</button><button type="button" className={danger ? 'danger' : 'primary'} disabled={busy} onClick={go}>{label}</button></footer>
        </Modal>
      )}
    </>
  )
}

export function Kpi({ label, value, previous, now, good, note, tone }: { label: string; value: ReactNode; previous?: string | null; now?: number; good?: 'up' | 'down' | null; note?: ReactNode; tone?: Tone }) {
  const { pct, t } = useI18n()
  const before = previous === null || previous === undefined ? NaN : Number(previous)
  const change = now !== undefined && before ? (now - before) / Math.abs(before) : NaN
  const better = good && Math.abs(change) > 0.0005 ? (change > 0) === (good === 'up') : null
  return (
    <div className="kpi">
      <span>{label}</span>
      <strong>{value}</strong>
      {Number.isFinite(change) && Math.abs(change) < 10 && <em className={better === null ? '' : better ? 'good' : 'bad'}>{change > 0 ? '▲' : change < 0 ? '▼' : '■'} {pct(Math.abs(change), 1)} <small>{t('vsPrevious')}</small></em>}
      {tone ? <Status tone={tone}>{note}</Status> : note && <em>{note}</em>}
    </div>
  )
}
export const Kpis = ({ children }: { children: ReactNode }) => <div className="kpis">{children}</div>
export type { UiKey }
