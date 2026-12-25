import { Background, BackgroundVariant, BaseEdge, ConnectionMode, Controls, EdgeLabelRenderer, Handle, MiniMap, Position, ReactFlow, ReactFlowProvider, useInternalNode, useNodesState, useOnViewportChange, useReactFlow, type Connection, type Edge, type EdgeProps, type Node, type NodeProps } from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { RotateCcw } from 'lucide-react'
import { memo, useCallback, useEffect, useMemo, useState } from 'react'
import { loadingColour, LOADINGS, voltageColour } from '../lib/assets'
import { num } from '../lib/format'
import { busOf, endsOf, isDevice, layout, type Site } from '../lib/layout'
import { drawn, route, type Path, type Spot } from '../lib/route'
import type { Component, SystemDoc } from '../lib/types'
import { useDesk } from '../state'
import { useWidth } from './Chart'
import { Button } from './ui'

/** Results shown on the diagram, by component. */
export interface Readings { volts?: Record<string, { vm_pu: number }>; loading?: Record<string, number>; flow?: Record<string, number>; power?: Record<string, number> }

type SiteData = { name: string }
type BarData = { c: Component; width: number; vm?: number; on: boolean; low: number; high: number }
type DeviceData = { c: Component; power?: number; loading?: number; on: boolean }

const SiteNode = memo(({ data }: NodeProps<Node<SiteData>>) => <div className="sld-site"><span>{data.name}</span></div>)
const BarNode = memo(({ data: { c, width, vm, on, low, high } }: NodeProps<Node<BarData>>) => {
  const kv = Number(c.v_nom_kv ?? 0)
  const colour = c.kind === 'hydrogen_node' ? '#63c7d9' : voltageColour(kv)
  const out = vm !== undefined && (vm < low || vm > high)
  return (
    <div className={`sld-bar ${on ? 'on' : ''} ${c.status !== 'in_service' ? 'off' : ''}`} style={{ width }}>
      <div className="sld-bar-name"><b>{c.kind === 'bus' ? `${num(kv)} kV` : c.name}</b>{vm !== undefined && <span className={out ? 'bad' : ''}>{vm.toFixed(3)} pu{out ? ', outside its limits' : ''}</span>}</div>
      <i style={{ background: colour }} />
      <Handle id="top" type="source" position={Position.Top} />
      <Handle id="left" type="source" position={Position.Left} />
      <Handle id="right" type="source" position={Position.Right} />
      {Array.from({ length: Math.round(width / 88) }, (_, k) => <span key={k}><Handle id={`down${k}`} type="source" position={Position.Bottom} style={{ left: 44 + k * 88 }} /><Handle id={`up${k}`} type="source" position={Position.Top} style={{ left: 44 + k * 88 }} className="quiet" /></span>)}
    </div>
  )
})
const DeviceNode = memo(({ data: { c, power, loading, on } }: NodeProps<Node<DeviceData>>) => (
  <div className={`sld-device ${on ? 'on' : ''} ${c.status !== 'in_service' ? 'off' : ''}`}>
    <Handle id="top" type="target" position={Position.Top} className="quiet" />
    <Symbol c={c} colour={loading !== undefined ? loadingColour(loading) : undefined} />
    {c.kind === 'transformer' && <Handle id="bottom" type="source" position={Position.Bottom} className="quiet" />}
    <span title={c.name}>{c.name}</span>
    {power !== undefined && <b>{num(power, 3)} MW</b>}
    {loading !== undefined && <b>{num(loading, 2)} %</b>}
  </div>
))
const TYPES = { site: SiteNode, bar: BarNode, device: DeviceNode }
const SYMBOL = 40
const BAR = 5

