import { useQuery } from '@tanstack/react-query'
import type { FeatureCollection, MultiPolygon, Point } from 'geojson'
import { useEffect, useRef } from 'react'
import * as THREE from 'three'
import { OrbitControls } from 'three/addons/controls/OrbitControls.js'
import { api } from '../lib/api'
import { layerOf, loadingColour, volts, voltageColour } from '../lib/assets'
import { num } from '../lib/format'
import type { Reading } from '../lib/readings'
import type { Component } from '../lib/types'
import { useDesk } from '../state'
import { Empty, Loading } from './ui'

const paint = (c: string, more: THREE.MeshStandardMaterialParameters = {}) => new THREE.MeshStandardMaterial({ color: c, roughness: 0.75, metalness: 0.1, ...more })
const box = (w: number, h: number, d: number, m: THREE.Material, x = 0, y = h / 2, z = 0) => { const o = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), m); o.position.set(x, y, z); return o }
const rod = (r1: number, r2: number, h: number, m: THREE.Material, x = 0, y = h / 2, z = 0, sides = 16) => { const o = new THREE.Mesh(new THREE.CylinderGeometry(r1, r2, h, sides), m); o.position.set(x, y, z); return o }

/** One asset. `live` moves it to a share of its rating or a filling; without a result everything stands still. */
interface Thing { group: THREE.Group; live?: (share: number | undefined, fill: number | undefined, dt: number) => void }

