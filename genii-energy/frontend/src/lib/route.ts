/** Paths of circuits on the single-line diagram: right angles only, around substations, side by side where they share a way. */
export type Spot = [number, number]
export interface Box { id: string; x: number; y: number; width: number; height: number }
/** Where a circuit leaves a substation. `lead` runs inside the box, from the busbar to its edge at `x`. */
export interface End { site: string; lead: Spot[]; x: number; way: 'up' | 'down' }
export interface Wire { id: string; from: End; to: End; label: string }
export interface Path { points: Spot[]; label: Spot; arrow: { at: Spot; angle: number } }

const CLEAR = 34
const LANE = 13
const TURN = 70

export function route(boxes: Box[], wires: Wire[]): Map<string, Path> {
  const at = new Map(boxes.map((b) => [b.id, b]))
  const raw: { w: Wire; points: Spot[] }[] = []
  for (const w of wires) {
    const [s, t] = [at.get(w.from.site), at.get(w.to.site)]
    if (!s || !t) continue
    const a = gate(s, w.from)
    const b = gate(t, w.to)
    const middle = search(boxes, a, b) ?? [a, [b[0], a[1]] as Spot, b]
    raw.push({ w, points: straight([...w.from.lead, ...middle, ...[...w.to.lead].reverse()]) })
  }
  spread(raw.map((r) => r.points), raw.map((r) => [r.w.from.lead.length, r.w.to.lead.length]))
  const out = new Map<string, Path>()
  const taken: Box[] = []
  for (const { w, points } of raw) out.set(w.id, { points, label: place(points, w.label, taken, boxes), arrow: middle(points) })
  return out
}

const gate = (b: Box, e: End): Spot => [e.x, e.way === 'up' ? b.y - CLEAR : b.y + b.height + CLEAR]

/** Shortest way with few turns through the free space beside the boxes. */
function search(all: Box[], a: Spot, b: Spot): Spot[] | null {
  for (const reach of [240, Infinity]) {
    const [l, r, t, u] = [Math.min(a[0], b[0]) - reach, Math.max(a[0], b[0]) + reach, Math.min(a[1], b[1]) - reach, Math.max(a[1], b[1]) + reach]
    const near = all.filter((q) => q.x < r && q.x + q.width > l && q.y < u && q.y + q.height > t)
    const found = walk(near, a, b)
    if (found) return found
  }
  return null
}

function walk(boxes: Box[], a: Spot, b: Spot): Spot[] | null {
  const sorted = (v: number[]) => [...new Set(v.map(Math.round))].sort((p, q) => p - q)
  const xs = sorted([a[0], b[0], ...boxes.flatMap((q) => [q.x - CLEAR, q.x + q.width + CLEAR])])
  const ys = sorted([a[1], b[1], ...boxes.flatMap((q) => [q.y - CLEAR, q.y + q.height + CLEAR])])
  const free = (x1: number, y1: number, x2: number, y2: number) => !boxes.some((q) => Math.max(x1, x2) > q.x - 8 && Math.min(x1, x2) < q.x + q.width + 8 && Math.max(y1, y2) > q.y - 8 && Math.min(y1, y2) < q.y + q.height + 8)
  const n = xs.length
  const key = (i: number, j: number, d: number) => (j * n + i) * 2 + d
  const start = [xs.indexOf(Math.round(a[0])), ys.indexOf(Math.round(a[1]))]
  const goal = [xs.indexOf(Math.round(b[0])), ys.indexOf(Math.round(b[1]))]
  const cost = new Float64Array(n * ys.length * 2).fill(Infinity)
  const from = new Int32Array(n * ys.length * 2).fill(-1)
  const heap: [number, number][] = []
  const push = (c: number, k: number) => {
    let i = heap.push([c, k]) - 1
    while (i && heap[(i - 1) >> 1][0] > heap[i][0]) { const p = (i - 1) >> 1; [heap[p], heap[i]] = [heap[i], heap[p]]; i = p }
  }
  const pop = () => {
    const top = heap[0]
    const last = heap.pop()!
    if (heap.length) {
      heap[0] = last
      for (let i = 0; ;) {
        let m = i
        for (const c of [2 * i + 1, 2 * i + 2]) if (c < heap.length && heap[c][0] < heap[m][0]) m = c
        if (m === i) break
        ;[heap[m], heap[i]] = [heap[i], heap[m]]
        i = m
      }
    }
    return top
  }
  // Direction 1 is vertical, the way a circuit leaves its substation.
  cost[key(start[0], start[1], 1)] = 0
  push(0, key(start[0], start[1], 1))
  while (heap.length) {
    const [c, k] = pop()
    if (c > cost[k]) continue
    const d = k & 1
    const i = (k >> 1) % n
    const j = Math.floor((k >> 1) / n)
    if (i === goal[0] && j === goal[1]) {
      const path: Spot[] = []
      for (let q = k; q >= 0; q = from[q]) path.unshift([xs[(q >> 1) % n], ys[Math.floor((q >> 1) / n)]])
      return path
    }
    for (const [di, dj] of [[1, 0], [-1, 0], [0, 1], [0, -1]]) {
      const [p, q] = [i + di, j + dj]
      if (p < 0 || q < 0 || p >= n || q >= ys.length || !free(xs[i], ys[j], xs[p], ys[q])) continue
      const e = dj ? 1 : 0
      const next = c + Math.abs(xs[p] - xs[i]) + Math.abs(ys[q] - ys[j]) + (e === d ? 0 : TURN)
      const m = key(p, q, e)
      if (next < cost[m] - 1e-9) { cost[m] = next; from[m] = k; push(next, m) }
    }
  }
  return null
}

