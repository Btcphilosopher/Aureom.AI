import { Background, BackgroundVariant, ConnectionMode, Controls, Handle, MiniMap, Panel as Corner, Position, ReactFlow, ReactFlowProvider, useNodesState, useReactFlow, type Connection, type Edge, type Node, type NodeProps } from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { RotateCcw } from 'lucide-react'
import { memo, useCallback, useEffect, useMemo } from 'react'
import { loadingColour, LOADINGS, voltageColour } from '../lib/assets'
import { num } from '../lib/format'
import { busOf, isDevice, layout, siteOf } from '../lib/layout'
import type { Component, SystemDoc } from '../lib/types'
import { useDesk } from '../state'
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

/** Symbols in the manner of IEC 60617. */
export function Symbol({ c, colour = 'var(--text)', size = 40 }: { c: Component; colour?: string; size?: number }) {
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
  const [nodes, setNodes, onNodes] = useNodesState<Node>([])
  const built = useMemo(() => (doc ? build(doc) : null), [doc])
  const edges = useMemo(() => (built && doc ? wires(doc, built.column, readings, chosen) : []), [built, doc, readings, chosen])

  useEffect(() => {
    if (!built || !doc) return
    const moved = saved(modelId)
    setNodes(built.nodes.map((n) => dressed(moved[n.id] ? { ...n, position: moved[n.id] } : n, doc, readings, chosen)))
  }, [built, doc, readings, chosen, modelId, setNodes])
  useEffect(() => {
    const t = window.setTimeout(() => void flow.fitView({ padding: 0.08, maxZoom: 1 }), 60)
    return () => window.clearTimeout(t)
  }, [modelId, flow, nodes.length > 0]) // eslint-disable-line react-hooks/exhaustive-deps

  const connect = useCallback((x: Connection) => {
    const all = doc?.components
    if (all && x.source !== x.target && all[x.source] && all[x.target]) onConnect?.(all[x.source], all[x.target])
  }, [doc, onConnect])
  if (!doc) return null
  return (
    <div className="sld" style={{ height }}>
      <ReactFlow nodes={nodes} edges={edges} nodeTypes={TYPES} onNodesChange={onNodes} onConnect={onConnect ? connect : undefined} connectionMode={ConnectionMode.Loose} nodesConnectable={Boolean(onConnect)} minZoom={0.1} maxZoom={2.5} deleteKeyCode={null}
        onNodeClick={(_, n) => choose(n.type === 'site' && !doc.components[n.id.slice(5)] ? null : n.type === 'site' ? n.id.slice(5) : n.id)} onEdgeClick={(_, e) => choose(e.id.split('|')[0])} onPaneClick={() => choose(null)} elementsSelectable
        onNodeDragStop={(_, n) => { if (n.type === 'site') localStorage.setItem(keyOf(modelId), JSON.stringify({ ...saved(modelId), [n.id]: n.position })) }} proOptions={{ hideAttribution: true }} aria-label="Single-line diagram">
        <Background variant={BackgroundVariant.Dots} gap={22} size={1} color="#22344d" />
        <Controls showInteractive={false} />
        {nodes.length > 30 && <MiniMap pannable zoomable maskColor="rgba(11,21,36,.7)" bgColor="#101c2e" nodeColor={(n) => (n.type === 'site' ? '#1d3049' : n.type === 'bar' ? '#a9b8cb' : '#4a6286')} />}
        <Corner position="top-left"><Button kind="quiet" icon={<RotateCcw size={14} />} onClick={() => { localStorage.removeItem(keyOf(modelId)); if (built) setNodes(built.nodes.map((n) => dressed(n, doc, readings, chosen))); window.setTimeout(() => void flow.fitView({ padding: 0.08, maxZoom: 1 }), 30) }}>Tidy up</Button></Corner>
        {readings?.loading && <Corner position="bottom-center" className="sld-legend">{LOADINGS.map(([c, t]) => <span key={t}><i className="swatch" style={{ background: c }} />{t}</span>)}</Corner>}
      </ReactFlow>
      {nodes.length === 0 && <p className="sld-empty">Nothing to draw yet. Add a busbar, or describe a system in words.</p>}
    </div>
  )
}

function build(doc: SystemDoc) {
  const nodes: Node[] = []
  const column: Record<string, number> = {}
  for (const s of layout(doc.components)) {
    const parent = `site:${s.id}`
    nodes.push({ id: parent, type: 'site', position: { x: s.x, y: s.y }, data: { name: s.name }, style: { width: s.width, height: s.height }, selectable: false })
    for (const b of s.buses) nodes.push({ id: b.id, type: 'bar', parentId: parent, position: { x: b.x, y: b.y }, data: { c: doc.components[b.id], width: b.width }, draggable: false })
    for (const d of s.devices) {
      nodes.push({ id: d.id, type: 'device', parentId: parent, position: { x: d.x, y: d.y }, data: { c: doc.components[d.id] }, draggable: false })
      column[d.id] = Math.round((d.x - s.buses[0].x) / 88)
    }
  }
  return { nodes, column }
}

