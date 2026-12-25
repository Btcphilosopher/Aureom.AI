import type { Component } from './types'

/** Where things stand on the single-line diagram. Substations keep their rough geography: north is up, west is left. */
export interface Slot { id: string; x: number; y: number }
export interface Site { id: string; name: string; x: number; y: number; width: number; height: number; buses: { id: string; x: number; y: number; width: number }[]; devices: Slot[]; exits: Exit[] }

/** Where a circuit leaves a busbar: `x` inside the site, upwards or downwards, or beside a device. */
export interface Exit { line: string; bar: string; x: number; y: number; way: 'up' | 'down'; from?: Slot }

export const STEP = 88
const EXIT = 24
export const BUS_GAP = 160
export const HEAD = 44
const MARGIN = 26

const DEVICES = new Set(['generator', 'wind_farm', 'solar_farm', 'storage', 'load', 'distribution_network', 'external_grid', 'electrolyser', 'shunt', 'hydrogen_store'])
export const isDevice = (c: Component) => DEVICES.has(c.kind)
export const isBar = (c: Component) => c.kind === 'bus' || c.kind === 'hydrogen_node'

export function siteOf(bar: Component, all: Record<string, Component>): string {
  return typeof bar.substation === 'string' && all[bar.substation] ? bar.substation : bar.id
}
/** The two busbars a branch joins, or nothing for a component that is no branch between two. */
export function endsOf(c: Component): [string, string] | null {
  const [a, b] = c.kind === 'transformer' ? [c.bus_hv, c.bus_lv] : c.kind === 'hydrogen_pipeline' ? [c.node_from, c.node_to] : ['line', 'hvdc_link'].includes(c.kind) ? [c.bus_from, c.bus_to] : c.kind === 'electrolyser' && c.bus && c.node ? [c.bus, c.node] : [null, null]
  return a && b ? [String(a), String(b)] : null
}
export const busOf = (c: Component) => String(c.bus ?? c.node ?? '')

export function layout(all: Record<string, Component>): Site[] {
  const list = Object.values(all)
  const bars = list.filter(isBar)
  const groups = new Map<string, Component[]>()
  for (const b of bars) groups.set(siteOf(b, all), [...(groups.get(siteOf(b, all)) ?? []), b])
  const home = new Map(bars.map((b) => [b.id, siteOf(b, all)]))
  const wires = list.flatMap((c) => { const e = endsOf(c); return e && home.has(e[0]) && home.has(e[1]) && (c.kind !== 'transformer' || home.get(e[0]) !== home.get(e[1])) ? [{ c, e }] : [] })
  const sites: Site[] = []
  for (const [id, members] of groups) {
    members.sort((a, b) => Number(b.v_nom_kv ?? 0) - Number(a.v_nom_kv ?? 0) || a.name.localeCompare(b.name))
    const inside = new Set(members.map((m) => m.id))
    const trafos = list.filter((c) => c.kind === 'transformer' && inside.has(String(c.bus_hv)) && inside.has(String(c.bus_lv)))
    const site: Site = { id, name: all[id].name.replace(/ substation$/i, ''), x: 0, y: 0, width: 0, height: 0, buses: [], devices: [], exits: [] }
    // The name stands to the left of the circuits. Transformers take the first columns, and the devices of a busbar stand beside them.
    const columns = members.map((m) => {
      const t = trafos.filter((c) => c.bus_hv === m.id || c.bus_lv === m.id)
      const d = list.filter((c) => isDevice(c) && busOf(c) === m.id).sort((a, b) => a.kind.localeCompare(b.kind) || a.name.localeCompare(b.name))
      return { m, t, d }
    })
    const lead = trafos.length
    const row = new Map<string, number>()
    // Circuits leave the first busbar upwards and every other one downwards, to the right of all that hangs below it.
    let right = 0
    const widths = columns.map(({ m, d }, i) => ({ m, d, i })).reverse().map(({ m, d, i }) => {
      const n = wires.filter((w) => w.c.kind !== 'electrolyser' && w.e.includes(m.id)).length + wires.filter((w) => w.c.kind === 'electrolyser' && w.e[1] === m.id).length
      const own = Math.max(lead + d.length, 2) * STEP
      if (i === 0) return { i, n, start: 0, width: Math.max(own, n * EXIT + Math.max(150, site.name.length * 13)) }
      const start = Math.max(own, right + 14)
      right = n ? start + n * EXIT : Math.max(right, own)
      return { i, n, start, width: n ? start + n * EXIT : own }
    })
    site.width = Math.max(...widths.map((w) => w.width)) + 2 * MARGIN
    columns.forEach(({ m, d }, i) => {
      const y = HEAD + 34 + i * BUS_GAP
      const w = widths.find((q) => q.i === i)!
      row.set(m.id, y)
      site.buses.push({ id: m.id, x: MARGIN, y, width: w.width })
      d.forEach((c, k) => site.devices.push({ id: c.id, x: MARGIN + (lead + k) * STEP, y: y + 34 }))
      for (let k = 0; k < w.n; k++) site.exits.push({ line: '', bar: m.id, x: i === 0 ? MARGIN + w.width - 14 - (w.n - 1 - k) * EXIT : MARGIN + w.start + 10 + k * EXIT, y, way: i === 0 ? 'up' : 'down' })
    })
    trafos.forEach((c, k) => site.devices.push({ id: c.id, x: MARGIN + k * STEP, y: ((row.get(String(c.bus_hv)) ?? 0) + (row.get(String(c.bus_lv)) ?? 0)) / 2 - 24 }))
    site.height = HEAD + 34 + (members.length - 1) * BUS_GAP + (columns.at(-1)!.d.length ? 136 : 40)
    sites.push(site)
  }
  arrange(sites, all, wires.length)
  // The exits of a busbar are shared out from west to east, by where the other ends stand.
  const middle = new Map(sites.map((s) => [s.id, s.x + s.width / 2]))
  for (const s of sites) for (const b of s.buses) {
    const free = s.exits.filter((x) => x.bar === b.id && !x.line)
    const mine = wires.filter((w) => w.e.includes(b.id) && !(w.c.kind === 'electrolyser' && w.e[0] === b.id)).map((w) => ({ id: w.c.id, to: middle.get(home.get(w.e[0] === b.id ? w.e[1] : w.e[0])!) ?? 0 })).sort((p, q) => p.to - q.to)
    mine.forEach((w, k) => { if (free[k]) free[k].line = w.id })
    for (const w of wires) if (w.c.kind === 'electrolyser' && w.e[0] === b.id) { const d = s.devices.find((x) => x.id === w.c.id)!; s.exits.push({ line: w.c.id, bar: b.id, x: d.x + STEP - 1, y: d.y + 20, way: 'down', from: d }) }
  }
  return sites
}

