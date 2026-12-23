import { useEffect, useId, useMemo, useRef, useState, type ReactNode } from 'react'
import { useI18n } from '../i18n'
import { ApiError, useApi, useSend } from '../lib/api'
import { parseDate, parseDecimal, percentToRatio } from '../lib/format'
import { useCan } from '../lib/session'
import { ErrorNote, Modal, useToast } from './basics'
import { DateInput } from './date'

export type FieldType = 'text' | 'textarea' | 'money' | 'decimal' | 'int' | 'percent' | 'date' | 'select' | 'bool' | 'customer' | 'account' | 'iban' | 'password' | 'file'
type Option = string | [string | number, string]
export interface Field {
  name: string; type?: FieldType; label?: string; required?: boolean; options?: readonly Option[]; value?: any; hint?: string; from?: string
  /** shown only when this holds */
  when?: (values: Record<string, any>) => boolean
  /** turns rows of `from` into options */
  as?: (row: any) => [string | number, string]
  /** extra query of a customer or account search */
  filter?: Record<string, string>; wide?: boolean; numeric?: boolean; max?: number; code?: boolean
}
export type Values = Record<string, any>

export const CURRENCIES = ['PLN', 'EUR', 'USD', 'GBP', 'CHF', 'JPY', 'SEK', 'NOK', 'DKK', 'CZK', 'HUF', 'CAD'] as const
export const F = (name: string, type: FieldType = 'text', more: Partial<Field> = {}): Field => ({ name, type, required: true, ...more })
export const O = (name: string, type: FieldType = 'text', more: Partial<Field> = {}): Field => ({ name, type, required: false, ...more })
export const currency = (more: Partial<Field> = {}) => F('currency', 'select', { options: CURRENCIES.map(c => [c, c] as [string, string]), value: 'PLN', ...more })

/** Text of the inputs → the request body. Returns the fields that are wrong. */
export function collect(fields: Field[], values: Values): { body: Values; wrong: Record<string, 'required' | 'badFormat'> } {
  const body: Values = {}
  const wrong: Record<string, 'required' | 'badFormat'> = {}
  for (const f of fields) {
    if (f.when && !f.when(values)) continue
    const raw = values[f.name]
    if (f.type === 'bool') { body[f.name] = !!raw; continue }
    const text = typeof raw === 'string' ? raw.trim() : raw
    if (text === '' || text === null || text === undefined) { if (f.required) wrong[f.name] = 'required'; continue }
    if (f.type === 'money' || f.type === 'decimal' || f.type === 'percent') {
      const d = parseDecimal(String(text), f.type === 'money')
      if (d === null || (f.type === 'money' && !/^-?\d+(\.\d{1,2})?$/.test(d))) wrong[f.name] = 'badFormat'
      else body[f.name] = f.type === 'percent' ? percentToRatio(d) : d
    } else if (f.type === 'date') {
      if (parseDate(String(text))) body[f.name] = parseDate(String(text))
      else wrong[f.name] = 'badFormat'
    } else if (f.type === 'int') {
      if (/^-?\d+$/.test(String(text))) body[f.name] = Number(text)
      else wrong[f.name] = 'badFormat'
    } else if (f.type === 'iban') body[f.name] = String(text).replace(/\s/g, '').toUpperCase()
    else body[f.name] = f.numeric ? Number(text) : text
  }
  return { body, wrong }
}

const TYPES: Record<string, 'required' | 'badFormat' | 'tooSmall' | 'tooLarge' | 'tooShort' | 'tooLong'> = {
  missing: 'required', greater_than: 'tooSmall', greater_than_equal: 'tooSmall', less_than: 'tooLarge', less_than_equal: 'tooLarge', string_too_short: 'tooShort', string_too_long: 'tooLong',
}

