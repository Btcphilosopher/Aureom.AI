import '@xyflow/react/dist/style.css'
import {
  Background, Controls, Handle, MarkerType, Position, ReactFlow, ReactFlowProvider, useReactFlow, type Connection, type Edge, type Node, type NodeProps, type OnNodesChange,
} from '@xyflow/react'
import { useCallback, useEffect, useMemo, useState, type DragEvent } from 'react'
import type { Graph, NodeSpec, NodeType } from '../components/types'
import { LevelMark } from '../components/ui'

type StepNode = Node<{ spec: NodeSpec; kind: NodeType | undefined; problem: string }, 'step'>

const PORTS: Record<string, string> = { default: '', true: 'Yes', false: 'No', approved: 'Approved', rejected: 'Rejected', error: 'On error' }
const portsOf = (spec: NodeSpec, kind?: NodeType) => [...(kind?.ports ?? ['default']), ...(spec.on_error === 'route' ? ['error'] : [])]

function Step({ data: { spec, kind, problem } }: NodeProps<StepNode>) {
  const ports = portsOf(spec, kind)
  return (
    <div className={`step-node ${problem ? 'problem' : ''}`} title={problem || undefined}>
      <Handle type="target" position={Position.Top} />
      <div className="kind"><span>{kind?.title ?? spec.type}</span>{kind && <LevelMark level={kind.level} bare />}</div>
      <div className="name">{spec.name || spec.id}</div>
      {spec.body && <div className="small muted">{spec.body.nodes.length} inside. Double-click to open.</div>}
      {ports.length > 1 && <div className="ports">{ports.map((p) => <span key={p}>{PORTS[p] ?? p}</span>)}</div>}
      {ports.map((p, i) => <Handle key={p} type="source" id={p} position={Position.Bottom} style={{ left: `${((i + 0.5) / ports.length) * 100}%` }} />)}
    </div>
  )
}
const types = { step: Step }

interface Props {
  graph: Graph; kinds: Map<string, NodeType>; problems: Map<string, string>; selected: string | null; editable: boolean; view: string
  onSelect: (id: string | null) => void; onOpen: (id: string) => void; onChange: (g: Graph) => void; onDrop: (type: string, at: { x: number; y: number }) => void
}

function Inner({ graph, kinds, problems, selected, editable, view, onSelect, onOpen, onChange, onDrop }: Props) {
  const flow = useReactFlow()
  const [nodes, setNodes] = useState<StepNode[]>([])
  useEffect(() => {
    setNodes((old) => graph.nodes.map((spec) => ({
      ...old.find((o) => o.id === spec.id), id: spec.id, type: 'step' as const, position: spec.position ?? { x: 0, y: 0 }, selected: spec.id === selected,
      data: { spec, kind: kinds.get(spec.type), problem: problems.get(spec.id) ?? '' },
    })))
  }, [graph.nodes, kinds, problems, selected])
  // A long workflow opens at its beginning, large enough to read, instead of as a whole and tiny.
  useEffect(() => {
    const t = setTimeout(() => {
      const box = flow.getNodesBounds(flow.getNodes())
      const room = document.querySelector('.canvas')!.getBoundingClientRect()
      const zoom = Math.min(1, room.width / (box.width + 80), room.height / (box.height + 80))
      const z = Math.max(zoom, 0.85)
      const first = [...graph.nodes].sort((a, b) => (a.position?.y ?? 0) - (b.position?.y ?? 0))[0]
      const middle = zoom >= z ? box.x + box.width / 2 : (first?.position?.x ?? 0) + 108
      void flow.setViewport({ x: room.width / 2 - middle * z, y: Math.max(28, (room.height - box.height * z) / 2) - box.y * z, zoom: z })
    }, 60)
    return () => clearTimeout(t)
  }, [view]) // eslint-disable-line react-hooks/exhaustive-deps
  const edges = useMemo<Edge[]>(() => graph.edges.map((e) => ({
    id: `${e.source}|${e.port}|${e.target}`, source: e.source, target: e.target, sourceHandle: e.port, type: 'smoothstep', markerEnd: { type: MarkerType.ArrowClosed },
  })), [graph.edges])
  const [chosen, setChosen] = useState<string | null>(null)
  const move: OnNodesChange<StepNode> = useCallback((changes) => setNodes((ns) => changes.applyTo(ns)), [])
  const connect = (c: Connection) => {
    const edge = { source: c.source, target: c.target, port: c.sourceHandle ?? 'default' }
    if (edge.source === edge.target || graph.edges.some((e) => e.source === edge.source && e.target === edge.target && e.port === edge.port)) return
    onChange({ ...graph, edges: [...graph.edges, edge] })
  }
  const drop = (e: DragEvent) => {
    e.preventDefault()
    const type = e.dataTransfer.getData('application/genii-block')
    if (type) onDrop(type, flow.screenToFlowPosition({ x: e.clientX - 108, y: e.clientY - 20 }))
  }
  return (
    <ReactFlow
      nodes={nodes} edges={edges.map((e) => ({ ...e, selected: e.id === chosen }))} nodeTypes={types} fitViewOptions={{ padding: 0.1, maxZoom: 1 }} minZoom={0.2}
      nodesDraggable={editable} nodesConnectable={editable} deleteKeyCode={editable ? ['Delete', 'Backspace'] : null}
      onNodesChange={move} onConnect={connect}
      onNodeClick={(_, n) => { setChosen(null); onSelect(n.id) }} onPaneClick={() => { setChosen(null); onSelect(null) }} onEdgeClick={(_, e) => { onSelect(null); setChosen(e.id) }}
      onNodeDoubleClick={(_, n) => { if (kinds.get(n.data.spec.type)?.type === 'loop') onOpen(n.id) }}
      onNodeDragStop={(_, __, moved) => onChange({ ...graph, nodes: graph.nodes.map((n) => { const m = moved.find((x) => x.id === n.id); return m ? { ...n, position: { x: Math.round(m.position.x), y: Math.round(m.position.y) } } : n }) })}
      onDelete={({ nodes: gone, edges: cut }) => {
        const ids = new Set(gone.map((n) => n.id)); const lines = new Set(cut.map((e) => e.id))
        onChange({ nodes: graph.nodes.filter((n) => !ids.has(n.id)), edges: graph.edges.filter((e) => !ids.has(e.source) && !ids.has(e.target) && !lines.has(`${e.source}|${e.port}|${e.target}`)) })
        if (selected && ids.has(selected)) onSelect(null)
      }}
      onDragOver={(e) => { e.preventDefault(); e.dataTransfer.dropEffect = 'copy' }} onDrop={drop}
    >
      <Background gap={24} color="var(--line)" />
      <Controls showInteractive={false} />
    </ReactFlow>
  )
}

export const Canvas = (props: Props) => <ReactFlowProvider><Inner {...props} /></ReactFlowProvider>
