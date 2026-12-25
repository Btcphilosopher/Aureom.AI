import { Move, Plus, Undo2 } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import type { Layer } from '../lib/assets'
import { KINDS } from '../lib/assets'
import { about, type Reading } from '../lib/readings'
import type { Component, Values } from '../lib/types'
import { useChange, useDesk, useMay, useUndo } from '../state'
import { Diagram } from './Diagram'
import { AddDialog, Inspector } from './Inspector'
import { SystemMap } from './SystemMap'
import { Button, Note } from './ui'

/** The model on a map or as a single-line diagram, with the tools that change it. */
export function Workspace({ view, reading, source, layers, tools = true, height = 620 }: { view: 'map' | 'diagram'; reading?: Reading | null; source?: { text: string; to?: string; stale?: boolean }; layers?: Layer[]; tools?: boolean; height?: number }) {
  const { opened, chosen } = useDesk()
  const may = useMay('edit_model') && tools
  const undo = useUndo()
  const change = useChange()
  const [adding, setAdding] = useState<{ kind?: string; start?: Values } | null>(null)
  const [mode, setMode] = useState<'look' | 'place' | 'move'>('look')
  const all = opened?.version.document.components
  if (!all) return null
  const at = chosen ? all[chosen] : undefined
  const near: Values = at?.kind === 'bus' ? { bus: at.id } : at?.kind === 'hydrogen_node' ? { node: at.id } : at?.kind === 'substation' ? { substation: at.id } : {}
  const connect = (a: Component, b: Component) => {
    if (a.kind === 'hydrogen_node' && b.kind === 'hydrogen_node') setAdding({ kind: 'hydrogen_pipeline', start: { node_from: a.id, node_to: b.id } })
    else if (a.kind === 'bus' && b.kind === 'bus') setAdding(a.v_nom_kv === b.v_nom_kv ? { kind: 'line', start: { bus_from: a.id, bus_to: b.id } } : { kind: 'transformer', start: Number(a.v_nom_kv) > Number(b.v_nom_kv) ? { bus_hv: a.id, bus_lv: b.id } : { bus_hv: b.id, bus_lv: a.id } })
  }
  return (
    <div className="workspace">
      <div className="workspace-bar">
        {may && <>
          <Button icon={<Plus size={15} />} onClick={() => setAdding({ start: near })}>Add</Button>
          {view === 'map' && <Button className={mode === 'place' ? 'on' : ''} onClick={() => setMode(mode === 'place' ? 'look' : 'place')}>Place on the map</Button>}
          {view === 'map' && <Button className={mode === 'move' ? 'on' : ''} icon={<Move size={15} />} onClick={() => setMode(mode === 'move' ? 'look' : 'move')}>Move</Button>}
          <Button icon={<Undo2 size={15} />} busy={undo.isPending} disabled={opened!.version.number < 2} onClick={() => undo.mutate()}>Undo</Button>
        </>}
        <span className="grow" />
        <span className="muted">{mode === 'place' ? 'Click the map where the new component stands' : mode === 'move' ? 'Drag a component to its new place' : view === 'diagram' && may ? 'Drag from one busbar to another to join them' : ''}</span>
        {source && <span className={source.stale ? 'source stale' : 'source'}>{source.to ? <Link to={source.to}>{source.text}</Link> : source.text}</span>}
      </div>
      <div className={at ? 'workspace-body with-side' : 'workspace-body'} style={{ height }}>
        {view === 'map' ? (
          <SystemMap key={layers?.join() ?? 'all'} overlay={reading ?? undefined} start={layers} onPlace={mode === 'place' ? (p) => { setMode('look'); setAdding({ start: { ...near, location: p } }) } : undefined}
            onMove={mode === 'move' ? (id, p) => change.mutate({ operations: [{ op: 'update', id, values: { location: p } }], summary: `${all[id].name} moved` }) : undefined} />
        ) : <Diagram readings={reading ?? undefined} onConnect={may ? connect : undefined} />}
        {at && <Inspector key={at.id} readings={about(at.id, reading)} />}
      </div>
      {source?.stale && <Note tone="warning">The values on the drawing were calculated for an earlier version of the model. {source.to && <Link to={source.to}>Run it again</Link>}</Note>}
      {adding && <AddDialog kind={adding.kind} start={adding.start} onClose={() => setAdding(null)} />}
    </div>
  )
}

export const kindName = (k: string) => KINDS[k] ?? k