export function Form({ fields, path, method, submit, transform, onDone, submitLabel, cancel, children, initial, aside, resetAfter }: {
  fields: Field[]; path?: string | ((b: Values) => string); method?: string; submit?: (body: Values) => Promise<any>; transform?: (body: Values) => Values; onDone?: (result: any, body: Values) => void
  submitLabel?: string; cancel?: () => void; children?: (values: Values, set: (name: string, value: any) => void) => ReactNode; initial?: Values; aside?: ReactNode; resetAfter?: boolean
}) {
  const { t } = useI18n()
  const start = () => ({ ...Object.fromEntries(fields.map(f => [f.name, f.value ?? (f.type === 'bool' ? false : '')])), ...initial })
  const [values, setValues] = useState<Values>(start)
  const [wrong, setWrong] = useState<Record<string, string>>({})
  const [error, setError] = useState<unknown>(null)
  const { run, busy } = useSend()
  const [working, setWorking] = useState(false)
  const toast = useToast()
  const form = useRef<HTMLFormElement>(null)
  const set = (name: string, value: any) => { setValues(v => ({ ...v, [name]: value })); setWrong(({ [name]: _, ...rest }) => rest) }
  const fail = (w: Record<string, string>) => {
    setWrong(w)
    requestAnimationFrame(() => form.current?.querySelector<HTMLElement>('[aria-invalid=true]')?.focus())
  }
  const go = async () => {
    setError(null)
    const { body, wrong: w } = collect(fields, values)
    if (Object.keys(w).length) return fail(Object.fromEntries(Object.entries(w).map(([k, m]) => [k, t(m)])))
    const sent = transform ? transform(body) : body
    setWorking(true)
    try {
      const r = submit ? await submit(sent) : await run(typeof path === 'function' ? path(body) : path!, sent, method)
      if (resetAfter) setValues(start())
      if (onDone) onDone(r, sent)
      else toast(/APPROVAL/.test(r?.status ?? '') || r?.approval ? t('sentForApproval') : t('done'))
    } catch (e) {
      const bad = e instanceof ApiError && e.code === 'VALIDATION' && Array.isArray(e.details?.fields) ? e.details.fields : []
      const known = bad.filter((b: any) => fields.some(f => f.name === String(b.field).split('.')[0]))
      if (known.length) fail(Object.fromEntries(known.map((b: any) => [String(b.field).split('.')[0], t(TYPES[b.type] ?? 'badFormat')])))
      if (!known.length || known.length < bad.length) setError(e)
    } finally {
      setWorking(false)
    }
  }
  return (
    <form ref={form} noValidate onSubmit={e => { e.preventDefault(); e.stopPropagation(); void go() }}>
      <div className="fields">
        {fields.filter(f => !f.when || f.when(values)).map(f => <Input key={f.name} field={f} value={values[f.name]} error={wrong[f.name]} set={x => set(f.name, x)} values={values} />)}
      </div>
      {children?.(values, set)}
      <ErrorNote error={error} />
      <footer>
        {aside}
        {cancel && <button type="button" onClick={cancel}>{t('cancel')}</button>}
        <button className="primary" disabled={busy || working}>{submitLabel ?? t('save')}</button>
      </footer>
    </form>
  )
}

function Input({ field: f, value, error, set, values }: { field: Field; value: any; error?: string; set: (v: any) => void; values: Values }) {
  const i = useI18n()
  const id = useId()
  const source = useApi(f.from ?? null)
  const options: [string | number, string][] = useMemo(() => {
    if (f.from) return (Array.isArray(source.data) ? source.data : source.data?.items ?? []).map(f.as ?? ((r: any) => [r.code ?? r.id, i.loc(r)]))
    return (f.options ?? []).map(o => (typeof o === 'string' ? [o, i.v(o)] : [o[0], o[1]]))
  }, [f, source.data, i])
  const common = { id, 'aria-invalid': !!error, 'aria-describedby': error || f.hint ? `${id}-n` : undefined, required: f.required }
  let input: ReactNode
  switch (f.type) {
    case 'textarea': input = <textarea {...common} rows={4} value={value} maxLength={f.max} onChange={e => set(e.target.value)} />; break
    case 'select': input = (
      <select {...common} value={value} onChange={e => set(e.target.value)}>
        {(value === '' || !f.required) && <option value="">{f.required ? i.t('choose') : '–'}</option>}
        {options.map(([k, l]) => <option key={k} value={k}>{l}</option>)}
      </select>); break
    case 'bool': return <label className="check wide"><input type="checkbox" checked={!!value} onChange={e => set(e.target.checked)} /><span>{f.label ?? i.f(f.name)}{f.hint && <small>{f.hint}</small>}</span></label>
    case 'customer': case 'account': input = <Search field={f} value={value} set={set} common={common} values={values} />; break
    case 'file': input = <input {...common} type="file" accept=".csv,text/csv,text/plain" onChange={e => void e.target.files?.[0]?.text().then(set)} />; break
    case 'date': input = <DateInput {...common} value={value} onChange={set} />; break
    default: input = <input {...common} type={f.type === 'password' ? 'password' : 'text'} value={value} maxLength={f.max} autoComplete={f.type === 'password' ? 'new-password' : 'off'}
      inputMode={['money', 'decimal', 'percent'].includes(f.type!) ? 'decimal' : f.type === 'int' || f.code ? 'numeric' : undefined}
      className={['money', 'decimal', 'percent', 'int'].includes(f.type!) ? 'n' : f.type === 'iban' ? 'mono' : undefined}
      onChange={e => set(e.target.value)}
      onBlur={() => {
        if (f.type === 'money' && value) { const d = parseDecimal(value); if (d && /^-?\d+(\.\d{1,2})?$/.test(d)) set(i.num(d, 2).replace('−', '-')) }
        if (f.type === 'iban' && value) set(i.iban(value.replace(/\s/g, '').toUpperCase()))
      }} />
  }
  const suffix = f.type === 'percent' ? '%' : f.type === 'money' && values.currency ? values.currency : null
  return (
    <div className={f.wide || f.type === 'textarea' ? 'field wide' : 'field'}>
      <label htmlFor={id}>{f.label ?? i.f(f.name)}{!f.required && <small> ({i.t('optional')})</small>}</label>
      {suffix ? <div className="suffixed">{input}<span>{suffix}</span></div> : input}
      {error ? <small id={`${id}-n`} className="wrong">{error}</small> : f.hint && <small id={`${id}-n`}>{f.hint}</small>}
    </div>
  )
}