export function straight(points: Spot[]): Spot[] {
  const out: Spot[] = []
  for (const p of points) {
    const [a, b] = [out.at(-2), out.at(-1)]
    if (b && b[0] === p[0] && b[1] === p[1]) continue
    if (a && b && ((a[0] === b[0] && b[0] === p[0]) || (a[1] === b[1] && b[1] === p[1]))) out[out.length - 1] = [...p]
    else out.push([...p])
  }
  return out
}

/** Circuits that share a stretch get lanes of their own. The parts inside a substation stay where they are. */
function spread(paths: Spot[][], fixed: [number, number][]) {
  for (const axis of [1, 0] as const) {
    const along = axis === 1 ? 0 : 1
    const parts = paths.flatMap((p, n) => p.slice(1).map((q, i) => ({ p, i, n, pos: q[axis], lo: Math.min(p[i][along], q[along]), hi: Math.max(p[i][along], q[along]), flat: p[i][axis] === q[axis] })).filter((s) => s.flat && s.i >= fixed[n][0] && s.i < p.length - 1 - fixed[n][1] && s.i > 0 && s.i < p.length - 2))
    parts.sort((a, b) => a.pos - b.pos)
    for (let i = 0; i < parts.length;) {
      let j = i + 1
      while (j < parts.length && parts[j].pos - parts[j - 1].pos < LANE) j++
      const group = parts.slice(i, j).sort((a, b) => a.lo - b.lo || a.hi - b.hi)
      const ends: number[] = []
      const lane = group.map((s) => {
        let k = ends.findIndex((e) => e + 18 < s.lo)
        if (k < 0) k = ends.length
        ends[k] = s.hi
        return k
      })
      const base = group.reduce((a, s) => a + s.pos, 0) / group.length
      if (group.length > 1) group.forEach((s, k) => {
        const to = Math.round(base + (lane[k] - (ends.length - 1) / 2) * LANE)
        s.p[s.i][axis] = to
        s.p[s.i + 1][axis] = to
      })
      i = j
    }
  }
}

const HIGH = 18
function place(points: Spot[], text: string, taken: Box[], boxes: Box[]): Spot {
  const wide = text.length * 6.4 + 12
  const parts = points.slice(1).map((q, i) => ({ a: points[i], b: q, long: Math.abs(q[0] - points[i][0]) + Math.abs(q[1] - points[i][1]), level: q[1] === points[i][1] })).sort((p, q) => Number(q.level) - Number(p.level) || q.long - p.long)
  const at = (p: (typeof parts)[number], f: number): Spot => [p.a[0] + (p.b[0] - p.a[0]) * f, p.a[1] + (p.b[1] - p.a[1]) * f]
  let best = at(parts[0], 0.5)
  search: for (const p of parts) {
    if (p.level ? p.long < wide + 16 : p.long < 44) continue
    for (const f of [0.5, 0.35, 0.65, 0.22, 0.78, 0.12, 0.88]) {
      const s = at(p, f)
      const hits = (q: Box, pad: number) => Math.abs(q.x + q.width / 2 - s[0]) < (q.width + wide) / 2 + pad && Math.abs(q.y + q.height / 2 - s[1]) < (q.height + HIGH) / 2 + pad
      if (!taken.some((q) => hits(q, 3)) && !boxes.some((q) => hits(q, 0))) { best = s; break search }
    }
  }
  taken.push({ id: '', x: best[0] - wide / 2, y: best[1] - HIGH / 2, width: wide, height: HIGH })
  return best
}

/** Where the arrow of the flow goes: a quarter along the longest stretch, clear of the label. */
function middle(points: Spot[]): Path['arrow'] {
  let at = 0
  let best = -1
  points.slice(1).forEach((q, i) => {
    const long = Math.abs(q[0] - points[i][0]) + Math.abs(q[1] - points[i][1])
    if (long > best) [best, at] = [long, i]
  })
  const [a, b] = [points[at], points[at + 1]]
  return { at: [a[0] + (b[0] - a[0]) * 0.16, a[1] + (b[1] - a[1]) * 0.16], angle: (Math.atan2(b[1] - a[1], b[0] - a[0]) * 180) / Math.PI }
}

export function drawn(points: Spot[], r = 6): string {
  let d = `M${points[0].join(' ')}`
  for (let i = 1; i < points.length - 1; i++) {
    const [a, p, b] = [points[i - 1], points[i], points[i + 1]]
    const back = (q: Spot): Spot => { const long = Math.hypot(q[0] - p[0], q[1] - p[1]); const k = Math.min(r, long / 2) / (long || 1); return [p[0] + (q[0] - p[0]) * k, p[1] + (q[1] - p[1]) * k] }
    d += `L${back(a).join(' ')}Q${p.join(' ')} ${back(b).join(' ')}`
  }
  return `${d}L${points.at(-1)!.join(' ')}`
}