/** Symbols in the manner of IEC 60617. */
export function Symbol({ c, colour = 'var(--text)', size = SYMBOL }: { c: Component; colour?: string; size?: number }) {
  const body = () => {
    switch (c.kind) {
      case 'transformer': return <><path d="M20 0V6M20 34V40" /><circle cx="20" cy="14.5" r="8.5" /><circle cx="20" cy="25.5" r="8.5" /></>
      case 'generator': return <><path d="M20 0V6" /><circle cx="20" cy="20" r="14" /><path d="M12 20c2.7-6 5.3-6 8 0s5.3 6 8 0" /></>
      case 'wind_farm': return <><path d="M20 0V6" /><circle cx="20" cy="20" r="14" /><path d="M20 19V10M20 19L28 24M20 19L12 24M20 19V31" /></>
      case 'solar_farm': return <><path d="M20 0V8" /><rect x="6" y="8" width="28" height="24" /><path d="M6 8L20 21L34 8M13 32l0-6M20 32V28M27 32l0-6" /></>
      case 'storage': return c.technology === 'pumped_hydro' ? <><path d="M20 0V6" /><circle cx="20" cy="20" r="14" /><path d="M10 17H17L23 25H30M15 22l0 0" /></> : <><path d="M20 0V12M10 12H30M15 18H25M10 24H30M15 30H25M20 30V36" /></>
      case 'load': return <path d="M20 0V24M11 22H29L20 36Z" />
      case 'distribution_network': return <path d="M20 0V12M7 12H33M11 12V24M20 12V24M29 12V24M7 22H15L11 30ZM16 22H24L20 30ZM25 22H33L29 30Z" />
      case 'external_grid': return <><path d="M20 0V6" /><rect x="7" y="6" width="26" height="26" /><path d="M7 19L20 6M7 32L33 6M20 32L33 19" /></>
      case 'electrolyser': return <><path d="M20 0V8" /><rect x="6" y="8" width="28" height="24" /><path d="M13 13V27M21 13V27M13 20H21M25.5 23a2 2 0 0 1 4 0c0 1.7-4 2.6-4 4.500h4" /></>
      case 'hydrogen_store': return <path d="M20 0V7M10 11a10 4 0 0 1 20 0V29a10 4 0 0 1-20 0ZM10 11a10 4 0 0 0 20 0" />
      case 'shunt': return <path d="M20 0V16M10 16H30M10 22H30M20 22V32M13 32H27M16 36H24" />
      default: return <rect x="8" y="8" width="24" height="24" />
    }
  }
  return <svg width={size} height={size} viewBox="0 0 40 40" fill="none" stroke={colour} strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{body()}</svg>
}

interface Props { readings?: Readings; onConnect?: (from: Component, to: Component) => void; height?: number | string }
export const Diagram = (p: Props) => <ReactFlowProvider><Board {...p} /></ReactFlowProvider>

const keyOf = (id: string | null) => `genii-energy.diagram.${id}`
const saved = (id: string | null): Record<string, { x: number; y: number }> => JSON.parse(localStorage.getItem(keyOf(id)) ?? '{}')

