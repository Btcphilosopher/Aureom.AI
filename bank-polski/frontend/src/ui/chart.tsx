import { useEffect, useId, useRef, useState, type ReactNode } from 'react'
import { useI18n } from '../i18n'
import { Table } from './table'

// Checked with the palette validator for colour-blind separation and contrast on white. The order is fixed.
export const PALETTE = ['#2b62ad', '#c4283e', '#b07d10', '#0a8f78', '#8350b8']
// The same quantity has the same colour on every screen.
const FIXED: Record<string, number> = {
  total_assets: 2, customer_deposits: 0, loan_portfolio: 1, deposits: 0, loans: 1, cash: 2, equity: 3, net_interest_income: 0, net_fee_income: 2, trading_and_other: 3, operating_expenses: 0, impairment: 1,
  current_accounts: 0, savings: 2, term_deposits: 3, principal: 0, interest: 2, inflow: 0, outflow: 1, assets: 0, liabilities: 1,
}
export const colour = (key: string, index: number) => PALETTE[FIXED[key] ?? index]

type Unit = 'PLN' | 'COUNT' | 'RATIO' | 'PCT' | 'NUMBER' | 'RATE' | 'PRICE'
export interface ChartProps { data: any[]; x: string; series: string[]; type: 'line' | 'bar' | 'stacked' | 'hbar'; unit?: Unit; height?: number; label?: string; reference?: { value: number; name: string }; zero?: boolean; title?: ReactNode; currency?: string }

export function useUnits(unit: Unit, currency = 'PLN') {
  const i = useI18n()
  return {
    axis: (n: number) => (unit === 'RATIO' || unit === 'PCT' ? i.pct(n, Math.abs(n) < 0.1 && n !== 0 ? 1 : 0) : unit === 'RATE' ? i.num(n, 3) : unit === 'PRICE' ? i.num(n, Number.isInteger(n) ? 0 : 1) : i.compact(n)),
    full: (n: any) => (unit === 'PLN' ? i.money(n, currency) : unit === 'RATIO' || unit === 'PCT' ? i.pct(n) : unit === 'RATE' ? i.rate(n) : unit === 'PRICE' ? i.num(n, 2) : i.num(n)),
    short: (n: any) => (unit === 'PLN' ? i.compact(n, currency) : unit === 'RATIO' || unit === 'PCT' ? i.pct(n, 1) : unit === 'RATE' ? i.rate(n) : unit === 'PRICE' ? i.num(n, 2) : i.compact(n)),
  }
}

/** Round tick positions that cover the range. */
export function ticks(lo: number, hi: number, wanted = 4, whole = false): number[] {
  if (!(hi > lo)) hi = lo + (Math.abs(lo) || 1)
  const raw = (hi - lo) / wanted
  const mag = 10 ** Math.floor(Math.log10(raw))
  const step = Math.max([1, 2, 2.5, 5, 10].map(m => m * mag).find(s => s >= raw * 0.999)!, whole ? 1 : 0)
  const out: number[] = []
  for (let k = Math.floor(lo / step + 1e-9); k * step < hi + step * 0.999; k++) out.push(+(k * step).toPrecision(12))
  return out
}

function useWidth() {
  const ref = useRef<HTMLDivElement>(null)
  const [w, set] = useState(640)
  useEffect(() => {
    const o = new ResizeObserver(([e]) => set(Math.max(260, e.contentRect.width)))
    o.observe(ref.current!)
    return () => o.disconnect()
  }, [])
  return [ref, w] as const
}

export function Chart(p: ChartProps) {
  const i = useI18n()
  const [table, setTable] = useState(false)
  const isDate = (s: any) => /^\d{4}-\d{2}(-\d{2})?$/.test(String(s))
  const name = (s: any) => (isDate(s) ? i.shortDate(String(s)) : i.v(s))
  const units = useUnits(p.unit ?? 'PLN', p.currency)
  if (!p.data.length) return <div className="empty">{i.t('nothingHere')}</div>
  return (
    <figure className="chart">
      <div className="chart-head">
        {p.series.length > 1 && <ul className="legend">{p.series.map((s, n) => <li key={s}><i className={p.type === 'line' ? 'line' : ''} style={{ background: colour(s, n) }} />{i.f(s)}</li>)}</ul>}
        <button type="button" className="quiet small" aria-pressed={table} onClick={() => setTable(!table)}>{i.t(table ? 'showChart' : 'showTable')}</button>
      </div>
      {table ? <div className="chart-table"><Table dense sortable={false} rows={p.data} columns={[{ key: p.x, render: r => (isDate(r[p.x]) ? (String(r[p.x]).length === 7 ? i.shortDate(r[p.x]) : i.date(r[p.x])) : i.v(r[p.x])) }, ...p.series.map(s => ({ key: s, type: 'num' as const, render: (r: any) => units.full(r[s]) }))]} /></div>
        : p.type === 'hbar' ? <HBars {...p} name={name} units={units} /> : <Plot {...p} name={name} units={units} />}
    </figure>
  )
}
type Inner = ChartProps & { name: (s: any) => string; units: ReturnType<typeof useUnits> }

