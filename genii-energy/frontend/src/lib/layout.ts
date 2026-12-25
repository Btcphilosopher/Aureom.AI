import type { Component } from './types'

/** Where things stand on the single-line diagram. Substations keep their rough geography: north is up, west is left. */
export interface Slot { id: string; x: number; y: number }
export interface Site { id: string; name: string; x: number; y: number; width: number; height: number; buses: { id: string; x: number; y: number; width: number }[]; devices: Slot[] }

export const STEP = 88
export const BUS_GAP = 172
export const HEAD = 44
const MARGIN = 26

const DEVICES = new Set(['generator', 'wind_farm', 'solar_farm', 'storage', 'load', 'distribution_network', 'external_grid', 'electrolyser', 'shunt', 'hydrogen_store'])
export const isDevice = (c: Component) => DEVICES.has(c.kind)
export const isBar = (c: Component) => c.kind === 'bus' || c.kind === 'hydrogen_node'

export function siteOf(bar: Component, all: Record<string, Component>): string {
  return typeof bar.substation === 'string' && all[bar.substation] ? bar.substation : bar.id
}
export const busOf = (c: Component) => String(c.bus ?? c.node ?? '')

export function layout(all: Record<string, Component>): Site[] {
  const list = Object.values(all)
  const bars = list.filter(isBar)
  const groups = new Map<string, Component[]>()
  for (const b of bars) groups.set(siteOf(b, all), [...(groups.get(siteOf(b, all)) ?? []), b])
  const sites: Site[] = []
  for (const [id, members] of groups) {
    members.sort((a, b) => Number(b.v_nom_kv ?? 0) - Number(a.v_nom_kv ?? 0) || a.name.localeCompare(b.name))
    const inside = new Set(members.map((m) => m.id))
    const trafos = list.filter((c) => c.kind === 'transformer' && inside.has(String(c.bus_hv)) && inside.has(String(c.bus_lv)))
    const site: Site = { id, name: all[id].name, x: 0, y: 0, width: 0, height: 0, buses: [], devices: [] }
    // Transformers take the first columns, and the devices of a busbar stand beside them.
    const columns = members.map((m) => {
      const t = trafos.filter((c) => c.bus_hv === m.id || c.bus_lv === m.id)
      const d = list.filter((c) => isDevice(c) && busOf(c) === m.id).sort((a, b) => a.kind.localeCompare(b.kind) || a.name.localeCompare(b.name))
      return { m, t, d }
    })
    const lead = trafos.length
    const widest = Math.max(...columns.map((c) => lead + c.d.length), 2)
    site.width = widest * STEP + 2 * MARGIN
    const row = new Map<string, number>()
    columns.forEach(({ m, d }, i) => {
      const y = HEAD + 34 + i * BUS_GAP
      row.set(m.id, y)
      site.buses.push({ id: m.id, x: MARGIN, y, width: Math.max(lead + d.length, 2) * STEP })
      d.forEach((c, k) => site.devices.push({ id: c.id, x: MARGIN + (lead + k) * STEP, y: y + 34 }))
    })
    trafos.forEach((c, k) => site.devices.push({ id: c.id, x: MARGIN + k * STEP, y: ((row.get(String(c.bus_hv)) ?? 0) + (row.get(String(c.bus_lv)) ?? 0)) / 2 - 24 }))
    site.height = HEAD + 34 + (members.length - 1) * BUS_GAP + (columns.at(-1)!.d.length ? 136 : 40)
    sites.push(site)
  }
  arrange(sites, all)
  return sites
}

/** Rows from north to south, each from west to east. Sites without a position follow their neighbours at the end. */
function arrange(sites: Site[], all: Record<string, Component>) {
  const place = (s: Site) => {
    const c = [all[s.id], ...s.buses.map((b) => all[b.id])].find((x) => x?.location)
    return c?.location ?? null
  }
  const located = sites.filter(place).sort((a, b) => place(b)!.lat - place(a)!.lat)
  const rest = sites.filter((s) => !place(s))
  const rows = Math.max(1, Math.round(Math.sqrt(located.length / 1.8)))
  const each = Math.ceil(located.length / rows)
  const lines: Site[][] = []
  for (let i = 0; i < located.length; i += each) lines.push(located.slice(i, i + each).sort((a, b) => place(a)!.lon - place(b)!.lon))
  const per = Math.max(each, 3)
  for (let i = 0; i < rest.length; i += per) lines.push(rest.slice(i, i + per))
  const total = Math.max(...lines.map((l) => l.reduce((a, s) => a + s.width, 0) + (l.length - 1) * 130), 0)
  let y = 0
  for (const line of lines) {
    const width = line.reduce((a, s) => a + s.width, 0)
    const gap = line.length > 1 ? Math.min(260, (total - width) / (line.length - 1)) : 0
    let x = (total - width - gap * (line.length - 1)) / 2
    for (const s of line) {
      s.x = Math.round(x)
      s.y = y
      x += s.width + gap
    }
    y += Math.max(...line.map((s) => s.height)) + 110
  }
}
