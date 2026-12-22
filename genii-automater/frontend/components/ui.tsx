import { useMutation } from '@tanstack/react-query'
import {
  AlertTriangle, Ban, Check, CircleCheck, CircleDashed, CircleX, Clock, Info, LoaderCircle, MessageCircleQuestion, PauseCircle, SkipForward, Stamp, Undo2, X,
} from 'lucide-react'
import {
  createContext, useCallback, useContext, useEffect, useId, useRef, useState, type ButtonHTMLAttributes, type ReactElement, type ReactNode,
} from 'react'
import { ApiError, useApi, useRefresh } from './api'
import { sentence } from './format'
import type { Me } from './types'

// --- who is signed in ---

export const useMe = () => useApi<Me>('/auth/me', { staleTime: 60_000 })
export function useCan() {
  const { data } = useMe()
  return (scope: string) => data?.scopes.includes(scope) ?? false
}

// --- short messages ---

type Toast = { id: number; text: string; kind: 'good' | 'critical' }
const ToastContext = createContext<(text: string, kind?: Toast['kind']) => void>(() => {})
export const useToast = () => useContext(ToastContext)

export function Toasts({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<Toast[]>([])
  const drop = (id: number) => setItems((all) => all.filter((t) => t.id !== id))
  const add = useCallback((text: string, kind: Toast['kind'] = 'good') => {
    const id = Date.now() + Math.random()
    setItems((all) => [...all.slice(-3), { id, text, kind }])
    setTimeout(() => drop(id), kind === 'critical' ? 12_000 : 5_000)
  }, [])
  return (
    <ToastContext.Provider value={add}>
      {children}
      <div className="toasts" role="status" aria-live="polite">
        {items.map((t) => (
          <div key={t.id} className="toast">
            {t.kind === 'good' ? <CircleCheck size={16} color="var(--good)" /> : <CircleX size={16} color="var(--critical)" />}
            <span className="grow wrap-any">{t.text}</span>
            <button className="btn quiet icon small" onClick={() => drop(t.id)} aria-label="Close"><X size={14} /></button>
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  )
}

/** An action against the server: says what happened and refreshes what it changed. */
export function useAction<A = void, R = unknown>(
  run: (arg: A) => Promise<R>, { done, refresh = [], then }: { done?: string | ((r: R) => string); refresh?: string[]; then?: (r: R, arg: A) => void } = {},
) {
  const toast = useToast()
  const reload = useRefresh()
  return useMutation<R, ApiError, A>({
    mutationFn: run,
    onSuccess: (r, arg) => {
      if (done) toast(typeof done === 'function' ? done(r) : done)
      if (refresh.length) void reload(...refresh)
      then?.(r, arg)
    },
    onError: (e) => toast(e.message, 'critical'),
  })
}

// --- controls ---

type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & { look?: 'primary' | 'danger' | 'quiet'; small?: boolean; icon?: ReactElement; busy?: boolean }
export function Button({ look, small, icon, busy, children, className = '', disabled, ...rest }: ButtonProps) {
  return (
    <button type="button" {...rest} disabled={disabled || busy} className={`btn ${look ?? ''} ${small ? 'small' : ''} ${children ? '' : 'icon'} ${className}`}>
      {busy ? <LoaderCircle size={15} className="spin" /> : icon}{children}
    </button>
  )
}

/** For things that cannot be taken back: the second press does it. */
export function ConfirmButton({ question, onConfirm, children, ...rest }: Omit<ButtonProps, 'onClick'> & { question: string; onConfirm: () => void }) {
  const [asking, setAsking] = useState(false)
  return (
    <>
      <Button {...rest} onClick={() => setAsking(true)}>{children}</Button>
      {asking && (
        <Dialog title={question} onClose={() => setAsking(false)}>
          <footer>
            <Button onClick={() => setAsking(false)}>Keep it</Button>
            <Button look="danger" onClick={() => { setAsking(false); onConfirm() }}>{typeof children === 'string' ? children : 'Continue'}</Button>
          </footer>
        </Dialog>
      )}
    </>
  )
}

export function Field({ label, hint, error, children }: { label: ReactNode; hint?: ReactNode; error?: ReactNode; children: (id: string) => ReactNode }) {
  const id = useId()
  return (
    <div className="field">
      <label htmlFor={id} id={`${id}-label`}>{label}</label>
      {children(id)}
      {hint && <span className="hint">{hint}</span>}
      {error && <span className="error" role="alert">{error}</span>}
    </div>
  )
}

export function TextField({ label, hint, error, value, onChange, ...rest }: {
  label: ReactNode; hint?: ReactNode; error?: ReactNode; value: string; onChange: (v: string) => void
} & Omit<React.InputHTMLAttributes<HTMLInputElement>, 'value' | 'onChange'>) {
  return (
    <Field label={label} hint={hint} error={error}>
      {(id) => <input id={id} className={`input ${error ? 'bad' : ''}`} value={value} onChange={(e) => onChange(e.target.value)} {...rest} />}
    </Field>
  )
}

export function Dialog({ title, onClose, wide, children }: { title: ReactNode; onClose: () => void; wide?: boolean; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null)
  const name = useId()
  useEffect(() => { if (!ref.current?.open) ref.current?.showModal() }, [])
  return (
    <dialog ref={ref} aria-labelledby={name} className={wide ? 'wide' : ''} onClose={onClose} onClick={(e) => e.target === ref.current && onClose()}>
      <header><h2 id={name}>{title}</h2><Button look="quiet" small icon={<X size={16} />} aria-label="Close" onClick={onClose} /></header>
      <div className="body">{children}</div>
    </dialog>
  )
}

export function Tabs<T extends string>({ value, onChange, options }: { value: T; onChange: (v: T) => void; options: [T, ReactNode][] }) {
  return (
    <div className="tabs" role="tablist">
      {options.map(([v, label]) => <button key={v} role="tab" aria-selected={v === value} onClick={() => onChange(v)}>{label}</button>)}
    </div>
  )
}

// --- structure ---

export function Page({ title, about, actions, children }: { title: ReactNode; about?: ReactNode; actions?: ReactNode; children: ReactNode }) {
  useEffect(() => { document.title = typeof title === 'string' ? `${title} · GENII AUTOMATER` : 'GENII AUTOMATER' }, [title])
  return (
    <div className="content">
      <div className="page-head">
        <div><h1>{title}</h1>{about && <p>{about}</p>}</div>
        {actions && <div className="row">{actions}</div>}
      </div>
      {children}
    </div>
  )
}

export function Panel({ title, actions, flush, attention, children }: { title?: ReactNode; actions?: ReactNode; flush?: boolean; attention?: boolean; children: ReactNode }) {
  return (
    <section className={`panel ${attention ? 'attention' : ''}`}>
      {title && <header><h2>{title}</h2>{actions}</header>}
      <div className={`body ${flush ? 'flush' : ''}`}>{children}</div>
    </section>
  )
}

export function Note({ kind = 'info', children }: { kind?: 'info' | 'warning' | 'critical' | 'good'; children: ReactNode }) {
  const icon = { info: <Info size={15} />, warning: <AlertTriangle size={15} color="var(--warning)" />, critical: <CircleX size={15} color="var(--critical)" />, good: <CircleCheck size={15} color="var(--good)" /> }[kind]
  return <div className={`note ${kind}`}>{icon}<div className="grow wrap-any">{children}</div></div>
}

export const Empty = ({ children }: { children: ReactNode }) => <div className="empty">{children}</div>
export const Loading = () => <div className="empty"><span className="row"><LoaderCircle size={16} className="spin" /> Loading</span></div>

/** Shows a request's three outcomes the same way everywhere. */
export function Loaded<T>({ query, children }: { query: { data?: T; error: ApiError | null; isPending: boolean }; children: (data: T) => ReactNode }) {
  if (query.data !== undefined) return <>{children(query.data)}</>
  if (query.error) return <div className="body" style={{ padding: 16 }}><Note kind="critical">{query.error.message}</Note></div>
  return <Loading />
}

export const Facts = ({ rows }: { rows: [ReactNode, ReactNode][] }) => (
  <dl className="facts">
    {rows.filter(([, v]) => v !== null && v !== undefined && v !== '' && v !== false).map(([k, v], i) => [<dt key={`k${i}`}>{k}</dt>, <dd key={`v${i}`}>{v}</dd>])}
  </dl>
)

// --- marks ---

const LEVELS = ['', 'Read', 'Prepare', 'Modify', 'Commit']
/** The permission level: the taller the bars, the greater the consequence. */
export function LevelMark({ level, bare }: { level: number; bare?: boolean }) {
  const text = `Level ${level}, ${LEVELS[level]}`
  return (
    <span className={`level l${level}`} title={text}>
      <i aria-hidden>{[1, 2, 3, 4].map((n) => <b key={n} className={n <= level ? 'on' : ''} />)}</i>
      {bare ? <span className="sr">{text}</span> : LEVELS[level]}
    </span>
  )
}

const STATES: Record<string, [string, string, ReactElement]> = {
  completed: ['good', 'Completed', <CircleCheck size={15} />],
  failed: ['critical', 'Failed', <CircleX size={15} />],
  running: ['active', 'Running', <LoaderCircle size={15} className="spin" />],
  pending: ['quiet', 'Queued', <CircleDashed size={15} />],
  waiting: ['warning', 'Waiting for a person', <Clock size={15} />],
  waiting_approval: ['warning', 'Needs approval', <Stamp size={15} />],
  waiting_input: ['warning', 'Needs an answer', <MessageCircleQuestion size={15} />],
  paused: ['quiet', 'Paused', <PauseCircle size={15} />],
  cancelled: ['quiet', 'Stopped', <Ban size={15} />],
  rejected: ['serious', 'Rejected', <Ban size={15} />],
  skipped: ['quiet', 'Skipped', <SkipForward size={15} />],
  rolled_back: ['quiet', 'Undone', <Undo2 size={15} />],
  approved: ['good', 'Approved', <Check size={15} />],
  answered: ['good', 'Answered', <Check size={15} />],
  expired: ['quiet', 'Expired', <Clock size={15} />],
  verified: ['good', 'Working', <CircleCheck size={15} />],
  not_configured: ['warning', 'Not set up', <AlertTriangle size={15} />],
  unchecked: ['quiet', 'Not tried yet', <CircleDashed size={15} />],
  found: ['good', 'Found', <Check size={15} />],
  open: ['warning', 'Stays open', <CircleDashed size={15} />],
  mapped: ['good', 'From source', <Check size={15} />],
  review: ['warning', 'Check this', <AlertTriangle size={15} />],
  missing: ['critical', 'Missing', <CircleX size={15} />],
  conflict: ['serious', 'Sources disagree', <AlertTriangle size={15} />],
  attestation: ['warning', 'For a person', <Stamp size={15} />],
  optional_blank: ['quiet', 'Left empty', <CircleDashed size={15} />],
  not_applicable: ['quiet', 'Does not apply', <CircleDashed size={15} />],
}
export function State({ value, bare }: { value: string; bare?: boolean }) {
  const [kind, text, icon] = STATES[value] ?? ['quiet', sentence(value), <CircleDashed size={15} />]
  return <span className={`badge ${kind}`} title={bare ? text : undefined}>{icon}{bare ? <span className="sr">{text}</span> : text}</span>
}
