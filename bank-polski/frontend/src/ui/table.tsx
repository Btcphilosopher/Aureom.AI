import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { parseDate } from '../lib/format'
import { DateInput } from './date'
import { useI18n, type I18n } from '../i18n'
import { query, saveBlob, useApi } from '../lib/api'
import { ErrorNote, Status } from './basics'

export type ColType = 'text' | 'money' | 'pln' | 'num' | 'rate' | 'pct' | 'date' | 'time' | 'status' | 'val' | 'iban' | 'loc' | 'bool' | 'mono' | 'list' | 'compact' | 'dec2'
export interface Col { key: string; type?: ColType; label?: string; cur?: string; render?: (row: any) => ReactNode; link?: (row: any) => string | null }
/** "key", "key:type" or an object. The type is taken from the key where it is obvious. */
export type ColSpec = string | Col

const NUMERIC = new Set<ColType>(['money', 'pln', 'num', 'rate', 'pct', 'compact', 'dec2'])
const PLN_KEYS = /(_pln|^ecl|^ead|^rwa|^deposits|^loans|^exposure|^volume)$/

function infer(key: string): ColType {
  if (key === 'status' || key.endsWith('_status') || key === 'severity' || key === 'risk_class') return 'status'
  if (/(_on|_date|^date|^period_(from|to|end)|_run|^expires|^next_due)$/.test(key)) return 'date'
  if (/_at$/.test(key)) return 'time'
  if (/iban|^account$|^settlement_account$|^debtor_iban$/.test(key)) return 'iban'
  if (PLN_KEYS.test(key)) return 'pln'
  if (/^(amount|balance|available|held|net|vat|gross|limit|principal|outstanding|total_amount|notional|target|total|interest|opening|closing|closing_balance|debits|credits|fee|overdue_amount|undrawn|sell_amount|buy_amount|gross_loss|recovered|balance_after|value)$/.test(key)) return 'money'
  if (/rate$|^pd$|^lgd$|_pct$|ratio$|share$|^weight$|^coverage$|^margin$/.test(key)) return 'pct'
  if (/^(kind|rail|family|segment|category|sector|industry|frequency|side|channel|rating_view|direction|operation|purpose|priority|type|class|rule_code|component|due_diligence|scope|repayment_type)$/.test(key)) return 'val'
  if (/^(reference|number|txn_id|isin|code|username)$/.test(key)) return 'mono'
  return 'text'
}
export const parseCol = (c: ColSpec): Col => {
  if (typeof c !== 'string') return { ...c, type: c.type ?? (c.render ? 'text' : infer(c.key)) }
  const [key, type] = c.split(':')
  return { key, type: (type as ColType) ?? infer(key) }
}
export const cols = (spec: string, ...more: ColSpec[]): Col[] => [...spec.split(' ').filter(Boolean), ...more].map(parseCol)

export function show(i: I18n, col: Col, row: any): ReactNode {
  if (col.render) return col.render(row)
  const x = row[col.key]
  switch (col.type) {
    case 'money': return i.amount(x, row[col.cur ?? 'currency'] ?? 'PLN')
    case 'pln': return i.amount(x)
    case 'compact': return i.compact(x)
    case 'num': return i.num(x)
    case 'dec2': return i.num(x, 2)
    case 'rate': return i.rate(x)
    case 'pct': return i.pct(x)
    case 'date': return i.date(x)
    case 'time': return i.time(x)
    case 'status': return x ? <Status code={x} /> : '–'
    case 'val': return i.v(x)
    case 'iban': return <span className="mono">{i.iban(x)}</span>
    case 'mono': return x ? <span className="mono">{x}</span> : '–'
    case 'loc': return i.loc(row, col.key)
    case 'bool': return x ? i.t('yes') : i.t('no')
    case 'list': return (x ?? []).map((y: string) => i.v(y)).join(', ') || '–'
    default: return x === null || x === undefined || x === '' ? '–' : String(x)
  }
}
const label = (i: I18n, c: Col) => c.label ?? i.f(c.key)

