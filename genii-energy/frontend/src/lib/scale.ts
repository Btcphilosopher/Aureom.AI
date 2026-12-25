import { isDay, isTime } from './format'
import type { ChartData, Trace } from './types'

/** Fixed order; validated for colour-blind readers on the panel colour. A ninth series never gets a new hue. */
export const SERIES = ['#338ced', '#e76624', '#00a888', '#d28e05', '#e24d8b', '#0aac23', '#9887ef', '#eb6263']
/** Energy sources keep their colour in every chart, whichever of them a system has. */
const SOURCES: Record<string, string> = {
  Nuclear: SERIES[6], Gas: SERIES[1], 'Offshore wind': SERIES[0], 'Onshore wind': SERIES[2], Solar: SERIES[3], Storage: SERIES[4], Import: SERIES[5],
}

const INK = '#e9eff7'

export function colours(traces: Trace[]): Map<string, string> {
  const known = traces.filter((t) => t.label in SOURCES).length >= 3
  const out = new Map<string, string>()
  const taken = new Set(known ? traces.map((t) => SOURCES[t.label]).filter(Boolean) : [])
  const free = SERIES.filter((c) => !taken.has(c))
  let next = 0
  for (const t of traces) {
    if (t.style === 'limit') continue
    // A line over filled areas is drawn in ink, so that it is never taken for one of them.
    if (t.style === 'line' && !t.stack && traces.some((o) => o.stack)) { out.set(t.key, INK); continue }
    out.set(t.key, (known && SOURCES[t.label]) || free[next++] || '#7d90a8')
  }
  return out
}

export function ticks(low: number, high: number, count: number): number[] {
  if (!(high > low)) return [low]
  const raw = (high - low) / Math.max(1, count)
  const power = 10 ** Math.floor(Math.log10(raw))
  const step = [1, 2, 2.5, 5, 10].map((m) => m * power).find((s) => s >= raw) ?? raw
  const out = []
  for (let v = Math.ceil(low / step - 1e-9) * step; v <= high + step * 1e-9; v += step) out.push(Math.abs(v) < step * 1e-9 ? 0 : v)
  return out
}

const HOURS = [1, 2, 3, 6, 12, 24, 48, 24 * 7, 24 * 14, 24 * 30, 24 * 61, 24 * 122, 24 * 365]
export function timeTicks(low: number, high: number, count: number): number[] {
  const hour = 3_600_000
  const step = (HOURS.find((h) => (high - low) / (h * hour) <= count) ?? 24 * 365) * hour
  const out = []
  for (let t = Math.ceil(low / step) * step; t <= high; t += step) out.push(t)
  return out
}

export type Kind = 'time' | 'number' | 'category'
export function kindOf(x: (string | number)[]): Kind {
  if (x.length && x.every((v) => typeof v === 'number')) return 'number'
  if (x.length && x.every((v) => isTime(v) || isDay(v))) return 'time'
  return 'category'
}

/** From where to where a part of a stack reaches, above and below zero. Both sides exist at every moment, so an area that changes sign closes neatly. */
export interface Pile { up: [number, number][]; down: [number, number][] }
export function stacks(traces: Trace[]): Map<string, Pile> {
  const n = traces[0]?.values.length ?? 0
  const top = new Array<number>(n).fill(0)
  const bottom = new Array<number>(n).fill(0)
  const side = (t: Trace, edge: number[], keep: (v: number) => number) => t.values.map((v, i): [number, number] => { const from = edge[i]; edge[i] += keep(v ?? 0); return [from, edge[i]] })
  return new Map(traces.map((t) => [t.key, { up: side(t, top, (v) => Math.max(v, 0)), down: side(t, bottom, (v) => Math.min(v, 0)) }]))
}

/** Folds what is beyond eight series: stacked parts into "Other", lines into the table only. */
export function shown(data: ChartData): { traces: Trace[]; hidden: number } {
  const plain = data.traces.filter((t) => t.style !== 'limit')
  if (plain.length <= 8) return { traces: data.traces, hidden: 0 }
  const limits = data.traces.filter((t) => t.style === 'limit')
  const size = (t: Trace) => t.values.reduce<number>((a, v) => a + Math.abs(v ?? 0), 0)
  if (plain.every((t) => t.stack)) {
    const keep = new Set([...plain].sort((a, b) => size(b) - size(a)).slice(0, 7).map((t) => t.key))
    const rest = plain.filter((t) => !keep.has(t.key))
    const other: Trace = { ...rest[0], key: '_other', label: 'Other', values: rest[0].values.map((_, i) => rest.reduce((a, t) => a + (t.values[i] ?? 0), 0)) }
    return { traces: [...plain.filter((t) => keep.has(t.key)), other, ...limits], hidden: 0 }
  }
  return { traces: [...plain.slice(0, 8), ...limits], hidden: plain.length - 8 }
}

export function extent(data: ChartData, traces: Trace[]): [number, number] {
  const piled = traces.filter((t) => t.stack)
  const values: number[] = []
  for (const p of stacks(piled).values()) for (const [a, b] of [...p.up, ...p.down]) values.push(a, b)
  for (const t of traces) if (!t.stack) for (const v of t.values) if (typeof v === 'number' && Number.isFinite(v)) values.push(v)
  if (!values.length) return [0, 1]
  let low = Infinity
  let high = -Infinity
  for (const v of values) {
    if (v < low) low = v
    if (v > high) high = v
  }
  const filled = traces.some((t) => t.stack || t.style === 'bar' || t.style === 'area')
  if (filled || (low > 0 && low < 0.45 * high)) low = Math.min(low, 0)
  if (filled || (high < 0 && high > 0.45 * low)) high = Math.max(high, 0)
  const span = high - low || Math.abs(high) || 1
  for (const l of data.limits) if (l.value > high - 3 * span && l.value < low + 3 * span) [low, high] = [Math.min(low, l.value), Math.max(high, l.value)]
  if (low === high) [low, high] = low === 0 ? [0, 1] : [low - Math.abs(low) * 0.05, high + Math.abs(high) * 0.05]
  const pad = (high - low) * 0.06
  return [low === 0 ? 0 : low - pad, high === 0 ? 0 : high + pad]
}
