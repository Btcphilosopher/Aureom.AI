import { Trash2 } from 'lucide-react'
import { useRef, useState } from 'react'
import { useApi } from '../components/api'
import { SchemaFields, type Override } from '../components/schema'
import type { Connector, ConnectorKind, Definition, Dict, NodeSpec, NodeType } from '../components/types'
import { Button, Field, LevelMark, Note, TextField } from '../components/ui'
import { Conditions } from './Conditions'
import { every, type Reference } from './graph'

type Set = (v: unknown) => void

/** Write into the field that was used last, at its cursor. */
function insert(field: HTMLInputElement | HTMLTextAreaElement, text: string) {
  const proto = field instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype
  const at = field.selectionStart ?? field.value.length
  const to = field.selectionEnd ?? at
  const next = /^\{\{\s*\}\}$/.test(field.value) ? text : field.value.slice(0, at) + text + field.value.slice(to)
  Object.getOwnPropertyDescriptor(proto, 'value')!.set!.call(field, next)
  field.dispatchEvent(new Event('input', { bubbles: true }))
  field.focus()
}

export function References({ list, target }: { list: Reference[]; target: () => HTMLInputElement | HTMLTextAreaElement | null }) {
  if (!list.length) return null
  const groups = [...new Set(list.map((r) => r.from))]
  return (
    <details>
      <summary>Values you can use here</summary>
      <p className="small muted" style={{ margin: '6px 0' }}>Click into a field, then choose a value to put there.</p>
      {groups.map((g) => (
        <div key={g} style={{ marginBottom: 8 }}><h3 className="small" style={{ marginBottom: 4 }}>{g}</h3><div className="chips">{list.filter((r) => r.from === g).map((r) => (
          <button key={r.text} type="button" className="chip" title={r.text} onMouseDown={(e) => e.preventDefault()} onClick={() => { const f = target(); if (f) insert(f, r.text); else void navigator.clipboard?.writeText(r.text) }}><span>{r.label}</span></button>
        ))}</div></div>
      ))}
    </details>
  )
}

/** Remembers which text field was used last inside an element. */
export function useLastField() {
  const last = useRef<HTMLInputElement | HTMLTextAreaElement | null>(null)
  const watch = (e: React.FocusEvent) => { const t = e.target; if (t instanceof HTMLTextAreaElement || (t instanceof HTMLInputElement && ['text', 'search', 'url'].includes(t.type))) last.current = t }
  return [() => (last.current?.isConnected ? last.current : null), watch] as const
}