export function Table({ columns, rows, link, onRow, empty, foot, selected, sortable = true, dense }: {
  columns: ColSpec[] | string; rows: any[]; link?: (row: any) => string; onRow?: (row: any) => void; empty?: ReactNode; foot?: ReactNode; selected?: (row: any) => boolean; sortable?: boolean; dense?: boolean
}) {
  const i = useI18n()
  const nav = useNavigate()
  const cs = useMemo(() => (typeof columns === 'string' ? cols(columns) : columns.map(parseCol)), [columns])
  const [sort, setSort] = useState<[string, 1 | -1] | null>(null)
  const sorted = useMemo(() => {
    if (!sort) return rows
    const [key, dir] = sort
    const type = cs.find(c => c.key === key)?.type
    return [...rows].sort((a, b) => {
      const [x, y] = type === 'loc' ? [i.loc(a, key), i.loc(b, key)] : [a[key], b[key]]
      if (x === y) return 0
      if (x === null || x === undefined) return 1
      if (y === null || y === undefined) return -1
      return dir * (NUMERIC.has(type!) ? Number(x) - Number(y) : String(x).localeCompare(String(y), i.lang))
    })
  }, [rows, sort, cs, i])
  if (rows.length === 0) return <div className="empty">{empty ?? i.t('nothingHere')}</div>
  const open = link ? (r: any) => nav(link(r)) : onRow
  return (
    <div className="table-wrap">
      <table className={dense ? 'dense' : undefined}>
        <thead>
          <tr>{cs.map(c => (
            <th key={c.key} className={NUMERIC.has(c.type!) ? 'n' : undefined} aria-sort={sort?.[0] === c.key ? (sort[1] === 1 ? 'ascending' : 'descending') : undefined}>
              {sortable && !c.render ? <button type="button" onClick={() => setSort(s => (s?.[0] === c.key ? (s[1] === 1 ? [c.key, -1] : null) : [c.key, 1]))}>{label(i, c)}{sort?.[0] === c.key && (sort[1] === 1 ? ' ↑' : ' ↓')}</button> : label(i, c)}
            </th>
          ))}</tr>
        </thead>
        <tbody>
          {sorted.map((r, n) => (
            <tr key={r.id ?? r.code ?? n} className={[open && 'click', selected?.(r) && 'selected'].filter(Boolean).join(' ') || undefined} onClick={open && (() => open(r))}>
              {cs.map((c, k) => {
                const to = c.link ? c.link(r) : k === 0 && link ? link(r) : null
                const cell = show(i, c, r)
                return <td key={c.key} className={NUMERIC.has(c.type!) ? (Number(r[c.key]) < 0 ? 'n neg' : 'n') : c.type === 'loc' ? 'wide' : undefined}>
                  {to ? <Link to={to} onClick={e => e.stopPropagation()}>{cell}</Link> : k === 0 && onRow ? <button type="button" className="link" onClick={e => { e.stopPropagation(); onRow(r) }}>{cell}</button> : cell}
                </td>
              })}
            </tr>
          ))}
        </tbody>
        {foot && <tfoot>{foot}</tfoot>}
      </table>
    </div>
  )
}