function dressed(n: Node, doc: SystemDoc, r: Readings | undefined, chosen: string | null): Node {
  const c = doc.components[n.id]
  if (n.type === 'bar') return { ...n, data: { ...n.data, c, on: chosen === n.id, vm: r?.volts?.[n.id]?.vm_pu, low: c.v_min_pu, high: c.v_max_pu } }
  if (n.type === 'device') return { ...n, data: { ...n.data, c, on: chosen === n.id, power: r?.power?.[n.id], loading: c.kind === 'transformer' ? r?.loading?.[n.id] : undefined } }
  return n
}

function wires(doc: SystemDoc, column: Record<string, number>, r: Readings | undefined, chosen: string | null): Edge[] {
  const all = doc.components
  const out: Edge[] = []
  const kv = (id: unknown) => Number(all[String(id)]?.v_nom_kv ?? 0)
  const quiet = (c: Component, id: string, source: string, sourceHandle: string, target: string, targetHandle: string, colour: string): Edge => ({ id: `${c.id}|${id}`, source, sourceHandle, target, targetHandle, type: 'straight', style: { stroke: colour, strokeWidth: 1.8, opacity: c.status === 'in_service' ? 1 : 0.35 }, focusable: false })
  const pairs = new Map<string, number>()
  for (const c of Object.values(all)) {
    if (isDevice(c)) {
      const at = busOf(c)
      if (all[at]) out.push(quiet(c, 'to', at, `down${column[c.id]}`, c.id, 'top', all[at].kind === 'hydrogen_node' ? '#63c7d9' : voltageColour(kv(at))))
      continue
    }
    if (c.kind === 'transformer' && column[c.id] !== undefined) {
      out.push(quiet(c, 'hv', String(c.bus_hv), `down${column[c.id]}`, c.id, 'top', voltageColour(kv(c.bus_hv))), quiet(c, 'lv', c.id, 'bottom', String(c.bus_lv), `up${column[c.id]}`, voltageColour(kv(c.bus_lv))))
      continue
    }
    const [a, b] = c.kind === 'transformer' ? [c.bus_hv, c.bus_lv] : c.kind === 'hydrogen_pipeline' ? [c.node_from, c.node_to] : [c.bus_from, c.bus_to]
    if (!a || !b || !all[String(a)] || !all[String(b)]) continue
    const load = r?.loading?.[c.id]
    const flow = r?.flow?.[c.id]
    const gas = c.kind === 'hydrogen_pipeline'
    const colour = load !== undefined ? loadingColour(load) : gas ? '#63c7d9' : c.kind === 'hvdc_link' ? '#0aac23' : r?.loading ? '#5b6f8c' : voltageColour(kv(a))
    const pair = [siteOf(all[String(a)], all), siteOf(all[String(b)], all)].sort().join()
    const nth = pairs.get(pair) ?? 0
    pairs.set(pair, nth + 1)
    const [from, to] = flow !== undefined && flow < 0 ? [b, a] : [a, b]
    const words = load !== undefined ? `${num(load, 2)} %${flow !== undefined ? ` · ${num(Math.abs(flow), 3)} MW` : ''}` : flow !== undefined ? `${num(Math.abs(flow), 3)} ${gas ? 'kg/h' : 'MW'}` : typeof c.length_km === 'number' ? `${num(c.length_km)} km` : ''
    out.push({
      id: `${c.id}|line`, source: String(from), target: String(to), type: 'smoothstep', label: words, animated: flow !== undefined && Math.abs(flow) > 0.5 && c.status === 'in_service', data: { offset: 24 + nth * 16 },
      style: { stroke: colour, strokeWidth: chosen === c.id ? 5 : 2.6, opacity: c.status === 'in_service' ? 1 : 0.35, strokeDasharray: gas || c.kind === 'hvdc_link' ? '9 6' : undefined }, labelBgPadding: [6, 3], labelBgBorderRadius: 3,
      ...({ pathOptions: { offset: 24 + nth * 16, borderRadius: 7 } } as object),
    })
  }
  // The side of a busbar that faces the other end.
  const where = new Map(layout(all).flatMap((s) => s.buses.map((b) => [b.id, { x: s.x + s.width / 2, y: s.y + b.y, first: s.buses[0].id === b.id }] as const)))
  for (const e of out) {
    if (!e.id.endsWith('|line')) continue
    const [p, q] = [where.get(e.source)!, where.get(e.target)!]
    const side = (me: typeof p, other: typeof p) => (me.first && other.y < me.y - 200 ? 'top' : other.x >= me.x ? 'right' : 'left')
    e.sourceHandle = side(p, q)
    e.targetHandle = side(q, p)
    if (Math.abs(p.x - q.x) < 40) e.targetHandle = e.sourceHandle = 'right'
  }
  return out
}