/** Search for a customer or an account while typing. The value is the id. */
function Search({ field: f, value, set, common }: { field: Field; value: any; set: (v: any) => void; common: any; values: Values }) {
  const i = useI18n()
  const [text, setText] = useState('')
  const [q, setQ] = useState('')
  const [open, setOpen] = useState(false)
  const [at, setAt] = useState(0)
  const [label, setLabel] = useState('')
  const isAccount = f.type === 'account'
  useEffect(() => { const h = setTimeout(() => setQ(text.trim()), 250); return () => clearTimeout(h) }, [text])
  const params = new URLSearchParams({ limit: '8', q, ...f.filter })
  const r = useApi(open ? `/${isAccount ? 'accounts' : 'customers'}?${params}` : null)
  const known = useApi(value && !label ? (isAccount ? `/accounts/${value}` : `/customers/${value}`) : null)
  const name = (x: any) => (isAccount ? `${i.iban(x.number)} · ${x.customer ?? x.name} · ${i.money(x.available ?? x.balance, x.currency)}` : `${x.display_name} · ${x.number}`)
  const items: any[] = open ? r.data?.items ?? [] : []
  const choose = (x: any) => { set(x.id); setLabel(name(x)); setText(''); setOpen(false) }
  return (
    <div className="search" onBlur={e => { if (!e.currentTarget.contains(e.relatedTarget)) setOpen(false) }}>
      <input {...common} role="combobox" aria-expanded={open} autoComplete="off" placeholder={i.t(isAccount ? 'findAccount' : 'findCustomer')}
        value={open ? text : value ? label || (known.data ? name(known.data) : '…') : text} onFocus={() => { setOpen(true); setAt(0) }}
        onChange={e => { setText(e.target.value); setOpen(true); setAt(0); if (value) { set(''); setLabel('') } }}
        onKeyDown={e => {
          if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); setAt(a => Math.max(0, Math.min(items.length - 1, a + (e.key === 'ArrowDown' ? 1 : -1)))) }
          if (e.key === 'Enter' && open && items[at]) { e.preventDefault(); choose(items[at]) }
          if (e.key === 'Escape' && open) { e.stopPropagation(); e.preventDefault(); setOpen(false) }
        }} />
      {open && (
        <ul role="listbox">
          {items.map((x, n) => <li key={x.id} role="option" aria-selected={n === at}><button type="button" tabIndex={-1} onMouseDown={e => { e.preventDefault(); choose(x) }}>{name(x)}</button></li>)}
          {r.data && items.length === 0 && <li className="none">{i.t('noMatch')}</li>}
        </ul>
      )}
    </div>
  )
}

/** A button that opens a form in a dialog. */
export function FormButton({ label, title, perm, wide, primary, small, danger, note, onDone, children, ...form }: {
  label: string; title?: string; perm?: string | string[]; wide?: boolean; primary?: boolean; small?: boolean; danger?: boolean; note?: ReactNode
} & Parameters<typeof Form>[0]) {
  const { t } = useI18n()
  const can = useCan()
  const toast = useToast()
  const [open, setOpen] = useState(false)
  if (perm && !can(...[perm].flat())) return null
  return (
    <>
      <button type="button" className={[primary && 'primary', small && 'small', danger && 'danger'].filter(Boolean).join(' ')} onClick={e => { e.stopPropagation(); setOpen(true) }}>{label}</button>
      {open && (
        <Modal title={title ?? label} wide={wide} onClose={() => setOpen(false)}>
          {note && <div className="note">{note}</div>}
          <Form {...form} cancel={() => setOpen(false)} onDone={(r, b) => {
            setOpen(false)
            if (onDone) onDone(r, b)
            else toast(/APPROVAL/.test(r?.status ?? '') || r?.approval ? t('sentForApproval') : t('done'))
          }}>{children}</Form>
        </Modal>
      )}
    </>
  )
}