function build(c: Component, all: Record<string, Component>): Thing {
  const g = new THREE.Group()
  const white = paint('#dfe7f1')
  const grey = paint('#6c8099')
  const dark = paint('#33475f')
  const layer = layerOf(c, all)
  if (layer === 'wind') {
    const rotors: THREE.Group[] = []
    for (const [x, z] of [[0, 0], [3.4, 2], [-3.2, 2.4]]) {
      g.add(rod(0.09, 0.19, 5.6, white, x, 2.8, z))
      const r = new THREE.Group()
      r.position.set(x, 5.6, z + 0.25)
      for (let k = 0; k < 3; k++) { const b = box(0.2, 2.5, 0.06, white, 0, 1.25); const h = new THREE.Group(); h.add(b); h.rotation.z = (k * 2 * Math.PI) / 3; r.add(h) }
      rotors.push(r)
      g.add(r)
    }
    if (c.offshore) g.add(rod(4.6, 4.6, 0.06, paint('#1c3a5c', { transparent: true, opacity: 0.8 }), 0, 0.03, 1.2, 40))
    return { group: g, live: (s, _, dt) => rotors.forEach((r, k) => (r.rotation.z -= (s ?? 0) * dt * (3.4 + k * 0.2))) }
  }
  if (layer === 'solar') {
    const m = paint('#1d4e86', { emissive: '#d28e05', emissiveIntensity: 0, metalness: 0.4, roughness: 0.35 })
    for (let r = 0; r < 4; r++) { const p = box(5, 0.08, 1, m, 0, 0.6, r * 1.6 - 2.4); p.rotation.x = 0.55; g.add(p) }
    return { group: g, live: (s) => { m.emissiveIntensity = 0.75 * (s ?? 0) } }
  }
  if (layer === 'power' || layer === 'nuclear') {
    g.add(box(3.4, 1.8, 2.2, grey, -1.4))
    const tower = new THREE.Mesh(new THREE.LatheGeometry([[1.5, 0], [1.05, 1.9], [0.95, 2.7], [1.15, 3.7]].map(([x, y]) => new THREE.Vector2(x, y)), 28), paint('#c4cfdc', { side: THREE.DoubleSide }))
    tower.position.x = 2
    g.add(tower)
    if (layer === 'nuclear') { const dome = new THREE.Mesh(new THREE.SphereGeometry(1, 24, 12, 0, 7, 0, Math.PI / 2), paint('#9887ef')); dome.position.set(-1.6, 1.8, 0); g.add(dome) } else g.add(rod(0.16, 0.22, 4.4, paint('#e76624'), -2.4, 2.2, 0.6))
    const steam = [0, 1, 2, 3].map((k) => { const s = new THREE.Mesh(new THREE.SphereGeometry(0.75, 12, 10), new THREE.MeshBasicMaterial({ color: '#e9eff7', transparent: true, opacity: 0 })); g.add(s); return { s, t: k / 4 } })
    return { group: g, live: (x, _, dt) => steam.forEach((p) => { p.t = (p.t + dt * 0.22) % 1; p.s.position.set(2 + p.t * 1.1, 3.8 + p.t * 3, 0); p.s.scale.setScalar(0.6 + p.t); (p.s.material as THREE.MeshBasicMaterial).opacity = 0.36 * (x ?? 0) * (1 - p.t) }) }
  }
  if (layer === 'battery') {
    const bars: THREE.Mesh[] = []
    for (let k = 0; k < 4; k++) {
      g.add(box(2.6, 1.1, 0.8, white, 0, 0.55, k * 1.15 - 1.7))
      const b = box(2.5, 0.16, 0.84, paint('#e24d8b', { emissive: '#e24d8b', emissiveIntensity: 0.4 }), 0, 0.55, k * 1.15 - 1.7)
      bars.push(b)
      g.add(b)
    }
    return { group: g, live: (_, fill) => bars.forEach((b) => { const f = fill ?? 0; b.visible = f > 0; b.scale.x = Math.max(f, 0.001); b.position.x = -1.25 * (1 - f) }) }
  }
  if (layer === 'pumped') {
    g.add(rod(1.6, 2.6, 3, dark, -2, 1.5, 0, 28))
    const upper = rod(1.45, 1.45, 0.5, paint('#338ced', { emissive: '#338ced', emissiveIntensity: 0.25 }), -2, 3.05, 0, 28)
    g.add(upper, rod(1.7, 1.7, 0.12, paint('#1f5d9e'), 2.2, 0.06, 0, 28), box(1, 0.7, 1, grey, 0.6))
    return { group: g, live: (_, fill) => { upper.scale.y = 0.1 + 0.9 * (fill ?? 0) } }
  }
  if (layer.startsWith('h2')) {
    const m = paint('#63c7d9', { emissive: '#63c7d9', emissiveIntensity: 0 })
    if (c.kind === 'hydrogen_store') g.add(new THREE.Mesh(new THREE.SphereGeometry(1.2, 24, 16), m).translateY(1.4))
    else if (c.kind === 'electrolyser') { g.add(box(3, 1.2, 1.6, white)); for (const x of [-0.9, 0, 0.9]) g.add(rod(0.3, 0.3, 1.8, m, x, 0.9, 1.4)) } else g.add(rod(0.7, 0.7, 0.4, m))
    return { group: g, live: (s) => { m.emissiveIntensity = 0.7 * (s ?? 0) } }
  }
  if (c.kind === 'load' || c.kind === 'distribution_network') {
    const m = paint('#4f6480', { emissive: '#ffd9a0', emissiveIntensity: 0 })
    if (layer === 'industrial') { g.add(box(3.4, 1.2, 2, m)); g.add(rod(0.14, 0.18, 2.8, grey, 1, 1.4, 0.4), rod(0.14, 0.18, 2.4, grey, 0.4, 1.2, 0.4)) } else for (const [x, z, h] of [[-1.3, 0, 1.6], [0, 0.6, 2.6], [1.3, -0.2, 1.9], [0.2, -1.3, 1.2], [-1, 1.4, 1], [1.4, 1.3, 1.1]]) g.add(box(0.95, h, 0.95, m, x, h / 2, z))
    return { group: g, live: (s) => { m.emissiveIntensity = 0.55 * (s ?? 0) } }
  }
  if (layer === 'interconnector') { g.add(box(2.4, 1.4, 1.8, grey), box(1, 0.9, 1, paint('#0aac23'), 1.9)); return { group: g } }
  g.add(box(2.6, 0.12, 2.2, dark))
  for (const x of [-0.8, 0, 0.8]) { g.add(rod(0.05, 0.05, 1.3, white, x, 0.7, 0.5), rod(0.05, 0.05, 1.3, white, x, 0.7, -0.5)) }
  g.add(box(2, 0.06, 0.06, white, 0, 1.35, 0.5), box(2, 0.06, 0.06, white, 0, 1.35, -0.5))
  return { group: g }
}