export function toCsv(i: I18n, cs: Col[], rows: any[]) {
  const cell = (x: unknown) => { const s = x === null || x === undefined ? '' : String(x); return /[;"\n]/.test(s) || /^[=+@]/.test(s) ? `"${s.replace(/^([=+@])/, "'$1").replaceAll('"', '""')}"` : s }
  const value = (c: Col, r: any) => (c.type === 'loc' ? i.loc(r, c.key) : c.type === 'val' || c.type === 'status' ? i.v(r[c.key]) : NUMERIC.has(c.type!) && i.lang === 'pl' ? String(r[c.key] ?? '').replace('.', ',') : r[c.key])
  const used = cs.filter(c => !c.render || c.key in (rows[0] ?? {}))
  return `﻿${[used.map(c => cell(label(i, c))), ...rows.map(r => used.map(c => cell(value(c, r))))].map(l => l.join(';')).join('\r\n')}`
}

export interface Filter { key: string; options: readonly (string | [string, string])[]; label?: string; initial?: string }

/** A server-side list: search, filters, paging and export of the shown rows. */
export function List({ path, columns, filters = [], search, dates, link, onRow, size = 50, fixed = {}, actions, empty, flat }: {
  path: string; columns: ColSpec[] | string; filters?: Filter[]; search?: string; dates?: boolean; link?: (r: any) => string; onRow?: (r: any) => void; size?: number
  fixed?: Record<string, unknown>; actions?: ReactNode; empty?: ReactNode; flat?: boolean
}) {
  const i = useI18n()
  const [text, setText] = useState('')
  const [q, setQ] = useState('')
  const [chosen, setChosen] = useState<Record<string, string>>(() => Object.fromEntries(filters.map(x => [x.key, x.initial ?? ''])))
  const [offset, setOffset] = useState(0)
  useEffect(() => {
    const h = setTimeout(() => { setQ(text.trim()); setOffset(0) }, 300)
    return () => clearTimeout(h)
  }, [text])
  const keep = Object.fromEntries(filters.filter(x => x.initial).map(x => [x.key, chosen[x.key]]))
  const params = new URLSearchParams(query({ ...fixed, ...chosen, q: search ? q : '', limit: size, offset }))
  for (const [k, val] of Object.entries(keep)) params.set(k, val) // an emptied filter with a server default must be sent
  const r = useApi(`${path}?${params}`)
  const rows: any[] = r.data ? (Array.isArray(r.data) ? r.data : r.data.items) : []
  const total: number = r.data ? (Array.isArray(r.data) ? r.data.length : r.data.total) : 0
  const cs = typeof columns === 'string' ? cols(columns) : columns.map(parseCol)
  const pick = (key: string, value: string) => { setChosen(c => ({ ...c, [key]: value })); setOffset(0) }
  const bar = search || filters.length > 0 || dates || actions
  const body = (
    <>
      {bar && (
        <div className="filters">
          {search && <input type="search" placeholder={search} aria-label={search} value={text} onChange={e => setText(e.target.value)} />}
          {filters.map(x => (
            <label key={x.key}><span>{x.label ?? i.f(x.key)}</span>
              <select value={chosen[x.key]} onChange={e => pick(x.key, e.target.value)}>
                <option value="">{i.t('all')}</option>
                {x.options.map(o => (Array.isArray(o) ? <option key={o[0]} value={o[0]}>{o[1]}</option> : <option key={o as string} value={o as string}>{i.v(o as string)}</option>))}
              </select>
            </label>
          ))}
          {dates && ['date_from', 'date_to'].map(k => <label key={k}><span>{i.f(k)}</span><DateInput value={chosen[k] ?? ''} onChange={v => (v === '' || parseDate(v)) && pick(k, v)} /></label>)}
          <div className="actions">
            <button type="button" className="quiet" disabled={rows.length === 0} onClick={() => saveBlob(new Blob([toCsv(i, cs, rows)], { type: 'text/csv' }), `${path.split('/').filter(Boolean).join('-')}.csv`)}>{i.t('export')}</button>
            {actions}
          </div>
        </div>
      )}
      {r.error ? <ErrorNote error={r.error} /> : r.data === undefined ? <div className="loading"><i /><i /><i /></div> : (
        <div className={r.isPlaceholderData ? 'stale' : undefined}>
          <Table columns={cs} rows={rows} link={link} onRow={onRow} empty={empty} />
          {total > size && (
            <div className="pager">
              <span>{i.t('range', { from: i.num(offset + 1), to: i.num(Math.min(offset + size, total)), total: i.num(total) })}</span>
              <button type="button" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - size))}>{i.t('previous')}</button>
              <button type="button" disabled={offset + size >= total} onClick={() => setOffset(offset + size)}>{i.t('next')}</button>
            </div>
          )}
        </div>
      )}
    </>
  )
  return flat ? body : <section className="panel flush">{body}</section>
}

/** A definition list built with the same column descriptions as a table. */
export function Facts({ data, spec, columns = 2 }: { data: any; spec: ColSpec[] | string; columns?: 1 | 2 | 3 }) {
  const i = useI18n()
  const cs = typeof spec === 'string' ? cols(spec) : spec.map(parseCol)
  const unit = (c: Col) => (c.type === 'money' ? i.money(data[c.key], data[c.cur ?? 'currency'] ?? 'PLN') : c.type === 'pln' ? i.money(data[c.key]) : show(i, c, data))
  return <dl className={`facts c${columns}`}>{cs.map(c => <div key={c.key}><dt>{label(i, c)}</dt><dd>{c.link?.(data) ? <Link to={c.link(data)!}>{unit(c)}</Link> : unit(c)}</dd></div>)}</dl>
}
