import { Table2, LineChart, Download } from 'lucide-react'
import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from 'react'
import { modelTime, num, quantity, shortClock, shortDay, unit } from '../lib/format'
import { colours, extent, kindOf, shown, stacks, ticks, timeTicks, type Kind } from '../lib/scale'
import type { ChartData, Trace } from '../lib/types'
import { IconButton } from './ui'

const SURFACE = 'var(--panel)'

export function useWidth<T extends HTMLElement>() {
  const ref = useRef<T>(null)
  const [width, set] = useState(0)
  useEffect(() => {
    if (!ref.current) return
    const o = new ResizeObserver(([e]) => set(Math.round(e.contentRect.width)))
    o.observe(ref.current)
    return () => o.disconnect()
  }, [])
  return [ref, width] as const
}

const sayX = (x: string | number, kind: Kind, u: string) => (kind === 'time' ? modelTime(String(x)) : kind === 'number' ? quantity(x, u) : String(x))

function save(data: ChartData) {
  const cell = (v: unknown) => (typeof v === 'string' && /[",\n]/.test(v) ? `"${v.replace(/"/g, '""')}"` : (v ?? ''))
  const head = [data.x_label + (data.x_unit ? ` (${data.x_unit})` : ''), ...data.traces.map((t) => `${t.label} (${data.y_unit})`)]
  const rows = data.x.map((x, i) => [x, ...data.traces.map((t) => t.values[i])])
  const url = URL.createObjectURL(new Blob([[head, ...rows].map((r) => r.map(cell).join(',')).join('\n')], { type: 'text/csv' }))
  const a = document.createElement('a')
  a.href = url
  a.download = `${data.key}.csv`
  a.click()
  URL.revokeObjectURL(url)
}

export function Chart({ data, height = 250, cursor, onPick, title = true }: { data: ChartData; height?: number; cursor?: number; onPick?: (i: number) => void; title?: boolean }) {
  const [table, setTable] = useState(false)
  const [box, width] = useWidth<HTMLDivElement>()
  const { traces, hidden } = useMemo(() => shown(data), [data])
  const paint = useMemo(() => colours(traces), [traces])
  const kind = kindOf(data.x)
  const longest = kind === 'category' ? Math.max(...data.x.map((x) => String(x).length)) : 0
  const flat = kind === 'category' && data.x.length <= 40 && traces.every((t) => !t.stack && (t.style === 'bar' || t.style === 'points' || t.style === 'limit')) && longest * 6.2 > (width - 60) / data.x.length
  const named = traces.filter((t) => t.style !== 'limit' && t.style !== 'band_high')
  return (
    <figure className="chart">
      <figcaption>
        {title && <span className="chart-title">{data.title}</span>}
        <span className="chart-unit">{data.y_unit ? `${data.y_label}, ${unit(data.y_unit)}` : data.y_label}</span>
        <span className="grow" />
        <IconButton label={table ? 'Show the chart' : 'Show the numbers'} onClick={() => setTable(!table)}>{table ? <LineChart size={15} /> : <Table2 size={15} />}</IconButton>
        <IconButton label="Download as CSV" onClick={() => save(data)}><Download size={15} /></IconButton>
      </figcaption>
      {(named.length > 1 || data.limits.length > 0) && !table && (
        <div className="legend">
          {named.length > 1 && named.map((t) => <span key={t.key}><Swatch trace={t} colour={paint.get(t.key)!} />{t.style === 'band_low' ? bandName(t, traces) : t.label}</span>)}
          {hidden > 0 && <span className="muted">{hidden} more in the numbers</span>}
        </div>
      )}
      <div ref={box} className="chart-box">
        {table ? <Numbers data={data} kind={kind} height={height} /> : width > 40 && data.x.length > 0 ? (
          flat ? <Rows data={data} traces={traces} paint={paint} width={width} /> : <Plot data={data} traces={traces} paint={paint} width={width} height={height} kind={kind} cursor={cursor} onPick={onPick} />
        ) : data.x.length === 0 ? <p className="muted">No values</p> : <div style={{ height }} />}
      </div>
      {data.note && <p className="chart-note">{data.note}</p>}
    </figure>
  )
}

const bandName = (low: Trace, all: Trace[]) => {
  const high = all.find((t) => t.style === 'band_high')
  return high ? `${low.label} – ${high.label}` : low.label
}

function Swatch({ trace, colour }: { trace: Trace; colour: string }) {
  if (trace.style === 'points') return <i className="swatch dot" style={{ background: colour }} />
  if (trace.style === 'band_low') return <i className="swatch box" style={{ background: colour, opacity: 0.35 }} />
  if (trace.stack || trace.style === 'bar') return <i className="swatch box" style={{ background: colour }} />
  return <i className="swatch" style={{ background: colour }} />
}

function Numbers({ data, kind, height }: { data: ChartData; kind: Kind; height: number }) {
  const rows = data.x.slice(0, 1000)
  return (
    <div className="scroll" style={{ maxHeight: Math.max(height, 220) }}>
      <table className="grid">
        <thead><tr><th>{data.x_label}</th>{data.traces.map((t) => <th key={t.key} className="n">{t.label}</th>)}</tr></thead>
        <tbody>{rows.map((x, i) => <tr key={i}><td>{sayX(x, kind, data.x_unit)}</td>{data.traces.map((t) => <td key={t.key} className="n">{num(t.values[i])}</td>)}</tr>)}</tbody>
      </table>
      {data.x.length > rows.length && <p className="muted">The first 1,000 of {data.x.length.toLocaleString('en-GB')} rows. The download has all of them.</p>}
    </div>
  )
}

interface Drawn { data: ChartData; traces: Trace[]; paint: Map<string, string>; width: number }

function Plot({ data, traces, paint, width, height, kind, cursor, onPick }: Drawn & { height: number; kind: Kind; cursor?: number; onPick?: (i: number) => void }) {
  const [over, setOver] = useState<number | null>(null)
  const clip = useId()
  const n = data.x.length
  const [low, high] = useMemo(() => extent(data, traces), [data, traces])
  const steps = ticks(low, high, Math.max(2, Math.floor(height / 52)))
  const left = Math.max(34, Math.max(...steps.map((t) => num(t).length)) * 6.6 + 12)
  const [right, top, bottom] = [12, 10, kind === 'number' ? 42 : 26]
  const [w, h] = [width - left - right, height - top - bottom]
  const y = (v: number) => top + h - ((v - low) / (high - low)) * h
  const xs = useMemo(() => (kind === 'time' ? data.x.map((v) => new Date(v).getTime()) : kind === 'number' ? (data.x as number[]) : data.x.map((_, i) => i)), [data.x, kind])
  const [x0, x1] = kind === 'category' ? [-0.5, n - 0.5] : [Math.min(...bounds(xs)), Math.max(...bounds(xs))]
  const bars = traces.filter((t) => t.style === 'bar')
  const inset = bars.length && kind !== 'category' ? w / n / 2 : 0
  const x = (v: number) => left + inset + (x1 === x0 ? (w - 2 * inset) / 2 : ((v - x0) / (x1 - x0)) * (w - 2 * inset))
  const at = (i: number) => x(xs[i])
  const nearest = (px: number) => {
    let best = 0
    for (let i = 1; i < n; i++) if (Math.abs(at(i) - px) < Math.abs(at(best) - px)) best = i
    return best
  }
  const marks = kind === 'time' ? timeTicks(x0, x1, Math.max(2, Math.floor(w / 90))) : kind === 'number' ? ticks(x0, x1, Math.max(2, Math.floor(w / 90))) : skip(n, Math.max(1, Math.ceil(n / Math.max(1, w / (Math.min(14, Math.max(...data.x.map((v) => String(v).length))) * 6.6 + 14)))))
  const label = (v: number) => {
    if (kind === 'category') return cut(String(data.x[v]), 14)
    if (kind === 'number') return num(v)
    const t = new Date(v).toISOString()
    return x1 - x0 > 3 * 86_400_000 || t.slice(11, 16) === '00:00' ? shortDay(t) : shortClock(t)
  }
  const piled = traces.filter((t) => t.stack && t.style !== 'bar')
  const pile = stacks(piled)
  const barPile = stacks(bars.filter((t) => t.stack))
  const slots = bars.some((t) => t.stack) ? 1 : bars.length
  const room = w / n
  const each = Math.min(24, Math.max(1, (room * 0.72 - (slots - 1) * 2) / Math.max(1, slots)))
  const line = (t: Trace, step = false) => path(t.values, at, y, w, step)
  const lowBand = traces.find((t) => t.style === 'band_low')
  const highBand = traces.find((t) => t.style === 'band_high')
  const active = over ?? null
  const keys = (e: KeyboardEvent) => {
    const move = { ArrowLeft: -1, ArrowRight: 1, PageUp: -Math.ceil(n / 10), PageDown: Math.ceil(n / 10) }[e.key]
    if (move) {
      e.preventDefault()
      setOver(Math.min(n - 1, Math.max(0, (over ?? cursor ?? 0) + move)))
    } else if (e.key === 'Enter' && over !== null) onPick?.(over)
    else if (e.key === 'Escape') setOver(null)
  }
  return (
    <div className="plot" style={{ height }}>
      <svg width={width} height={height} role="img" aria-label={`${data.title}: ${data.y_label} over ${data.x_label}. Use the arrow keys to read values.`} tabIndex={0} onKeyDown={keys} onBlur={() => setOver(null)}
        onPointerMove={(e) => setOver(nearest(e.clientX - e.currentTarget.getBoundingClientRect().left))} onPointerLeave={() => setOver(null)} onClick={() => active !== null && onPick?.(active)} style={onPick ? { cursor: 'pointer' } : undefined}>
        <defs><clipPath id={clip}><rect x={left} y={top - 2} width={w} height={h + 4} /></clipPath></defs>
        {steps.map((t) => <g key={t}><line x1={left} x2={left + w} y1={y(t)} y2={y(t)} className={t === 0 ? 'zero' : 'rule'} /><text x={left - 8} y={y(t) + 4} textAnchor="end">{num(t)}</text></g>)}
        {marks.map((v) => { const px = x(v); return <text key={v} x={px} y={top + h + 18} textAnchor={px < left + 20 ? 'start' : px > left + w - 20 ? 'end' : 'middle'}>{label(v)}</text> })}
        {kind === 'number' && <text x={left + w / 2} y={height - 4} textAnchor="middle" className="axis">{data.x_unit ? `${data.x_label}, ${unit(data.x_unit)}` : data.x_label}</text>}
        <g clipPath={`url(#${clip})`}>
          {lowBand && highBand && <path d={band(lowBand.values, highBand.values, at, y)} fill={paint.get(lowBand.key)} opacity={0.22} />}
          {piled.flatMap((t) => { const p = pile.get(t.key)!; return [p.up, p.down].map((s, k) => (s.some((v) => v[0] !== v[1]) ? <g key={t.key + k}><path d={band(s.map((v) => v[0]), s.map((v) => v[1]), at, y)} fill={paint.get(t.key)} /><path d={path(s.map((v) => v[1]), at, y, w, false)} fill="none" stroke={SURFACE} strokeWidth={1.5} strokeLinejoin="round" /></g> : null)) })}
          {bars.map((t, s) => t.values.map((v, i) => {
            if (v === null || !Number.isFinite(v)) return null
            const [from, to] = t.stack ? barPile.get(t.key)![v < 0 ? 'down' : 'up'][i] : [0, v]
            const px = at(i) - (slots * each + (slots - 1) * 2) / 2 + (t.stack ? 0 : s * (each + 2))
            return <path key={`${t.key}${i}`} d={bar(px, y(from), each, y(to), each > 5 && (!t.stack || s === bars.length - 1))} fill={paint.get(t.key)} opacity={active === null || active === i ? 1 : 0.55} stroke={t.stack ? SURFACE : undefined} strokeWidth={t.stack ? 1 : undefined} />
          }))}
          {traces.map((t) => {
            const c = paint.get(t.key)
            if (t.stack || t.style === 'bar' || t.style.startsWith('band')) return null
            if (t.style === 'limit') return <path key={t.key} d={line(t)} className="limit" />
            if (t.style === 'points') return t.values.map((v, i) => (v === null ? null : <circle key={`${t.key}${i}`} cx={at(i)} cy={y(v)} r={n > 200 ? 2.5 : 4} fill={c} stroke={SURFACE} strokeWidth={n > 200 ? 0.5 : 1.5} />))
            return <g key={t.key}>{t.style === 'area' && <path d={band(t.values.map((v) => (v === null ? null : Math.max(low, 0))), t.values, at, y)} fill={c} opacity={0.12} />}<path d={line(t, t.style === 'step')} fill="none" stroke={c} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" /></g>
          })}
          {data.limits.filter((l) => l.value >= low && l.value <= high).map((l) => <line key={l.label} x1={left} x2={left + w} y1={y(l.value)} y2={y(l.value)} className="limit" />)}
        </g>
        {data.limits.filter((l) => l.value >= low && l.value <= high).map((l, i, all) => {
          const close = all.some((o, j) => j < i && Math.abs(y(o.value) - y(l.value)) < 13)
          return <text key={l.label} x={left + w - 4} y={y(l.value) + (close || y(l.value) < top + 12 ? 13 : -5)} textAnchor="end" className="limit-name">{l.label}</text>
        })}
        {cursor !== undefined && cursor < n && <line x1={at(cursor)} x2={at(cursor)} y1={top} y2={top + h} className="now" />}
        {active !== null && active < n && (
          <g pointerEvents="none">
            {!bars.length && <line x1={at(active)} x2={at(active)} y1={top} y2={top + h} className="cross" />}
            {traces.map((t) => (t.stack || t.style === 'bar' || t.style === 'limit' || t.values[active] === null ? null : <circle key={t.key} cx={at(active)} cy={y(t.values[active] as number)} r={4.5} fill={paint.get(t.key)} stroke={SURFACE} strokeWidth={2} />))}
          </g>
        )}
      </svg>
      {active !== null && active < n && <Tip data={data} traces={traces} paint={paint} i={active} kind={kind} left={at(active)} width={width} />}
    </div>
  )
}

function Tip({ data, traces, paint, i, kind, left, width, top = 8 }: { data: ChartData; traces: Trace[]; paint: Map<string, string>; i: number; kind: Kind; left: number; width: number; top?: number }) {
  const rows = traces.filter((t) => t.values[i] !== null && t.values[i] !== undefined)
  return (
    <div className="tip" role="status" style={{ top, ...(left > width / 2 ? { right: width - left + 14 } : { left: left + 14 }) }}>
      <b>{sayX(data.x[i], kind, data.x_unit)}</b>
      {rows.map((t) => <div key={t.key}><i className="swatch" style={{ background: paint.get(t.key) ?? 'var(--muted)' }} /><strong>{quantity(t.values[i], data.y_unit)}</strong><span>{t.label}</span></div>)}
    </div>
  )
}

/** Named things compared: one row each, so that every name can be read. */
function Rows({ data, traces, paint, width }: Drawn) {
  const [over, setOver] = useState<number | null>(null)
  const solid = traces.filter((t) => t.style !== 'limit')
  const [low, high] = extent(data, traces)
  const lane = solid.some((t) => t.style === 'bar') ? 14 : 0
  const rowHeight = Math.max(24, solid.filter((t) => t.style === 'bar').length * (lane + 2) + 10)
  const name = Math.min(width * 0.38, Math.max(...data.x.map((v) => String(v).length)) * 6.4 + 10)
  const [top, bottom] = [6, 24]
  const height = data.x.length * rowHeight + top + bottom
  const w = width - name - 56
  const x = (v: number) => name + ((v - low) / (high - low)) * w
  const steps = ticks(low, high, Math.max(2, Math.floor(w / 80)))
  const bars = solid.filter((t) => t.style === 'bar')
  return (
    <div className="plot" style={{ height }}>
      <svg width={width} height={height} role="img" aria-label={`${data.title}: ${data.y_label} by ${data.x_label}`} onPointerLeave={() => setOver(null)}
        onPointerMove={(e) => { const i = Math.floor((e.clientY - e.currentTarget.getBoundingClientRect().top - top) / rowHeight); setOver(i >= 0 && i < data.x.length ? i : null) }}>
        {steps.map((t) => <g key={t}><line x1={x(t)} x2={x(t)} y1={top} y2={height - bottom} className={t === 0 ? 'zero' : 'rule'} /><text x={x(t)} y={height - 7} textAnchor="middle">{num(t)}</text></g>)}
        {data.x.map((label, i) => {
          const mid = top + i * rowHeight + rowHeight / 2
          const one = solid.length === 1 ? solid[0].values[i] : null
          return (
            <g key={i}>
              {over === i && <rect x={0} y={mid - rowHeight / 2} width={width} height={rowHeight} className="row-on" />}
              <text x={name - 8} y={mid + 4} textAnchor="end" className="row-name">{cut(String(label), Math.floor(name / 6.2))}</text>
              {bars.map((t, s) => { const v = t.values[i]; return v === null ? null : <path key={t.key} d={lying(x(Math.max(low, 0)), x(v), mid - (bars.length * (lane + 2) - 2) / 2 + s * (lane + 2), lane)} fill={paint.get(t.key)} /> })}
              {solid.filter((t) => t.style !== 'bar').map((t) => (t.values[i] === null ? null : <circle key={t.key} cx={x(t.values[i] as number)} cy={mid} r={5} fill={paint.get(t.key)} stroke={SURFACE} strokeWidth={2} />))}
              {typeof one === 'number' && <text x={x(Math.max(one, low < 0 ? 0 : one)) + 9} y={mid + 4} className="row-value">{num(one)}</text>}
            </g>
          )
        })}
        {data.limits.filter((l) => l.value >= low && l.value <= high).map((l) => <g key={l.label}><line x1={x(l.value)} x2={x(l.value)} y1={top} y2={height - bottom} className="limit" /><title>{l.label}</title></g>)}
      </svg>
      {data.limits.length > 0 && <p className="chart-note">Dashed: {data.limits.map((l) => `${l.label} ${quantity(l.value, data.y_unit)}`).join(', ')}</p>}
      {over !== null && <Tip data={data} traces={traces} paint={paint} i={over} kind="category" left={x(solid[0].values[over] ?? 0)} width={width} top={top + over * rowHeight + rowHeight} />}
    </div>
  )
}

const skip = (n: number, every: number) => Array.from({ length: Math.ceil(n / every) }, (_, i) => i * every)
const cut = (s: string, n: number) => (s.length > n ? `${s.slice(0, Math.max(1, n - 1))}…` : s)
function bounds(v: number[]): [number, number] {
  let [a, b] = [Infinity, -Infinity]
  for (const x of v) [a, b] = [Math.min(a, x), Math.max(b, x)]
  return [a, b]
}

type Point = (i: number) => number
/** A line with gaps where values are missing. Long series keep the extremes of every pixel. */
function path(values: (number | null)[], at: Point, y: (v: number) => number, w: number, step: boolean): string {
  let out = ''
  let pen = false
  let before = 0
  const go = (i: number) => {
    const v = values[i]
    if (v === null || v === undefined || !Number.isFinite(v)) {
      pen = false
      return
    }
    const [px, py] = [at(i).toFixed(1), y(v).toFixed(1)]
    out += pen ? (step ? `L${px},${before.toFixed(1)}L${px},${py}` : `L${px},${py}`) : `M${px},${py}`
    before = Number(py)
    pen = true
  }
  if (values.length <= 3 * w) values.forEach((_, i) => go(i))
  else {
    const size = values.length / w
    for (let p = 0; p < w; p++) {
      let [lo, hi] = [-1, -1]
      for (let i = Math.floor(p * size); i < Math.min(values.length, Math.floor((p + 1) * size)); i++) {
        const v = values[i]
        if (v === null) continue
        if (lo < 0 || v < (values[lo] as number)) lo = i
        if (hi < 0 || v > (values[hi] as number)) hi = i
      }
      for (const i of lo < hi ? [lo, hi] : [hi, lo]) if (i >= 0) go(i)
    }
  }
  return out
}

function band(low: (number | null)[], high: (number | null)[], at: Point, y: (v: number) => number): string {
  let out = ''
  let run: number[] = []
  const close = () => {
    if (run.length) out += `M${run.map((i) => `${at(i).toFixed(1)},${y(high[i] as number).toFixed(1)}`).join('L')}L${[...run].reverse().map((i) => `${at(i).toFixed(1)},${y(low[i] as number).toFixed(1)}`).join('L')}Z`
    run = []
  }
  low.forEach((v, i) => (v === null || high[i] === null ? close() : run.push(i)))
  close()
  return out
}

/** Rounded at the end that carries the value, square on the baseline. */
function bar(x: number, from: number, w: number, to: number, round: boolean): string {
  const r = round ? Math.min(4, w / 2, Math.abs(from - to)) : 0
  const s = to < from ? 1 : -1
  return `M${x},${from}L${x},${to + s * r}Q${x},${to} ${x + r},${to}L${x + w - r},${to}Q${x + w},${to} ${x + w},${to + s * r}L${x + w},${from}Z`
}
function lying(from: number, to: number, y: number, h: number): string {
  const r = Math.min(4, h / 2, Math.abs(from - to))
  const s = to > from ? 1 : -1
  return `M${from},${y}L${to - s * r},${y}Q${to},${y} ${to},${y + r}L${to},${y + h - r}Q${to},${y + h} ${to - s * r},${y + h}L${from},${y + h}Z`
}

/** A small curve without axes, next to its number. */
export function Spark({ values, cursor, label }: { values: (number | null)[]; cursor?: number; label: string }): ReactNode {
  const [w, h] = [120, 26]
  const real = values.filter((v): v is number => typeof v === 'number')
  if (real.length < 2) return null
  const [low, high] = bounds(real)
  const at = (i: number) => 2 + (i / (values.length - 1)) * (w - 4)
  const y = (v: number) => h - 3 - ((v - low) / (high - low || 1)) * (h - 6)
  const here = cursor !== undefined ? values[cursor] : null
  return (
    <svg className="spark" viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none" role="img" aria-label={label}>
      <path d={path(values, at, y, w, false)} fill="none" stroke="var(--steel)" strokeWidth={1.5} vectorEffect="non-scaling-stroke" />
      {cursor !== undefined && typeof here === 'number' && <line x1={at(cursor)} x2={at(cursor)} y1={2} y2={h - 2} stroke="var(--cyan)" strokeWidth={1.5} vectorEffect="non-scaling-stroke" />}
    </svg>
  )
}