const rating = (c: Component) => Number(c.p_max_mw ?? c.p_ac_mw ?? c.p_discharge_mw ?? c.p_peak_mw ?? c.p_mw ?? c.import_max_mw ?? 0)
const SPAN = 120

/** The system as a landscape. Positions come from the model, movement and light from the result; assets are drawn far larger than life. */
export default function Scene({ reading, height = 620 }: { reading: Reading | null; height?: number }) {
  const { opened, modelId, choose, chosen } = useDesk()
  const box_ = useRef<HTMLDivElement>(null)
  const names = useRef<HTMLDivElement>(null)
  const now = useRef<Reading | null>(reading)
  const marked = useRef<string | null>(chosen)
  now.current = reading
  marked.current = chosen
  const doc = opened?.version.document
  const places = useQuery({ queryKey: ['geojson', modelId, opened?.version.number], queryFn: () => api<FeatureCollection>(`/models/${modelId}/geojson`), enabled: Boolean(opened) })
  const land = useQuery({ queryKey: ['basemap'], queryFn: async () => (await fetch('/basemap.json')).json() as Promise<FeatureCollection<MultiPolygon>>, staleTime: Infinity })
  const points = places.data?.features.filter((f) => f.geometry.type === 'Point').length ?? 0

  useEffect(() => {
    if (!box_.current || !names.current || !doc || !places.data || !land.data || !points) return
    const host = box_.current
    const layer = names.current
    const all = doc.components
    const still = window.matchMedia('(prefers-reduced-motion: reduce)').matches
    const spots = places.data.features.filter((f) => f.geometry.type === 'Point').map((f) => (f.geometry as Point).coordinates)
    const [w, e, s, n] = [Math.min(...spots.map((p) => p[0])), Math.max(...spots.map((p) => p[0])), Math.min(...spots.map((p) => p[1])), Math.max(...spots.map((p) => p[1]))]
    const [mx, my] = [(w + e) / 2, (s + n) / 2]
    const squeeze = Math.cos((my * Math.PI) / 180)
    const scale = SPAN / Math.max((e - w) * squeeze, n - s, 0.05)
    const at = ([lon, lat]: number[]) => new THREE.Vector3((lon - mx) * squeeze * scale, 0, -(lat - my) * scale)

    const scene = new THREE.Scene()
    scene.background = new THREE.Color('#0c1727')
    scene.fog = new THREE.Fog('#0c1727', 160, 420)
    const camera = new THREE.PerspectiveCamera(42, 1, 0.5, 900)
    camera.position.set(0, 80, 112)
    const renderer = new THREE.WebGLRenderer({ antialias: true })
    renderer.setPixelRatio(Math.min(2, window.devicePixelRatio))
    host.appendChild(renderer.domElement)
    const orbit = new OrbitControls(camera, renderer.domElement)
    orbit.target.set(0, 0, 8)
    orbit.maxPolarAngle = 1.45
    orbit.minDistance = 14
    orbit.maxDistance = 260
    scene.add(new THREE.HemisphereLight('#cfe0f5', '#1a2a40', 1.7))
    const sun = new THREE.DirectionalLight('#ffffff', 2)
    sun.position.set(60, 90, 40)
    scene.add(sun)

    const ground = new THREE.MeshStandardMaterial({ color: '#1d3049', roughness: 1 })
    const reach = 260 / scale
    for (const f of land.data.features) for (const poly of f.geometry.coordinates) {
      if (!poly[0].some(([x, y]) => Math.abs(x - mx) * squeeze < reach && Math.abs(y - my) < reach)) continue
      const shape = new THREE.Shape(poly[0].map((p) => { const v = at(p); return new THREE.Vector2(v.x, -v.z) }))
      const m = new THREE.Mesh(new THREE.ExtrudeGeometry(shape, { depth: 0.5, bevelEnabled: false }), ground)
      m.rotation.x = -Math.PI / 2
      m.position.y = -0.52
      scene.add(m)
    }

    const things = new Map<string, Thing & { c: Component; label: HTMLDivElement; value: HTMLSpanElement }>()
    const used: THREE.Vector3[] = []
    for (const f of places.data.features) {
      const c = all[String(f.id)]
      if (!c || f.geometry.type !== 'Point' || (c.kind === 'bus' && c.substation) || ['transformer', 'switch', 'shunt'].includes(c.kind)) continue
      const t = build(c, all)
      const p = at((f.geometry as Point).coordinates)
      // Neighbours that would overlap at this exaggerated size step aside.
      for (let k = 0; k < 40 && used.some((u) => u.distanceTo(p) < 7.5); k++) p.set(p.x + Math.cos(k * 2.4) * 1.9, 0, p.z + Math.sin(k * 2.4) * 1.9)
      used.push(p.clone())
      t.group.position.copy(p)
      t.group.userData.id = c.id
      if (c.status !== 'in_service') t.group.traverse((o) => { if (o instanceof THREE.Mesh) o.material = new THREE.MeshStandardMaterial({ color: '#5b6f8c', transparent: true, opacity: 0.35 }) })
      scene.add(t.group)
      const label = document.createElement('div')
      const name = document.createElement('b')
      name.textContent = c.name
      const value = document.createElement('span')
      label.append(name, value)
      layer.appendChild(label)
      things.set(c.id, { ...t, c, label, value })
    }

    const spot = (id: unknown): THREE.Vector3 | null => {
      let c: Component | undefined = all[String(id)]
      for (let k = 0; c && k < 4; k++) {
        const t = things.get(c.id)
        if (t) return t.group.position
        c = all[String(c.substation ?? c.bus ?? '')]
      }
      const f = places.data!.features.find((x) => x.id === id && x.geometry.type === 'Point')
      return f ? at((f.geometry as Point).coordinates) : null
    }
    const wires: { id: string; m: THREE.LineBasicMaterial; curve: THREE.Curve<THREE.Vector3>; beads: THREE.Mesh[]; base: string }[] = []
    const bead = new THREE.SphereGeometry(0.28, 10, 8)
    for (const c of Object.values(all)) {
      const [a, b] = c.kind === 'hydrogen_pipeline' ? [spot(c.node_from), spot(c.node_to)] : ['line', 'hvdc_link'].includes(c.kind) ? [spot(c.bus_from), spot(c.bus_to)] : [null, null]
      if (!a || !b || a.distanceTo(b) < 0.5) continue
      const gas = c.kind === 'hydrogen_pipeline'
      const base = gas ? '#63c7d9' : c.kind === 'hvdc_link' ? '#0aac23' : voltageColour(volts(c, all))
      const spans = Math.max(1, Math.round(a.distanceTo(b) / 9))
      const y = gas ? 0.15 : 2.4
      const path: THREE.Vector3[] = []
      for (let k = 0; k < spans; k++) for (let q = 0; q < 8; q++) { const u = (k + q / 8) / spans; const p = a.clone().lerp(b, u); p.y = y - (gas ? 0 : 0.5 * Math.sin((Math.PI * q) / 8)); path.push(p) }
      path.push(b.clone().setY(y))
      const m = new THREE.LineBasicMaterial({ color: base })
      scene.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints(path), m))
      if (!gas && c.construction !== 'cable') for (let k = 1; k < spans; k++) { const p = a.clone().lerp(b, k / spans); scene.add(rod(0.03, 0.22, 2.5, paint('#8ea2ba'), p.x, 1.25, p.z, 4)) }
      const beads = [0, 1, 2].map(() => { const o = new THREE.Mesh(bead, new THREE.MeshBasicMaterial({ color: '#e9eff7' })); o.visible = false; scene.add(o); return o })
      wires.push({ id: c.id, m, curve: new THREE.CatmullRomCurve3(path), beads, base })
    }

    const ring = new THREE.Mesh(new THREE.RingGeometry(4.6, 5, 48), new THREE.MeshBasicMaterial({ color: '#63c7d9', side: THREE.DoubleSide }))
    ring.rotation.x = -Math.PI / 2
    ring.position.y = 0.05
    scene.add(ring)
    const resize = () => { const [x, y] = [host.clientWidth, host.clientHeight]; renderer.setSize(x, y); camera.aspect = x / Math.max(1, y); camera.updateProjectionMatrix() }
    const o = new ResizeObserver(resize)
    o.observe(host)
    resize()

    const ray = new THREE.Raycaster()
    let from = [0, 0]
    const down = (ev: PointerEvent) => { from = [ev.clientX, ev.clientY] }
    const up = (ev: PointerEvent) => {
      if (Math.hypot(ev.clientX - from[0], ev.clientY - from[1]) > 5) return
      const r = renderer.domElement.getBoundingClientRect()
      ray.setFromCamera(new THREE.Vector2(((ev.clientX - r.left) / r.width) * 2 - 1, 1 - ((ev.clientY - r.top) / r.height) * 2), camera)
      let hit: THREE.Object3D | null = ray.intersectObjects([...things.values()].map((t) => t.group), true)[0]?.object ?? null
      while (hit && !hit.userData.id) hit = hit.parent
      choose(hit ? String(hit.userData.id) : null)
    }
    renderer.domElement.addEventListener('pointerdown', down)
    renderer.domElement.addEventListener('pointerup', up)

    let last = performance.now()
    let run = 0
    let phase = 0
    const v = new THREE.Vector3()
    renderer.setAnimationLoop((t) => {
      const dt = still ? 0 : Math.min(0.1, Math.max(0, (t - last) / 1000))
      last = t
      phase += dt
      const r = now.current
      for (const x of things.values()) {
        const p = r?.power?.[x.c.id]
        x.live?.(p === undefined ? undefined : Math.min(1, Math.abs(p) / (rating(x.c) || 1)), r?.soc?.[x.c.id], dt)
      }
      for (const x of wires) {
        const load = r?.loading?.[x.id]
        const flow = r?.flow?.[x.id]
        x.m.color.set(load === undefined ? x.base : loadingColour(load))
        x.beads.forEach((b, k) => {
          b.visible = flow !== undefined && Math.abs(flow) > 0.5
          if (!b.visible) return
          const u = (phase * (0.05 + 0.0025 * Math.min(100, load ?? 30)) + k / 3) % 1
          b.position.copy(x.curve.getPoint(flow! >= 0 ? u : 1 - u))
        })
      }
      const on = marked.current ? things.get(marked.current) : undefined
      ring.visible = Boolean(on)
      if (on) ring.position.set(on.group.position.x, 0.05, on.group.position.z)
      orbit.update()
      renderer.render(scene, camera)
      if (run++ % 2 === 0) {
        const [hw, hh] = [host.clientWidth / 2, host.clientHeight / 2]
        const taken: [number, number][] = []
        const near = [...things.values()].map((x) => ({ x, d: v.copy(x.group.position).distanceTo(camera.position) })).sort((a, b) => (a.x.c.id === marked.current ? -1 : b.x.c.id === marked.current ? 1 : a.d - b.d))
        for (const { x } of near) {
          v.copy(x.group.position).setY(-0.6).project(camera)
          const [px, py] = [hw + v.x * hw, hh - v.y * hh]
          const clear = v.z < 1 && !taken.some(([a, b]) => Math.abs(a - px) < 118 && Math.abs(b - py) < 34)
          x.label.style.visibility = clear ? 'visible' : 'hidden'
          if (!clear) continue
          taken.push([px, py])
          x.label.style.transform = `translate(${px.toFixed(1)}px,${py.toFixed(1)}px) translate(-50%,4px)`
          const p = r?.power?.[x.c.id]
          const f = r?.soc?.[x.c.id]
          const text = [p !== undefined ? `${num(p, 3)} MW` : '', f !== undefined ? `${Math.round(f * 100)} % full` : ''].filter(Boolean).join(', ')
          if (x.value.textContent !== text) x.value.textContent = text
        }
      }
    })
    return () => {
      renderer.setAnimationLoop(null)
      o.disconnect()
      orbit.dispose()
      scene.traverse((x) => { if (x instanceof THREE.Mesh || x instanceof THREE.Line) { x.geometry.dispose(); for (const m of [x.material].flat()) m.dispose() } })
      renderer.dispose()
      renderer.domElement.remove()
      layer.replaceChildren()
    }
  }, [doc, places.data, land.data, points, choose])

  if (places.isLoading || land.isLoading) return <Loading what="Building the site view" />
  if (!points) return <Empty title="Nothing has a position">Give the components of the model a position on the map, and they appear here.</Empty>
  return <div className="scene" style={{ height }} role="img" aria-label="Site view of the energy system"><div ref={box_} className="scene-canvas" /><div ref={names} className="scene-names" /></div>
}