function Board({ readings, onConnect, height = '100%' }: Props) {
  const { opened, modelId, chosen, choose } = useDesk()
  const doc = opened?.version.document
  const flow = useReactFlow()
  const [frame, width] = useWidth<HTMLDivElement>()
  const view = Math.round(width / 60)
  // From afar only names of substations and loadings are large enough to read, so they grow and the rest steps back.
  const afar = useCallback(({ zoom }: { zoom: number }) => {
    frame.current?.classList.toggle('afar', zoom < 0.62)
    frame.current?.style.setProperty('--grow', String(Math.min(3, Math.max(1, 0.95 / zoom))))
  }, [frame])
  useOnViewportChange({ onChange: afar })
  const [tidied, setTidied] = useState(0)
  const [nodes, setNodes, onNodes] = useNodesState<Node>([])
  const built = useMemo(() => (doc ? build(doc) : null), [doc])
  /** Everything in view, the circuits above and beside the substations included. */
  const fit = () => {
    const spots = edges.flatMap((e) => (e.data as WireData | undefined)?.path?.points ?? [])
    const sites = nodes.filter((n) => n.type === 'site').flatMap((n): Spot[] => [[n.position.x, n.position.y], [n.position.x + Number(n.style?.width ?? 0), n.position.y + Number(n.style?.height ?? 0)]])
    const all = [...spots, ...sites]
    if (!all.length) return
    const [x, y] = [Math.min(...all.map((p) => p[0])), Math.min(...all.map((p) => p[1]))]
    const [w, h] = [Math.max(...all.map((p) => p[0])) - x, Math.max(...all.map((p) => p[1])) - y]
    const grow = Math.max(0, 640 - w) / 2
    const edge = 0.025 * Math.max(w, h)
    void flow.fitBounds({ x: x - grow - edge, y: y - edge, width: w + 2 * (grow + edge), height: h + 2 * edge }, { padding: 0 })
  }
  // Circuits are laid again whenever a substation stands somewhere else.
  const stand = JSON.stringify(Object.fromEntries(nodes.filter((n) => n.type === 'site').map((n) => [n.id, { x: Math.round(n.position.x), y: Math.round(n.position.y) }])))
  const edges = useMemo(() => (built && doc ? [...joints(doc, built.column), ...circuits(doc, built.sites, JSON.parse(stand), readings, chosen)] : []), [built, doc, stand, readings, chosen])

  useEffect(() => {
    if (!built || !doc) return
    const moved = saved(modelId)
    // Measured sizes stay with their node, so that a new value on it does not make the drawing measure everything again.
    setNodes((old) => {
      const sizes = new Map(old.map((n) => [n.id, n.measured]))
      return built.nodes.map((n) => ({ ...dressed(moved[n.id] ? { ...n, position: moved[n.id] } : n, doc, readings, chosen), measured: sizes.get(n.id) }))
    })
  }, [built, doc, readings, chosen, modelId, setNodes])
  useEffect(() => {
    const t = window.setTimeout(fit, 80)
    return () => window.clearTimeout(t)
  }, [modelId, flow, nodes.length > 0, view, tidied]) // eslint-disable-line react-hooks/exhaustive-deps

  const connect = useCallback((x: Connection) => {
    const all = doc?.components
    if (all && x.source !== x.target && all[x.source] && all[x.target]) onConnect?.(all[x.source], all[x.target])
  }, [doc, onConnect])
  if (!doc) return null
  return (
    <div ref={frame} className="sld" style={{ height }}>
      <ReactFlow nodes={nodes} edges={edges} nodeTypes={TYPES} edgeTypes={EDGES} onNodesChange={onNodes} onConnect={onConnect ? connect : undefined} connectionMode={ConnectionMode.Loose} connectionRadius={60} nodesConnectable={Boolean(onConnect)} minZoom={0.1} maxZoom={2.5} deleteKeyCode={null}
        onNodeClick={(_, n) => choose(n.type === 'site' && !doc.components[n.id.slice(5)] ? null : n.type === 'site' ? n.id.slice(5) : n.id)} onEdgeClick={(_, e) => choose(e.id.split('|')[0])} onPaneClick={() => choose(null)} elementsSelectable
        onNodeDragStop={(_, n) => { if (n.type === 'site') localStorage.setItem(keyOf(modelId), JSON.stringify({ ...saved(modelId), [n.id]: n.position })) }} proOptions={{ hideAttribution: true }} aria-label="Single-line diagram">
        <Background variant={BackgroundVariant.Dots} gap={22} size={1} color="#22344d" />
        <Controls showInteractive={false} />
        {nodes.length > 160 && <MiniMap pannable zoomable maskColor="rgba(11,21,36,.7)" bgColor="#101c2e" nodeColor={(n) => (n.type === 'site' ? '#1d3049' : n.type === 'bar' ? '#a9b8cb' : '#4a6286')} />}
      </ReactFlow>
      <footer>
        <Button kind="quiet" icon={<RotateCcw size={14} />} onClick={() => { localStorage.removeItem(keyOf(modelId)); if (built) setNodes(built.nodes.map((n) => dressed(n, doc, readings, chosen))); window.setTimeout(() => setTidied((n) => n + 1), 30) }}>Tidy up</Button>
        {readings?.loading && <div className="sld-legend">{LOADINGS.map(([c, t]) => <span key={t}><i className="swatch" style={{ background: c }} />{t}</span>)}</div>}
      </footer>
      {nodes.length === 0 && <p className="sld-empty">Nothing to draw yet. Add a busbar, or describe a system in words.</p>}
    </div>
  )
}