const Choice = ({ id, value, set, options, empty }: { id: string; value: unknown; set: Set; options: [string, string][]; empty: string }) => (
  <select id={id} className="input" value={String(value ?? '')} onChange={(e) => set(e.target.value || undefined)}>
    <option value="">{empty}</option>
    {Boolean(value) && !options.some(([v]) => v === value) && <option value={String(value)}>{String(value)} (not set up)</option>}
    {options.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
  </select>
)

interface Props {
  step: NodeSpec; kind: NodeType | undefined; definition: Definition; kinds: Map<string, NodeType>; references: Reference[]; problems: { field: string | null; message: string }[]
  editable: boolean; onChange: (n: NodeSpec) => void; onRename: (id: string) => void; onRemove: () => void; onOpen: () => void
}

export function StepPanel({ step, kind, definition, kinds, references, problems, editable, onChange, onRename, onRemove, onOpen }: Props) {
  const connectors = useApi<Connector[]>('/connectors')
  const connectorKinds = useApi<ConnectorKind[]>('/connectors/kinds', { staleTime: Infinity })
  const profiles = useApi<{ name: string }[]>('/browser/profiles', { enabled: 'profile' in (kind?.schema.properties ?? {}) })
  const [last, watch] = useLastField()
  const [id, setId] = useState(step.id)
  const badId = !/^[a-z][a-z0-9_]{0,59}$/.test(id) ? 'Small letters, digits and _, starting with a letter' : id !== step.id && every(definition).some((n) => n.id === id) ? 'Another step has this id' : ''
  const put = (patch: Partial<NodeSpec>) => onChange({ ...step, ...patch })
  const retry = step.retry ?? { attempts: 3, delay: 2, backoff: 2 }

  const override: Override = (name, value, set, fid) => {
    const all = connectors.data ?? []
    if (name === 'when' || name === 'where') return <Conditions value={value as never} onChange={set as never} />
    if (name === 'profile') return <Choice id={fid} value={value} set={set} empty="None" options={(profiles.data ?? []).map((p) => [p.name, p.name])} />
    if (name === 'account') return <Choice id={fid} value={value} set={set} empty="The only one there is" options={all.filter((c) => ['Email', 'Office suite'].includes(c.category)).map((c) => [c.name, `${c.name} (${c.title})`])} />
    if (name === 'connector') return <Choice id={fid} value={value} set={set} empty="Choose a connection" options={all.filter((c) => !step.type.startsWith('db.') || c.kind === 'database').map((c) => [c.name, `${c.name} (${c.title})`])} />
    if (name === 'operation') {
      const c = all.find((x) => x.name === step.params.connector)
      const offered = c?.config.operations && typeof c.config.operations === 'object' ? Object.entries(c.config.operations as Record<string, { description?: string }>).map(([k, o]): [string, string] => [k, o.description || k])
        : (connectorKinds.data?.find((k) => k.kind === c?.kind)?.operations ?? []).filter((o) => (step.type === 'connector.read' ? o.level < 3 : step.type === 'connector.write' ? o.level === 3 : o.level === 4)).map((o): [string, string] => [o.name, o.description || o.name])
      return <Choice id={fid} value={value} set={set} empty={c ? 'Choose an operation' : 'Choose the connection first'} options={offered} />
    }
    if (name === 'covers') {
      const list = (value as string[] | undefined) ?? []
      const risky = every(definition).filter((n) => (kinds.get(n.type)?.level ?? 1) >= 3)
      return risky.length ? <div className="stack s">{risky.map((n) => <label key={n.id} className="check"><input type="checkbox" checked={list.includes(n.id)} onChange={(e) => { const next = e.target.checked ? [...list, n.id] : list.filter((x) => x !== n.id); set(next.length ? next : undefined) }} /><span>{n.name || n.id}</span></label>)}</div> : <p className="small muted">No step in this workflow changes anything outside.</p>
    }
    return undefined
  }

  return (
    <fieldset disabled={!editable} className="plain" onFocus={watch}>
      <div className="section">
        <div className="row between"><span className="muted">{kind?.title ?? step.type}</span>{kind && <LevelMark level={kind.level} />}</div>
        {kind && <p className="small muted">{kind.description}</p>}
        {problems.filter((p) => !p.field).map((p) => <Note key={p.message} kind="critical">{p.message}</Note>)}
        <TextField label="Name" value={step.name} onChange={(name) => put({ name })} />
        {step.type === 'loop' && <Button onClick={onOpen}>Open the steps inside ({step.body?.nodes.length ?? 0})</Button>}
      </div>
      <div className="section">
        {kind ? <SchemaFields key={step.id} schema={kind.schema} value={step.params} onChange={(params: Dict) => put({ params })} references override={override}
          errors={Object.fromEntries(problems.filter((p) => p.field).map((p) => [p.field!.split('.')[0]!, p.message]))} />
          : <Note kind="critical">This installation does not know the block “{step.type}”.</Note>}
        <References list={references} target={last} />
      </div>
      <details className="section">
        <summary>When it fails</summary>
        <Field label="After the last attempt">{(fid) => <select id={fid} className="input" value={step.on_error ?? 'fail'} onChange={(e) => put({ on_error: e.target.value as NodeSpec['on_error'] })}><option value="fail">Stop the run</option><option value="continue">Go on with the next step</option><option value="route">Follow the “On error” connection</option></select>}</Field>
        <TextField label="Attempts" type="number" min={1} max={10} hint={kind && kind.level >= 3 ? 'A step that may already have taken effect is never repeated blindly.' : undefined} value={String(retry.attempts)} onChange={(v) => put({ retry: { ...retry, attempts: Math.min(10, Math.max(1, Number(v) || 1)) } })} />
        <TextField label="Seconds between attempts" type="number" min={0} max={600} value={String(retry.delay)} onChange={(v) => put({ retry: { ...retry, delay: Math.max(0, Number(v) || 0) } })} />
        <TextField label="Time limit in seconds" type="number" min={1} value={step.timeout ? String(step.timeout) : ''} placeholder="The limit of this kind of block" onChange={(v) => put({ timeout: v ? Math.max(1, Number(v)) : null })} />
      </details>
      <div className="section">
        <TextField label="Id" hint="Other steps refer to it by this. References are changed with it." error={badId} className="input code" value={id} onChange={setId} onBlur={() => { if (!badId && id !== step.id) onRename(id) }} />
        <div><Button look="danger" small icon={<Trash2 size={14} />} onClick={onRemove}>Remove this step</Button></div>
      </div>
    </fieldset>
  )
}
