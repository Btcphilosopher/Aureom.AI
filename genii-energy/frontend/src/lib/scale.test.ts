import { describe, expect, it } from 'vitest'
import { colours, extent, kindOf, shown, SERIES, stacks, ticks, timeTicks } from './scale'
import type { ChartData, Trace } from './types'

const trace = (key: string, values: (number | null)[], more: Partial<Trace> = {}): Trace => ({ key, label: key, values, style: 'area', stack: true, ...more }) as Trace
const chart = (traces: Trace[], more: Partial<ChartData> = {}): ChartData => ({ key: 'c', title: '', x: traces[0].values.map((_, i) => i), x_label: '', x_unit: '', y_label: '', y_unit: '', traces, limits: [], note: '', ...more })

describe('stacks', () => {
  it('piles charging below zero and supply above it, at every moment', () => {
    const p = stacks([trace('gas', [100, 50]), trace('battery', [-20, 30]), trace('import', [10, -5])])
    expect(p.get('gas')).toEqual({ up: [[0, 100], [0, 50]], down: [[0, 0], [0, 0]] })
    expect(p.get('battery')).toEqual({ up: [[100, 100], [50, 80]], down: [[0, -20], [0, 0]] })
    expect(p.get('import')).toEqual({ up: [[100, 110], [80, 80]], down: [[-20, -20], [0, -5]] })
  })
  it('counts both sides in the extent of the axis', () => {
    const [low, high] = extent(chart([trace('a', [100]), trace('b', [-40]), trace('c', [50])]), [trace('a', [100]), trace('b', [-40]), trace('c', [50])])
    expect(low).toBeLessThanOrEqual(-40)
    expect(high).toBeGreaterThanOrEqual(150)
  })
})

describe('colours', () => {
  it('keeps the colour of an energy source, whichever others are there', () => {
    const all = colours(['Nuclear', 'Gas', 'Offshore wind', 'Solar', 'Storage'].map((k) => trace(k, [1])))
    const few = colours(['Offshore wind', 'Solar', 'Storage'].map((k) => trace(k, [1])))
    for (const k of ['Offshore wind', 'Solar', 'Storage']) expect(few.get(k)).toBe(all.get(k))
  })
  it('gives no colour twice within eight series', () => {
    const c = colours(Array.from({ length: 8 }, (_, i) => trace(`s${i}`, [1])))
    expect(new Set(c.values()).size).toBe(8)
    expect([...c.values()].every((x) => SERIES.includes(x))).toBe(true)
  })
  it('draws demand over a stack in ink', () => {
    expect(SERIES).not.toContain(colours([trace('Gas', [1]), trace('Demand', [1], { style: 'line', stack: false })]).get('Demand'))
  })
})

it('folds what is beyond eight stacked series into one, and loses nothing', () => {
  const traces = Array.from({ length: 11 }, (_, i) => trace(`s${i}`, [i + 1]))
  const s = shown(chart(traces))
  expect(s.traces).toHaveLength(8)
  expect(s.traces.reduce((a, t) => a + (t.values[0] ?? 0), 0)).toBe(66)
})
it('does not hide that lines are missing', () => expect(shown(chart(Array.from({ length: 11 }, (_, i) => trace(`s${i}`, [1], { style: 'line', stack: false })))).hidden).toBe(3))
it('puts ticks at round numbers', () => {
  expect(ticks(0, 100, 5)).toEqual([0, 20, 40, 60, 80, 100])
  expect(ticks(-0.02, 0.05, 4).map((v) => Number(v.toFixed(3)))).toEqual([-0.02, 0, 0.02, 0.04])
})
it('puts time ticks at whole hours in UTC', () => expect(timeTicks(Date.UTC(2030, 0, 14), Date.UTC(2030, 0, 15), 4).map((t) => new Date(t).getUTCHours())).toEqual([0, 6, 12, 18, 0]))
it('tells times, numbers and names apart', () => {
  expect(kindOf(['2030-01-14T00:00Z', '2030-01-14T01:00Z'])).toBe('time')
  expect(kindOf([1, 2])).toBe('number')
  expect(kindOf(['Midvale', 'Northmoor'])).toBe('category')
})