function Plot({ data, x, series, type, height = 230, reference, name, units, zero, label }: Inner) {
  const i = useI18n()
  const [ref, W] = useWidth()
  const [at, setAt] = useState<number | null>(null)
  const clip = useId()
  const H = height
  const val = (r: any, s: string) => Number(r[s] ?? 0)
  const isLine = type === 'line'
  let lo = Infinity, hi = -Infinity
  for (const r of data) {
    if (type === 'stacked') {
      const pos = series.reduce((a, s) => a + Math.max(0, val(r, s)), 0), neg = series.reduce((a, s) => a + Math.min(0, val(r, s)), 0)
      lo = Math.min(lo, neg); hi = Math.max(hi, pos)
    } else for (const s of series) if (r[s] !== null && r[s] !== undefined) { lo = Math.min(lo, val(r, s)); hi = Math.max(hi, val(r, s)) }
  }
  if (reference) { lo = Math.min(lo, reference.value); hi = Math.max(hi, reference.value) }
  if (!isLine || zero || (lo > 0 && lo < hi * 0.6)) { lo = Math.min(0, lo); hi = Math.max(0, hi) }
  const ty = ticks(lo, hi, 4, data.every(r => series.every(s => Number.isInteger(val(r, s)))))
  const [y0, y1] = [ty[0], ty.at(-1)!]
  const left = Math.max(...ty.map(v => units.axis(v).length)) * 6.6 + 12
  const box = { l: left, r: W - 12, t: 10, b: H - 24 }
  const Y = (v: number) => box.b - ((v - y0) / (y1 - y0 || 1)) * (box.b - box.t)
  const band = (box.r - box.l) / data.length
  const X = (n: number) => (isLine ? box.l + (data.length < 2 ? 0 : (n / (data.length - 1)) * (box.r - box.l)) : box.l + band * (n + 0.5))
  const every = Math.max(1, Math.ceil(data.length / Math.max(2, Math.floor((box.r - box.l) / (String(name(data[0][x])).length > 7 ? 92 : 62)))))
  const thick = Math.max(1.5, Math.min(24, type === 'stacked' || series.length === 1 ? band - 2 : (band * 0.8) / series.length - 2))
  const move = (cx: number) => {
    const b = ref.current!.getBoundingClientRect()
    const px = cx - b.left
    setAt(Math.max(0, Math.min(data.length - 1, isLine ? Math.round(((px - box.l) / (box.r - box.l)) * (data.length - 1)) : Math.floor((px - box.l) / band))))
  }
  const bar = (cx: number, v: number, from: number, c: string, key: string, rounded: boolean, dim: boolean) => {
    const [a, b] = [Y(from), Y(from + v)]
    const h = Math.abs(a - b), r = rounded ? Math.min(4, h, thick / 2) : 0, s = v >= 0 ? 1 : -1
    if (h < 0.3) return null
    const l = cx - thick / 2, q = cx + thick / 2
    return <path key={key} fill={c} opacity={dim ? 0.55 : 1} d={`M${l} ${a}V${b + s * r}Q${l} ${b} ${l + r} ${b}H${q - r}Q${q} ${b} ${q} ${b + s * r}V${a}Z`} />
  }
  return (
    <div ref={ref} className="plot" tabIndex={0} role="img" aria-label={`${label ?? series.map(s => i.f(s)).join(', ')}. ${i.t('chartKeys')}`}
      onPointerMove={e => move(e.clientX)} onPointerLeave={() => setAt(null)} onFocus={() => setAt(a => a ?? data.length - 1)} onBlur={() => setAt(null)}
      onKeyDown={e => { const d = { ArrowLeft: -1, ArrowRight: 1 }[e.key]; if (d) { e.preventDefault(); setAt(a => Math.max(0, Math.min(data.length - 1, (a ?? 0) + d))) } }}>
      <svg width={W} height={H} aria-hidden>
        <defs><clipPath id={clip}><rect x={box.l - 5} y={0} width={box.r - box.l + 11} height={H} /></clipPath></defs>
        {ty.map(v => <g key={v}><line className={v === 0 ? 'base' : 'gridline'} x1={box.l} x2={box.r} y1={Y(v)} y2={Y(v)} /><text x={box.l - 8} y={Y(v) + 4} textAnchor="end">{units.axis(v)}</text></g>)}
        {data.map((r, n) => (n % every === 0 ? <text key={n} x={Math.min(X(n), box.r - 14)} y={H - 6} textAnchor={isLine && n === 0 ? 'start' : 'middle'}>{name(r[x])}</text> : null))}
        {isLine && at !== null && <line className="cross" x1={X(at)} x2={X(at)} y1={box.t} y2={box.b} />}
        {reference && <><line className="ref" x1={box.l} x2={box.r} y1={Y(reference.value)} y2={Y(reference.value)} /><text x={box.r} y={Y(reference.value) - 5} textAnchor="end" className="ref-name">{reference.name} {units.short(reference.value)}</text></>}
        <g clipPath={`url(#${clip})`}>
          {isLine ? series.map((s, n) => {
            const points = data.flatMap((r, k) => (r[s] === null || r[s] === undefined ? [] : [`${X(k).toFixed(1)} ${Y(val(r, s)).toFixed(1)}`]))
            const k = at ?? data.length - 1
            return <g key={s}>
              {series.length === 1 && y0 <= 0 && <path fill={colour(s, n)} opacity={0.1} d={`M${points.join('L')}L${X(data.length - 1)} ${Y(Math.max(y0, 0))}L${X(0)} ${Y(Math.max(y0, 0))}Z`} />}
              <path fill="none" stroke={colour(s, n)} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" d={`M${points.join('L')}`} />
              {data[k][s] !== null && data[k][s] !== undefined && <circle cx={X(k)} cy={Y(val(data[k], s))} r={4.500} fill={colour(s, n)} stroke="#fff" strokeWidth={2} />}
            </g>
          }) : data.map((r, n) => {
            const dim = at !== null && at !== n
            if (type === 'stacked') {
              let up = 0, down = 0
              const top = [...series].reverse().find(s => val(r, s) > 0), bottom = [...series].reverse().find(s => val(r, s) < 0)
              return <g key={n} className="stack">{series.map((s, m) => { const v = val(r, s); const from = v >= 0 ? up : down; if (v >= 0) up += v; else down += v; return bar(X(n), v, from, colour(s, m), s, s === top || s === bottom, dim) })}</g>
            }
            return <g key={n}>{series.map((s, m) => bar(X(n) + (m - (series.length - 1) / 2) * (thick + 2), val(r, s), 0, colour(s, m), s, true, dim))}</g>
          })}
        </g>
      </svg>
      {at !== null && data[at] && (
        <div className="tip" style={X(at) > W / 2 ? { right: W - X(at) + 12 } : { left: X(at) + 12 }}>
          <b>{/^\d{4}-\d{2}-\d{2}$/.test(String(data[at][x])) ? i.date(data[at][x]) : name(data[at][x])}</b>
          {series.map((s, n) => <div key={s}><i style={{ background: colour(s, n) }} /><strong>{units.full(data[at][s])}</strong><span>{i.f(s)}</span></div>)}
          {reference && <div><i className="dash" /><strong>{units.full(reference.value)}</strong><span>{reference.name}</span></div>}
        </div>
      )}
    </div>
  )
}

function HBars({ data, x, series, name, units }: Inner) {
  const s = series[0]
  const top = Math.max(...data.map(r => Math.abs(Number(r[s]))), 1e-9)
  return <ul className="hbars">{data.map((r, n) => <li key={n} tabIndex={0} title={`${name(r[x])}: ${units.full(r[s])}`}><span>{name(r[x])}</span><div><i style={{ width: `${(Math.abs(Number(r[s])) / top) * 100}%`, background: colour(s, 0) }} /><b>{units.short(r[s])}</b></div></li>)}</ul>
}

/** Use of a limit: the colour carries the state, the words say it too. */
export function Meter({ share, tone, label }: { share: number; tone: 'good' | 'warn' | 'bad'; label: string }) {
  return <div className={`meter ${tone}`} role="meter" aria-valuenow={Math.round(share * 100)} aria-valuemin={0} aria-valuemax={100} aria-label={label}><i style={{ width: `${Math.min(100, Math.max(1, share * 100))}%` }} /></div>
}