/** Rows from north to south, each from west to east. Sites without a position follow their neighbours at the end. */
function arrange(sites: Site[], all: Record<string, Component>, circuits: number) {
  const place = (s: Site) => {
    const c = [all[s.id], ...s.buses.map((b) => all[b.id])].find((x) => x?.location)
    return c?.location ?? null
  }
  // Hydrogen has a drawing of its own below the electrical network.
  const gas = (s: Site) => s.buses.every((b) => all[b.id].kind === 'hydrogen_node')
  const located = sites.filter((s) => place(s) && !gas(s)).sort((a, b) => place(b)!.lat - place(a)!.lat)
  const rest = [...sites.filter((s) => !place(s) && !gas(s)), ...sites.filter(gas).sort((a, b) => (place(a)?.lon ?? 0) - (place(b)?.lon ?? 0))]
  const aside = 116 + Math.min(150, circuits)
  const cut = (list: Site[], each: number) => Array.from({ length: Math.ceil(list.length / each) }, (_, i) => list.slice(i * each, (i + 1) * each))
  const wide = (l: Site[]) => l.reduce((a, s) => a + s.width, 0) + (l.length - 1) * aside
  const between = (n: number) => 104 + Math.min(160, (circuits / n) * 9)
  // As many rows as give the drawing the shape of a screen.
  let lines: Site[][] = []
  let best = Infinity
  for (let rows = 1; rows <= Math.max(1, Math.min(14, located.length)); rows++) {
    const each = Math.ceil(located.length / rows) || 1
    const tried = [...cut(located, each).map((l) => l.sort((a, b) => place(a)!.lon - place(b)!.lon)), ...cut(rest, Math.max(each, Math.ceil(Math.sqrt(rest.length * 1.8)), 1))]
    const size = Math.max(Math.max(...tried.map(wide), 0) / 1.9, tried.reduce((a, l) => a + Math.max(...l.map((s) => s.height)) + between(tried.length), 0))
    if (size < best) [best, lines] = [size, tried]
  }
  const total = Math.max(...lines.map(wide), 0)
  let y = 0
  for (const line of lines) {
    const width = line.reduce((a, s) => a + s.width, 0)
    const gap = line.length > 1 ? Math.min(aside + 180, (total - width) / (line.length - 1)) : 0
    let x = (total - width - gap * (line.length - 1)) / 2
    for (const s of line) {
      s.x = Math.round(x)
      s.y = y
      x += s.width + gap
    }
    y += Math.max(...line.map((s) => s.height)) + between(lines.length)
  }
}
