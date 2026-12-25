import { useQuery } from '@tanstack/react-query'
import type { Feature, FeatureCollection, Point } from 'geojson'
import { Layers, LocateFixed } from 'lucide-react'
import { LngLatBounds, Map as MapLibre, NavigationControl, ScaleControl, setWorkerUrl, type GeoJSONSource, type MapMouseEvent, type StyleSpecification } from 'maplibre-gl'
import 'maplibre-gl/dist/maplibre-gl.css'
import workerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?url'
import { useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../lib/api'
import { GLYPH, glyphOf, LAYERS, layerOf, loadingColour, LOADINGS, RING, VOLTAGES, voltageColour, volts, type Layer } from '../lib/assets'
import { num } from '../lib/format'
import type { Component } from '../lib/types'
import { useDesk } from '../state'
import { IconButton, Loading } from './ui'

setWorkerUrl(workerUrl)

/** Values of one result at one moment. Nothing here is drawn unless an engine calculated it. */
export interface Overlay { loading?: Record<string, number>; flow?: Record<string, number>; power?: Record<string, number>; soc?: Record<string, number> }

const FONT = ['IBM Plex Sans Condensed']
const EMPTY: FeatureCollection = { type: 'FeatureCollection', features: [] }
const STYLE: StyleSpecification = {
  version: 8,
  sources: {
    land: { type: 'geojson', data: '/basemap.json', attribution: 'Coasts and borders: Natural Earth' },
    lines: { type: 'geojson', data: EMPTY, promoteId: 'id' },
    points: { type: 'geojson', data: EMPTY, promoteId: 'id' },
    leaders: { type: 'geojson', data: EMPTY },
  },
  layers: [
    { id: 'sea', type: 'background', paint: { 'background-color': '#0c1727' } },
    { id: 'land', type: 'fill', source: 'land', paint: { 'fill-color': '#17253a' } },
    { id: 'border', type: 'line', source: 'land', paint: { 'line-color': '#33496a', 'line-width': 0.8 } },
    { id: 'line-on', type: 'line', source: 'lines', filter: ['==', ['get', 'id'], ''], layout: { 'line-cap': 'round' }, paint: { 'line-color': '#63c7d9', 'line-opacity': 0.55, 'line-width': ['+', ['get', 'width'], 7] } },
    { id: 'line', type: 'line', source: 'lines', filter: ['!', ['get', 'dashed']], layout: { 'line-cap': 'round' }, paint: { 'line-color': ['get', 'colour'], 'line-width': ['get', 'width'], 'line-opacity': ['get', 'opacity'] } },
    { id: 'line-dashed', type: 'line', source: 'lines', filter: ['get', 'dashed'], paint: { 'line-color': ['get', 'colour'], 'line-width': ['get', 'width'], 'line-opacity': ['get', 'opacity'], 'line-dasharray': [2.5, 1.8] } },
    { id: 'line-hit', type: 'line', source: 'lines', paint: { 'line-color': '#000', 'line-opacity': 0, 'line-width': 16 } },
    { id: 'flow', type: 'symbol', source: 'lines', filter: ['get', 'flowing'], layout: { 'symbol-placement': 'line', 'symbol-spacing': 90, 'icon-image': 'arrow', 'icon-size': 0.5, 'icon-allow-overlap': true } },
    { id: 'line-text', type: 'symbol', source: 'lines', minzoom: 6, filter: ['!=', ['get', 'text'], ''], layout: { 'symbol-placement': 'line-center', 'text-field': ['get', 'text'], 'text-font': FONT, 'text-size': 12, 'text-offset': [0, -0.9] }, paint: { 'text-color': '#e9eff7', 'text-halo-color': '#0c1727', 'text-halo-width': 1.6 } },
    { id: 'leader', type: 'line', source: 'leaders', paint: { 'line-color': '#8b9db4', 'line-width': 1 } },
    { id: 'leader-end', type: 'circle', source: 'leaders', filter: ['==', ['geometry-type'], 'Point'], paint: { 'circle-radius': 2.2, 'circle-color': '#8b9db4' } },
    { id: 'point-on', type: 'circle', source: 'points', filter: ['==', ['get', 'id'], ''], paint: { 'circle-radius': 22, 'circle-color': '#63c7d9', 'circle-opacity': 0.3, 'circle-translate': [0, 0] } },
    // Symbols come last, so they are placed first and names keep clear of them.
    { id: 'point-text', type: 'symbol', source: 'points', minzoom: 6.4, layout: { 'text-field': ['get', 'text'], 'text-font': FONT, 'text-size': 12, 'text-variable-anchor': ['top', 'bottom', 'left', 'right'], 'text-radial-offset': 1.6, 'text-justify': 'auto', 'text-optional': true, 'symbol-sort-key': ['get', 'rank'] }, paint: { 'text-color': '#e9eff7', 'text-halo-color': '#0c1727', 'text-halo-width': 1.6 } },
    { id: 'point', type: 'symbol', source: 'points', layout: { 'icon-image': ['get', 'icon'], 'icon-size': ['interpolate', ['linear'], ['zoom'], 4, 0.32, 7, 0.5, 10, 0.62], 'icon-allow-overlap': true, 'icon-padding': 0, 'symbol-sort-key': ['get', 'rank'] }, paint: { 'icon-opacity': ['get', 'opacity'] } },
  ],
}

function badge(name: string): ImageData {
  const s = 64
  const c = document.createElement('canvas')
  c.width = c.height = s
  const g = c.getContext('2d')!
  g.beginPath()
  g.arc(s / 2, s / 2, s / 2 - 3, 0, 7)
  g.fillStyle = '#101c2e'
  g.fill()
  g.lineWidth = 4.5
  g.strokeStyle = RING[name]
  g.stroke()
  g.translate(s / 2 - 20, s / 2 - 20)
  g.scale(40 / 24, 40 / 24)
  g.lineWidth = 1.9
  g.lineCap = g.lineJoin = 'round'
  g.strokeStyle = '#e9eff7'
  g.stroke(new Path2D(GLYPH[name]))
  return g.getImageData(0, 0, s, s)
}
function arrow(): ImageData {
  const c = document.createElement('canvas')
  c.width = c.height = 32
  const g = c.getContext('2d')!
  g.fillStyle = '#e9eff7'
  g.strokeStyle = '#0c1727'
  g.lineWidth = 3
  const p = new Path2D('M9 6L25 16L9 26L13 16Z')
  g.stroke(p)
  g.fill(p)
  return g.getImageData(0, 0, 32, 32)
}

/** Symbols that would cover each other step aside at this zoom, with a thin line back to where they stand. */
function settle(m: MapLibre, data: FeatureCollection) {
  const z = m.getZoom()
  const gap = 66 * (z < 7 ? 0.32 + ((Math.max(z, 4) - 4) / 3) * 0.18 : 0.5 + ((Math.min(z, 10) - 7) / 3) * 0.12)
  const true_ = data.features.map((f) => m.project((f.geometry as Point).coordinates as [number, number]))
  const at = true_.map((p, i) => ({ x: p.x + Math.cos(i * 2.4) * 0.5, y: p.y + Math.sin(i * 2.4) * 0.5 }))
  if (at.length <= 600) for (let k = 0; k < 90; k++) {
    let still = true
    for (let i = 0; i < at.length; i++) for (let j = i + 1; j < at.length; j++) {
      const [dx, dy] = [at[j].x - at[i].x, at[j].y - at[i].y]
      const d = Math.hypot(dx, dy) || 0.01
      if (d >= gap) continue
      still = false
      const push = (gap - d) / 2 / d
      at[i].x -= dx * push; at[i].y -= dy * push; at[j].x += dx * push; at[j].y += dy * push
    }
    if (still) break
  }
  const leaders: Feature[] = []
  const features = data.features.map((f, i) => {
    if (Math.hypot(at[i].x - true_[i].x, at[i].y - true_[i].y) < 4) return f
    const to = m.unproject([at[i].x, at[i].y])
    const from = (f.geometry as Point).coordinates
    leaders.push({ type: 'Feature', properties: {}, geometry: { type: 'LineString', coordinates: [from, [to.lng, to.lat]] } }, { type: 'Feature', properties: {}, geometry: { type: 'Point', coordinates: from } })
    return { ...f, geometry: { type: 'Point' as const, coordinates: [to.lng, to.lat] } }
  })
  void m.getSource<GeoJSONSource>('points')!.setData({ type: 'FeatureCollection', features })
  void m.getSource<GeoJSONSource>('leaders')!.setData({ type: 'FeatureCollection', features: leaders })
}

interface Props { overlay?: Overlay; height?: number | string; onPlace?: (at: { lon: number; lat: number }) => void; onMove?: (id: string, at: { lon: number; lat: number }) => void; start?: Layer[] }

export function SystemMap({ overlay, height = '100%', onPlace, onMove, start }: Props) {
  const { modelId, opened, chosen, choose } = useDesk()
  const [off, setOff] = useState<Set<Layer>>(() => new Set(start ? LAYERS.map((l) => l.key).filter((k) => !start.includes(k)) : []))
  const [menu, setMenu] = useState(false)
  const [ready, setReady] = useState(false)
  const box = useRef<HTMLDivElement>(null)
  const map = useRef<MapLibre | null>(null)
  const points = useRef<FeatureCollection | null>(null)
  const calls = useRef({ onPlace, onMove, choose })
  calls.current = { onPlace, onMove, choose }
  const version = opened?.version.number
  const shape = useQuery({ queryKey: ['geojson', modelId, version], queryFn: () => api<FeatureCollection>(`/models/${modelId}/geojson`), enabled: Boolean(modelId && version) })
  const parts = opened?.version.document.components
  const drawn = useMemo(() => (shape.data && parts ? dress(shape.data, parts, off, overlay) : null), [shape.data, parts, off, overlay])
  const present = useMemo(() => new Set(Object.values(parts ?? {}).map((c) => layerOf(c, parts!))), [parts])

  useEffect(() => {
    if (!box.current) return
    const m = new MapLibre({ container: box.current, style: STYLE, center: [-2.5, 54.5], zoom: 4.6, minZoom: 2, maxZoom: 13, dragRotate: false, pitchWithRotate: false, attributionControl: { compact: true } })
    m.touchZoomRotate.disableRotation()
    m.addControl(new NavigationControl({ showCompass: false }), 'bottom-right')
    m.addControl(new ScaleControl({ unit: 'metric' }), 'bottom-right')
    m.on('load', () => {
      for (const k of Object.keys(RING)) m.addImage(k, badge(k), { pixelRatio: 1 })
      m.addImage('arrow', arrow())
      setReady(true)
    })
    const pick = (e: MapMouseEvent) => {
      const hit = m.queryRenderedFeatures([[e.point.x - 5, e.point.y - 5], [e.point.x + 5, e.point.y + 5]], { layers: ['point', 'line-hit'] })
      const best = hit.find((f) => f.layer.id === 'point') ?? hit[0]
      if (calls.current.onPlace) calls.current.onPlace({ lon: Number(e.lngLat.lng.toFixed(5)), lat: Number(e.lngLat.lat.toFixed(5)) })
      else calls.current.choose(best ? String(best.properties.id) : null)
    }
    m.on('click', pick)
    m.on('zoomend', () => { if (points.current) settle(m, points.current) })
    for (const l of ['point', 'line-hit']) {
      m.on('mouseenter', l, () => (m.getCanvas().style.cursor = 'pointer'))
      m.on('mouseleave', l, () => (m.getCanvas().style.cursor = ''))
    }
    // With onMove, a component can be dragged to a new place.
    m.on('mousedown', 'point', (e) => {
      if (!calls.current.onMove || !e.features?.length) return
      e.preventDefault()
      const id = String(e.features[0].properties.id)
      const from = e.point
      m.getCanvas().style.cursor = 'grabbing'
      m.once('mouseup', (u) => {
        m.getCanvas().style.cursor = ''
        if (Math.hypot(u.point.x - from.x, u.point.y - from.y) > 6) calls.current.onMove?.(id, { lon: Number(u.lngLat.lng.toFixed(5)), lat: Number(u.lngLat.lat.toFixed(5)) })
      })
    })
    const o = new ResizeObserver(() => m.resize())
    o.observe(box.current)
    map.current = m
    return () => {
      o.disconnect()
      m.remove()
      map.current = null
      setReady(false)
    }
  }, [])

  const fitted = useRef<string | null>(null)
  const fit = () => {
    if (!map.current || !drawn) return
    const b = new LngLatBounds()
    for (const f of drawn.points.features) b.extend((f.geometry as Point).coordinates as [number, number])
    if (!b.isEmpty()) map.current.fitBounds(b, { padding: 60, maxZoom: 9, duration: 0 })
  }
  useEffect(() => {
    if (!ready || !drawn || !map.current) return
    void map.current.getSource<GeoJSONSource>('lines')!.setData(drawn.lines)
    points.current = drawn.points
    settle(map.current, drawn.points)
    if (fitted.current !== modelId && drawn.points.features.length) {
      fitted.current = modelId
      fit()
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [drawn, ready, modelId])
  useEffect(() => {
    if (!ready) return
    map.current?.setFilter('point-on', ['==', ['get', 'id'], chosen ?? ''])
    map.current?.setFilter('line-on', ['==', ['get', 'id'], chosen ?? ''])
  }, [chosen, ready])

  const placeless = parts ? Object.values(parts).filter((c) => !['bus', 'transformer', 'switch', 'shunt'].includes(c.kind)).length - (shape.data?.features.filter((f) => !['bus', 'transformer', 'switch', 'shunt'].includes(f.properties!.kind)).length ?? 0) : 0
  return (
    <div className="map" style={{ height }}>
      <div ref={box} className="map-canvas" role="application" aria-label="Map of the energy system" />
      {!ready && <div className="map-wait"><Loading what="Drawing the map" /></div>}
      <div className="map-tools">
        <IconButton label="Layers" className={menu ? 'on' : ''} onClick={() => setMenu(!menu)}><Layers size={16} /></IconButton>
        <IconButton label="Show the whole system" onClick={fit}><LocateFixed size={16} /></IconButton>
      </div>
      {menu && <div className="map-layers">{LAYERS.filter((l) => present.has(l.key)).map((l) => <label key={l.key}><input type="checkbox" checked={!off.has(l.key)} onChange={() => { const n = new Set(off); if (!n.delete(l.key)) n.add(l.key); setOff(n) }} />{GLYPH[l.key] && <Glyph name={l.key} />}{l.title}</label>)}</div>}
      <div className="map-legend">
        {overlay?.loading ? LOADINGS.map(([c, t]) => <span key={t}><i className="swatch" style={{ background: c }} />{t}</span>) : VOLTAGES.filter(([v]) => Object.values(parts ?? {}).some((c) => c.kind === 'line' && voltageColour(volts(c, parts!)) === voltageColour(v))).map(([v, t]) => <span key={t}><i className="swatch" style={{ background: voltageColour(v) }} />{t}</span>)}
        {placeless > 0 && <span className="muted" title="These components have no position. Set one in the component's details">{placeless} without a position</span>}
      </div>
    </div>
  )
}

export const Glyph = ({ name, size: s = 18 }: { name: string; size?: number }) => <svg className="glyph" width={s} height={s} viewBox="0 0 24 24" fill="none" stroke={RING[name] ?? 'currentColor'} strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={GLYPH[name] ?? GLYPH.substation} /></svg>

const RANK: Partial<Record<Layer, number>> = { substation: 0, demand: 3, industrial: 3, distribution: 3 }
function dress(shape: FeatureCollection, parts: Record<string, Component>, off: Set<Layer>, o: Overlay | undefined): { lines: FeatureCollection; points: FeatureCollection } {
  const lines: Feature[] = []
  const points: Feature[] = []
  for (const f of shape.features) {
    const c = parts[String(f.id)]
    if (!c) continue
    const layer = layerOf(c, parts)
    if (off.has(layer)) continue
    const live = c.status === 'in_service'
    if (f.geometry.type === 'LineString') {
      const load = o?.loading?.[c.id]
      const flow = o?.flow?.[c.id]
      const kv = volts(c, parts)
      const gas = c.kind === 'hydrogen_pipeline'
      const colour = load !== undefined ? loadingColour(load) : gas ? '#63c7d9' : c.kind === 'hvdc_link' ? '#0aac23' : o?.loading ? '#5b6f8c' : voltageColour(kv)
      const text = load !== undefined ? `${num(load, 2)} %${flow !== undefined ? `, ${num(Math.abs(flow), 3)} MW` : ''}` : flow !== undefined ? `${num(Math.abs(flow), 3)} ${gas ? 'kg/h' : 'MW'}` : ''
      const g = flow !== undefined && flow < 0 ? { ...f.geometry, coordinates: [...f.geometry.coordinates].reverse() } : f.geometry
      lines.push({ type: 'Feature', id: c.id, geometry: g, properties: { id: c.id, colour, width: gas ? 3 : kv >= 380 ? 4 : kv >= 200 ? 3.2 : kv >= 100 ? 2.4 : 1.8, dashed: gas || c.kind === 'hvdc_link' || !live, opacity: live ? 1 : 0.4, flowing: live && flow !== undefined && Math.abs(flow) > 0.5, text } })
    } else if (f.geometry.type === 'Point') {
      if ((c.kind === 'bus' && c.substation) || ['transformer', 'switch', 'shunt'].includes(c.kind)) continue
      const p = o?.power?.[c.id]
      const soc = o?.soc?.[c.id]
      const state = [p !== undefined ? `${num(p, 3)} MW` : '', soc !== undefined ? `${Math.round(100 * soc)} % full` : ''].filter(Boolean).join(', ')
      points.push({ type: 'Feature', id: c.id, geometry: f.geometry, properties: { id: c.id, icon: glyphOf(c, parts), text: state ? `${c.name}\n${state}` : c.name, opacity: live ? 1 : 0.4, rank: RANK[layer] ?? 1 } })
    }
  }
  return { lines: { type: 'FeatureCollection', features: lines }, points: { type: 'FeatureCollection', features: points } }
}