function build(doc: SystemDoc) {
  const nodes: Node[] = []
  const column: Record<string, number> = {}
  const sites = layout(doc.components)
  for (const s of sites) {
    const parent = `site:${s.id}`
    nodes.push({ id: parent, type: 'site', position: { x: s.x, y: s.y }, data: { name: s.name }, style: { width: s.width, height: s.height }, selectable: false })
    for (const b of s.buses) nodes.push({ id: b.id, type: 'bar', parentId: parent, position: { x: b.x, y: b.y }, data: { c: doc.components[b.id], width: b.width }, draggable: false })
    for (const d of s.devices) {
      nodes.push({ id: d.id, type: 'device', parentId: parent, position: { x: d.x, y: d.y }, data: { c: doc.components[d.id] }, draggable: false })
      column[d.id] = Math.round((d.x - s.buses[0].x) / 88)
    }
  }
  return { nodes, column, sites }
}

function dressed(n: Node, doc: SystemDoc, r: Readings | undefined, chosen: string | null): Node {
  const c = doc.components[n.id]
  if (n.type === 'bar') return { ...n, data: { ...n.data, c, on: chosen === n.id, vm: r?.volts?.[n.id]?.vm_pu, low: c.v_min_pu, high: c.v_max_pu } }
  if (n.type === 'device') return { ...n, data: { ...n.data, c, on: chosen === n.id, power: r?.power?.[n.id], loading: c.kind === 'transformer' ? r?.loading?.[n.id] : undefined } }
  return n
}

interface WireData extends Record<string, unknown> { path: Path; text: string; way: 0 | 1 | -1; bad: boolean }
const WireEdge = memo(({ id, data, style }: EdgeProps<Edge<WireData>>) => {
  const { path, text, way } = data!
  const [x, y] = path.label
  return (
    <>
      <BaseEdge id={id} path={drawn(path.points)} style={style} interactionWidth={14} />
      {way !== 0 && <path d="M-6 -5.5L7 0L-6 5.5Z" transform={`translate(${path.arrow.at.join(' ')}) rotate(${path.arrow.angle + (way < 0 ? 180 : 0)})`} fill="#e9eff7" stroke="#0c1727" strokeWidth="1.5" pointerEvents="none" />}
      {text && <EdgeLabelRenderer><div className={`sld-label ${data!.bad ? 'bad' : ''}`} style={{ transform: `translate(-50%, -50%) translate(${x}px, ${y}px)` }}>{text.split(' · ').map((t, k) => <span key={t}>{k > 0 && ' · '}{t}</span>)}</div></EdgeLabelRenderer>}
    </>
  )
})
/** From the metal of the busbar to the end of the symbol. The handles are larger than both and would leave a gap. */
const JointEdge = memo(({ id, source, target, sourceX, style }: EdgeProps) => {
  const [from, to] = [useInternalNode(source), useInternalNode(target)]
  if (!from || !to) return null
  const above = from.internals.positionAbsolute.y + (from.type === 'device' ? SYMBOL : BAR / 2)
  return <BaseEdge id={id} path={`M${sourceX} ${above}V${to.internals.positionAbsolute.y + (to.type === 'bar' ? BAR / 2 : 0)}`} style={style} interactionWidth={0} />
})
const EDGES = { wire: WireEdge, joint: JointEdge }

