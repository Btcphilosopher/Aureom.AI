import type { Definition, Graph, NodeSpec, NodeType } from '../components/types'

export const EMPTY: Definition = {
  name: 'New workflow', description: '', nodes: [], edges: [], inputs: [], outputs: {}, completion: [], timeout: 3600, concurrency: 4, schedule: null, trigger: null,
}

/** A workflow from a file, where whatever has its usual value may have been left out. */
export function complete(d: Partial<Definition>): Definition {
  const graph = (g: Partial<Graph>): Graph => ({
    nodes: g.nodes!.map((n) => ({ ...n, name: n.name || n.type, params: n.params ?? {}, body: n.body ? graph(n.body) : null })),
    edges: (g.edges ?? []).map((e) => ({ ...e, port: e.port ?? 'default' })),
  })
  const inputs = (d.inputs ?? []).map((i) => ({ ...i, label: i.label ?? i.name, type: i.type ?? 'text', required: i.required ?? true, default: i.default ?? null, description: i.description ?? '' }))
  const schedule = d.schedule ? { ...d.schedule, timezone: d.schedule.timezone ?? 'UTC' } : null
  const trigger = d.trigger ? { ...d.trigger, config: d.trigger.config ?? {}, input: d.trigger.input ?? null } : null
  return { ...EMPTY, ...d, ...graph(d), inputs, schedule, trigger }
}

/** The graph inside the loops that are open, outermost first. */
export const inside = (d: Definition, path: string[]): Graph =>
  path.reduce<Graph>((g, id) => g.nodes.find((n) => n.id === id)?.body ?? { nodes: [], edges: [] }, d)

export function replaceInside<G extends Graph>(g: G, path: string[], change: (g: Graph) => Graph): G {
  const [first, ...rest] = path
  if (first === undefined) return { ...g, ...change({ nodes: g.nodes, edges: g.edges }) }
  return { ...g, nodes: g.nodes.map((n) => (n.id === first ? { ...n, body: replaceInside(n.body ?? { nodes: [], edges: [] }, rest, change) } : n)) }
}

export const every = (g: Graph): NodeSpec[] => g.nodes.flatMap((n) => [n, ...(n.body ? every(n.body) : [])])

const STEP_X = 264
const STEP_Y = 128

/** Steps one below the other in the order they run, branches side by side. */
export function arrange(g: Graph): Graph {
  const into = new Map(g.nodes.map((n) => [n.id, g.edges.filter((e) => e.target === n.id).map((e) => e.source)]))
  const row = new Map<string, number>()
  const depth = (id: string, seen: Set<string>): number => {
    const known = row.get(id)
    if (known !== undefined) return known
    if (seen.has(id)) return 0
    const before = (into.get(id) ?? []).filter((x) => into.has(x))
    const r = before.length ? Math.max(...before.map((x) => depth(x, new Set([...seen, id])))) + 1 : 0
    row.set(id, r)
    return r
  }
  g.nodes.forEach((n) => depth(n.id, new Set()))
  const x = new Map<string, number>()
  const rows = Math.max(-1, ...row.values()) + 1
  for (let r = 0; r < rows; r++) {
    const wanted = g.nodes.filter((n) => row.get(n.id) === r).map((n) => {
      const before = into.get(n.id)!.filter((p) => x.has(p))
      // Where a step branches, its followers spread out in the order of its ports.
      const at = before.map((p) => {
        const followers = g.edges.filter((e) => e.source === p && row.get(e.target) === r).map((e) => e.target)
        return x.get(p)! + (followers.indexOf(n.id) - (followers.length - 1) / 2) * STEP_X
      })
      return { id: n.id, at: at.length ? at.reduce((a, b) => a + b, 0) / at.length : 0 }
    }).sort((a, b) => a.at - b.at)
    let last = -Infinity
    const placed = wanted.map((w) => { last = Math.max(w.at, last + STEP_X); return { ...w, to: last } })
    const shift = placed.length ? placed.reduce((s, p) => s + p.at - p.to, 0) / placed.length : 0
    placed.forEach((p) => x.set(p.id, p.to + shift))
  }
  return { ...g, nodes: g.nodes.map((n) => ({ ...n, position: { x: Math.round(x.get(n.id) ?? 0), y: (row.get(n.id) ?? 0) * STEP_Y }, body: n.body ? arrange(n.body) : n.body })) }
}

