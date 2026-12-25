import { describe, expect, it } from 'vitest'
import { layout } from './layout'
import { route, type Box, type Spot } from './route'
import type { Component } from './types'

const make = (id: string, kind: string, more: object = {}): [string, Component] => [id, { id, kind, name: id, status: 'in_service', assumed: {}, provenance: { source: 'user' }, ...more } as unknown as Component]
const region = Object.fromEntries([
  ...['a', 'b', 'c', 'd'].flatMap((s, i) => [
    make(`s_${s}`, 'substation', { location: { lat: 55 - i, lon: -3 + (i % 2) * 2 } }),
    make(`h_${s}`, 'bus', { v_nom_kv: 275, substation: `s_${s}` }), make(`l_${s}`, 'bus', { v_nom_kv: 132, substation: `s_${s}` }),
    make(`t_${s}`, 'transformer', { bus_hv: `h_${s}`, bus_lv: `l_${s}` }), make(`d_${s}`, 'load', { bus: `l_${s}` }), make(`g_${s}`, 'generator', { bus: `h_${s}` }),
  ]),
  make('ab', 'line', { bus_from: 'h_a', bus_to: 'h_b' }), make('ab2', 'line', { bus_from: 'h_a', bus_to: 'h_b' }), make('ac', 'line', { bus_from: 'h_a', bus_to: 'h_c' }), make('ad', 'line', { bus_from: 'h_a', bus_to: 'h_d' }), make('bd', 'line', { bus_from: 'l_b', bus_to: 'l_d' }),
])
const crosses = (b: Box, p: Spot, q: Spot) => Math.max(p[0], q[0]) > b.x && Math.min(p[0], q[0]) < b.x + b.width && Math.max(p[1], q[1]) > b.y && Math.min(p[1], q[1]) < b.y + b.height

function drawn() {
  const sites = layout(region)
  const ends = new Map(sites.flatMap((s) => s.exits.map((e) => [`${e.line}|${e.bar}`, { site: s.id, way: e.way, x: s.x + e.x, lead: [[s.x + e.x, s.y + e.y]] as Spot[] }] as const)))
  const wires = Object.values(region).filter((c) => c.kind === 'line').map((c) => ({ id: c.id, label: '12 % · 100 MW', from: ends.get(`${c.id}|${c.bus_from}`)!, to: ends.get(`${c.id}|${c.bus_to}`)! }))
  return { sites, wires, paths: route(sites, wires) }
}

describe('single-line diagram', () => {
  it('draws every busbar and device once, and no substation over another', () => {
    const { sites } = drawn()
    expect(sites.flatMap((s) => s.buses.map((b) => b.id)).sort()).toEqual(['h_a', 'h_b', 'h_c', 'h_d', 'l_a', 'l_b', 'l_c', 'l_d'])
    expect(sites.flatMap((s) => s.devices).length).toBe(12)
    for (const a of sites) for (const b of sites) if (a !== b) expect(a.x < b.x + b.width && b.x < a.x + a.width && a.y < b.y + b.height && b.y < a.y + a.height).toBe(false)
  })
  it('keeps circuits clear of the name of the substation', () => {
    const long = { ...region, s_a: { ...region.s_a, name: 'Upper Northmoor and Westbridge substation' } }
    const a = layout(long).find((s) => s.id === 's_a')!
    expect(a.name).toBe('Upper Northmoor and Westbridge')
    for (const e of a.exits.filter((x) => x.way === 'up')) expect(e.x).toBeGreaterThan(a.name.length * 10)
  })
  it('gives both ends of every circuit a place on their busbar', () => {
    const { wires } = drawn()
    for (const w of wires) expect([w.id, Boolean(w.from), Boolean(w.to)]).toEqual([w.id, true, true])
    expect(new Set(wires.flatMap((w) => [`${w.from.site}${w.from.way}${w.from.x}`, `${w.to.site}${w.to.way}${w.to.x}`])).size).toBe(2 * wires.length)
  })
  it('leads circuits at right angles from busbar to busbar, and through no other substation', () => {
    const { sites, wires, paths } = drawn()
    for (const w of wires) {
      const { points } = paths.get(w.id)!
      expect(points[0]).toEqual(w.from.lead[0])
      expect(points.at(-1)).toEqual(w.to.lead[0])
      for (let i = 1; i < points.length; i++) {
        expect(points[i][0] === points[i - 1][0] || points[i][1] === points[i - 1][1]).toBe(true)
        for (const s of sites) if (s.id !== w.from.site && s.id !== w.to.site) expect(crosses(s, points[i - 1], points[i])).toBe(false)
      }
    }
  })
  it('never lays one circuit on top of another', () => {
    const { paths } = drawn()
    const parts = [...paths].flatMap(([id, p]) => p.points.slice(1).map((q, i) => ({ id, a: p.points[i], b: q })))
    for (const p of parts) for (const q of parts) {
      if (p.id >= q.id) continue
      for (const k of [0, 1] as const) {
        const m = 1 - k
        if (p.a[k] !== p.b[k] || q.a[k] !== q.b[k] || p.a[k] !== q.a[k]) continue
        const shared = Math.min(Math.max(p.a[m], p.b[m]), Math.max(q.a[m], q.b[m])) - Math.max(Math.min(p.a[m], p.b[m]), Math.min(q.a[m], q.b[m]))
        expect(shared, `${p.id} and ${q.id}`).toBeLessThanOrEqual(0)
      }
    }
  })
})