/** The short joints inside a substation: devices and transformers on their busbars. */
function joints(doc: SystemDoc, column: Record<string, number>): Edge[] {
  const all = doc.components
  const out: Edge[] = []
  const kv = (id: unknown) => Number(all[String(id)]?.v_nom_kv ?? 0)
  const one = (c: Component, id: string, source: string, sourceHandle: string, target: string, targetHandle: string, colour: string): Edge => ({ id: `${c.id}|${id}`, source, sourceHandle, target, targetHandle, type: 'joint', style: { stroke: colour, strokeWidth: 1.8, opacity: c.status === 'in_service' ? 1 : 0.35 }, focusable: false })
  for (const c of Object.values(all)) {
    const at = busOf(c)
    if (isDevice(c) && all[at]) out.push(one(c, 'to', at, `down${column[c.id]}`, c.id, 'top', all[at].kind === 'hydrogen_node' ? '#63c7d9' : voltageColour(kv(at))))
    else if (c.kind === 'transformer' && column[c.id] !== undefined) out.push(one(c, 'hv', String(c.bus_hv), `down${column[c.id]}`, c.id, 'top', voltageColour(kv(c.bus_hv))), one(c, 'lv', c.id, 'bottom', String(c.bus_lv), `up${column[c.id]}`, voltageColour(kv(c.bus_lv))))
  }
  return out
}

/** The circuits between substations, each on a way of its own. `moved` holds the sites the reader has dragged. */
function circuits(doc: SystemDoc, sites: Site[], moved: Record<string, { x: number; y: number }>, r: Readings | undefined, chosen: string | null): Edge[] {
  const all = doc.components
  const boxes = sites.map((s) => ({ id: s.id, x: moved[`site:${s.id}`]?.x ?? s.x, y: moved[`site:${s.id}`]?.y ?? s.y, width: s.width, height: s.height }))
  const exits = new Map(sites.flatMap((s) => { const b = boxes.find((q) => q.id === s.id)!; return s.exits.map((e) => [`${e.line}|${e.bar}`, { site: s.id, way: e.way, x: Math.round(b.x + e.x), lead: (e.from ? [[b.x + e.from.x + 64, b.y + e.y], [b.x + e.x, b.y + e.y]] : [[b.x + e.x, b.y + e.y]]).map(([x, y]) => [Math.round(x), Math.round(y)] as Spot) }] as const) }))
  const list = Object.values(all).flatMap((c) => {
    const e = endsOf(c)
    const [from, to] = e ? [exits.get(`${c.id}|${e[0]}`), exits.get(`${c.id}|${e[1]}`)] : []
    if (!e || !from || !to) return []
    const load = c.kind === 'electrolyser' ? undefined : r?.loading?.[c.id]
    const flow = c.kind === 'electrolyser' ? undefined : r?.flow?.[c.id]
    const gas = c.kind === 'hydrogen_pipeline'
    const size = flow === undefined ? '' : `${num(Math.abs(flow), 3)} ${gas ? 'kg/h' : 'MW'}`
    const label = load !== undefined ? [`${num(load, 2)} %`, size].filter(Boolean).join(' · ') : size || (typeof c.length_km === 'number' ? `${num(c.length_km)} km` : '')
    return [{ id: c.id, from, to, label, c, e, load, flow, gas }]
  })
  const paths = route(boxes, list)
  return list.map(({ id, c, e, load, flow, gas, label }) => ({
    id: `${id}|line`, source: c.kind === 'electrolyser' ? id : e[0], target: e[1], type: 'wire', sourceHandle: 'top', targetHandle: 'top',
    data: { path: paths.get(id)!, text: label, way: flow === undefined || Math.abs(flow) < 0.05 || c.status !== 'in_service' ? 0 : flow > 0 ? 1 : -1, bad: load !== undefined && load > 100 },
    style: {
      stroke: load !== undefined ? loadingColour(load) : gas || c.kind === 'electrolyser' ? '#63c7d9' : c.kind === 'hvdc_link' ? '#0aac23' : r?.loading ? '#5b6f8c' : voltageColour(Number(all[e[0]]?.v_nom_kv ?? 0)),
      strokeWidth: chosen === id ? 5 : c.kind === 'electrolyser' ? 1.8 : 2.6, opacity: c.status === 'in_service' ? 1 : 0.35, strokeDasharray: gas || c.kind === 'hvdc_link' || c.kind === 'electrolyser' ? '9 6' : undefined,
    },
  }))
}