/** Workflows made by the planner or a template carry no positions of their own. */
export function placed<G extends Graph>(g: G): G {
  if (g.nodes.some((n) => !n.position)) return { ...g, ...arrange({ nodes: g.nodes, edges: g.edges }) }
  return { ...g, nodes: g.nodes.map((n) => (n.body ? { ...n, body: placed(n.body) } : n)) }
}

export function freeId(d: Definition, type: string): string {
  const base = (type.split('.').pop() ?? 'step').replace(/[^a-z0-9_]/g, '_')
  const used = new Set(every(d).map((n) => n.id))
  let id = base
  for (let i = 2; used.has(id); i++) id = `${base}_${i}`
  return id
}

/** Give a step another id and follow it through everything that refers to it. */
export function rename(d: Definition, from: string, to: string): Definition {
  const text = JSON.stringify(d.nodes) // references are plain text inside values, so they can be replaced as text
  const ref = new RegExp(`(\\{\\{\\s*steps\\.)${from}(?=[.\\s?}[])`, 'g')
  const swap = (g: Graph): Graph => ({
    nodes: g.nodes.map((n) => ({ ...n, id: n.id === from ? to : n.id, params: covers(n.params, from, to), body: n.body ? swap(n.body) : n.body })),
    edges: g.edges.map((e) => ({ ...e, source: e.source === from ? to : e.source, target: e.target === from ? to : e.target })),
  })
  const nodes = JSON.parse(text.replace(ref, `$1${to}`)) as NodeSpec[]
  const rest = JSON.parse(JSON.stringify({ outputs: d.outputs, completion: d.completion }).replace(ref, `$1${to}`)) as Pick<Definition, 'outputs' | 'completion'>
  return { ...d, ...rest, ...swap({ nodes, edges: d.edges }) }
}
const covers = (params: NodeSpec['params'], from: string, to: string) =>
  Array.isArray(params.covers) ? { ...params, covers: params.covers.map((c) => (c === from ? to : c)) } : params

export interface Reference { text: string; label: string; from: string }

/** Everything a step may refer to: what the run was given and what came out of the steps before it. */
export function references(d: Definition, path: string[], id: string | null, kinds: Map<string, NodeType>): Reference[] {
  const out: Reference[] = d.inputs.map((i) => ({ text: `{{ inputs.${i.name} }}`, label: i.label || i.name, from: 'Asked at the start' }))
  if (path.length) out.push({ text: '{{ item }}', label: 'The current item', from: 'This loop' }, { text: '{{ index }}', label: 'Its number', from: 'This loop' })
  const upstream = (g: Graph, target: string | null) => {
    if (target === null) return g.nodes
    const found = new Set<string>()
    const walk = (x: string) => g.edges.filter((e) => e.target === x).forEach((e) => { if (!found.has(e.source)) { found.add(e.source); walk(e.source) } })
    walk(target)
    return g.nodes.filter((n) => found.has(n.id))
  }
  const levels = path.map((loop, i) => upstream(inside(d, path.slice(0, i)), loop))
  for (const n of [...levels.flat(), ...upstream(inside(d, path), id)])
    for (const [name, about] of Object.entries(kinds.get(n.type)?.outputs ?? {})) out.push({ text: `{{ steps.${n.id}.${name} }}`, label: about || name, from: n.name || n.id })
  return out
}

/** Steps in the order they run, for the preview. */
export function inOrder(g: Graph): { node: NodeSpec; depth: number }[] {
  const left = new Map(g.nodes.map((n) => [n.id, g.edges.filter((e) => e.target === n.id && g.nodes.some((x) => x.id === e.source)).length]))
  const done: { node: NodeSpec; depth: number }[] = []
  const queue = g.nodes.filter((n) => left.get(n.id) === 0)
  while (queue.length) {
    const n = queue.shift()!
    done.push({ node: n, depth: 0 }, ...(n.body ? inOrder(n.body).map((x) => ({ ...x, depth: x.depth + 1 })) : []))
    for (const e of g.edges.filter((x) => x.source === n.id)) {
      const k = (left.get(e.target) ?? 0) - 1
      left.set(e.target, k)
      const next = g.nodes.find((x) => x.id === e.target)
      if (k === 0 && next) queue.unshift(next)
    }
  }
  return done
}
