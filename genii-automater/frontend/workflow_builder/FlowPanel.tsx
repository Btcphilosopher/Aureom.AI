import { Plus, X } from 'lucide-react'
import { useState } from 'react'
import { timezone, useApi } from '../components/api'
import { FileInput } from '../components/files'
import { AnyInput } from '../components/schema'
import type { Connector, Definition, InputSpec } from '../components/types'
import { Button, Field, TextField } from '../components/ui'
import { ConditionRow } from './Conditions'
import type { Reference } from './graph'
import { References, useLastField } from './StepPanel'

const TYPES: [InputSpec['type'], string][] = [['text', 'Text'], ['number', 'Number'], ['boolean', 'Yes or no'], ['date', 'Date'], ['file', 'One file'], ['files', 'Files'], ['folder', 'A folder'], ['list', 'A list'], ['object', 'A record']]
const DAYS = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday']
const slug = (t: string) => t.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^[^a-z]+|_+$/g, '').slice(0, 60)

type Rhythm = 'hour' | 'day' | 'workday' | 'week' | 'month' | 'custom'
function parse(cron: string): { rhythm: Rhythm; time: string; day: string } {
  const [m = '0', h = '9', dom = '*', mon = '*', dow = '*'] = cron.split(/\s+/)
  const time = `${h.padStart(2, '0')}:${m.padStart(2, '0')}`
  const plain = /^\d+$/.test(m) && mon === '*'
  if (plain && h === '*' && dom === '*' && dow === '*') return { rhythm: 'hour', time: `00:${m.padStart(2, '0')}`, day: '' }
  if (!plain || !/^\d+$/.test(h)) return { rhythm: 'custom', time: '09:00', day: '1' }
  if (dom === '*' && dow === '*') return { rhythm: 'day', time, day: '' }
  if (dom === '*' && dow === '1-5') return { rhythm: 'workday', time, day: '' }
  if (dom === '*' && /^[0-6]$/.test(dow)) return { rhythm: 'week', time, day: dow }
  if (/^\d+$/.test(dom) && dow === '*') return { rhythm: 'month', time, day: dom }
  return { rhythm: 'custom', time, day: '1' }
}
function build(rhythm: Rhythm, time: string, day: string): string {
  const [h = 9, m = 0] = time.split(':').map(Number)
  return { hour: `${m} * * * *`, day: `${m} ${h} * * *`, workday: `${m} ${h} * * 1-5`, week: `${m} ${h} * * ${/^[0-6]$/.test(day) ? day : 1}`, month: `${m} ${h} ${Math.min(28, Math.max(1, Number(day) || 1))} * *`, custom: `${m} ${h} * * *` }[rhythm]
}

function Starts({ d, onChange }: { d: Definition; onChange: (d: Definition) => void }) {
  const mail = useApi<Connector[]>('/connectors').data?.filter((c) => ['Email', 'Office suite'].includes(c.category)) ?? []
  const [custom, setCustom] = useState(d.schedule ? parse(d.schedule.cron).rhythm === 'custom' : false)
  const how = d.schedule ? 'schedule' : d.trigger?.kind ?? 'manual'
  const config = d.trigger?.config ?? {}
  const text = (k: string) => String(config[k] ?? '')
  const set = (k: string) => (v: string) => onChange({ ...d, trigger: { ...d.trigger!, config: { ...config, [k]: v || undefined } } })
  const s = parse(d.schedule?.cron ?? '0 9 * * 1')
  const rhythm: Rhythm = custom ? 'custom' : s.rhythm
  const when = (r: Rhythm, time = s.time, day = s.day) => { setCustom(r === 'custom'); onChange({ ...d, schedule: { cron: r === 'custom' ? d.schedule!.cron : build(r, time, day), timezone: d.schedule!.timezone } }) }
  return (
    <div className="section">
      <Field label="Starts">{(id) => (
        <select id={id} className="input" value={how} onChange={(e) => {
          const v = e.target.value
          onChange({ ...d, schedule: v === 'schedule' ? { cron: '0 9 * * 1', timezone } : null, trigger: v === 'manual' || v === 'schedule' ? null : { kind: v as 'folder', config: v === 'folder' ? { path: 'files' } : {}, input: d.inputs[0]?.name ?? null } })
        }}><option value="manual">By hand</option><option value="schedule">On a schedule</option><option value="folder">When a file arrives</option><option value="email">When a message arrives</option><option value="webhook">When a web address is called</option></select>
      )}</Field>
      {d.schedule && (
        <>
          <Field label="How often">{(id) => <select id={id} className="input" value={rhythm} onChange={(e) => when(e.target.value as Rhythm)}><option value="hour">Every hour</option><option value="day">Every day</option><option value="workday">Every weekday</option><option value="week">Every week</option><option value="month">Every month</option><option value="custom">Another rhythm</option></select>}</Field>
          {rhythm === 'week' && <Field label="Day">{(id) => <select id={id} className="input" value={s.day} onChange={(e) => when('week', s.time, e.target.value)}>{DAYS.map((x, i) => <option key={x} value={i}>{x}</option>)}</select>}</Field>}
          {rhythm === 'month' && <TextField label="Day of the month" type="number" min={1} max={28} value={s.day} onChange={(v) => when('month', s.time, v)} />}
          {rhythm === 'custom' ? <TextField label="Cron expression" hint="Minute, hour, day of month, month, day of week" className="input code" value={d.schedule.cron} onChange={(cron) => onChange({ ...d, schedule: { ...d.schedule!, cron } })} />
            : rhythm === 'hour' ? <TextField label="Minutes past the hour" type="number" min={0} max={59} value={String(Number(s.time.slice(3)))} onChange={(v) => when('hour', `00:${v.padStart(2, '0')}`)} />
            : <TextField label="Time" type="time" value={s.time} onChange={(v) => v && when(rhythm, v)} />}
          <TextField label="Time zone" value={d.schedule.timezone} onChange={(z) => onChange({ ...d, schedule: { ...d.schedule!, timezone: z } })} list="zones" />
          <datalist id="zones">{Intl.supportedValuesOf('timeZone').map((z) => <option key={z} value={z} />)}</datalist>
        </>
      )}
      {d.trigger?.kind === 'folder' && (
        <>
          <Field label="Folder to watch">{(id) => <FileInput id={id} pick="folder" value={text('path') ? [text('path')] : []} onChange={(v) => set('path')(v[0] ?? '')} />}</Field>
          <TextField label="Only files like" placeholder="*.pdf" value={text('pattern')} onChange={set('pattern')} />
        </>
      )}
      {d.trigger?.kind === 'email' && (
        <>
          <Field label="Mail account">{(id) => <select id={id} className="input" value={text('account')} onChange={(e) => set('account')(e.target.value)}><option value="">The only one there is</option>{mail.map((c) => <option key={c.name}>{c.name}</option>)}</select>}</Field>
          <TextField label="From" value={text('sender')} onChange={set('sender')} /><TextField label="Subject contains" value={text('subject')} onChange={set('subject')} /><TextField label="Text contains" value={text('text')} onChange={set('text')} />
        </>
      )}
      {d.trigger?.kind === 'webhook' && <p className="small muted">The address appears on the automation's page once it is saved.</p>}
      {d.trigger && <Field label="Put what arrived into" hint="One of the things this workflow asks for">{(id) => <select id={id} className="input" value={d.trigger!.input ?? ''} onChange={(e) => onChange({ ...d, trigger: { ...d.trigger!, input: e.target.value || null } })}><option value="">Nothing</option>{d.inputs.map((i) => <option key={i.name} value={i.name}>{i.label || i.name}</option>)}</select>}</Field>}
    </div>
  )
}

/** What belongs to the workflow as a whole. Shown while no step is chosen. */
export function FlowPanel({ d, onChange, references, editable }: { d: Definition; onChange: (d: Definition) => void; references: Reference[]; editable: boolean }) {
  const [last, watch] = useLastField()
  const input = (i: number, patch: Partial<InputSpec>) => onChange({ ...d, inputs: d.inputs.map((x, n) => (n === i ? { ...x, ...patch } : x)) })
  const outputs = Object.entries(d.outputs)
  return (
    <fieldset disabled={!editable} className="plain" onFocus={watch}>
      <div className="section"><h2>Workflow</h2><Field label="What it does">{(id) => <textarea id={id} className="input" rows={2} value={d.description} onChange={(e) => onChange({ ...d, description: e.target.value })} />}</Field></div>
      <Starts d={d} onChange={onChange} />
      <div className="section">
        <h3>Asks for</h3>
        {d.inputs.map((x, i) => (
          <div key={i} className="paper stack s">
            <div className="row between"><span className="mono small muted">inputs.{x.name}</span><Button look="quiet" small icon={<X size={14} />} aria-label={`Remove ${x.label || x.name}`} onClick={() => onChange({ ...d, inputs: d.inputs.filter((_, n) => n !== i) })} /></div>
            <TextField label="Label" value={x.label} onChange={(label) => input(i, { label })} />
            <Field label="Kind">{(id) => <select id={id} className="input" value={x.type} onChange={(e) => input(i, { type: e.target.value as InputSpec['type'], default: null })}>{TYPES.map(([t, l]) => <option key={t} value={t}>{l}</option>)}</select>}</Field>
            <label className="check"><input type="checkbox" checked={x.required} onChange={(e) => input(i, { required: e.target.checked })} /><span>Required</span></label>
          </div>
        ))}
        <AddNamed label="Something to ask for" placeholder="Folder of invoices" onAdd={(label) => { let name = slug(label) || 'value'; for (let n = 2; d.inputs.some((x) => x.name === name); n++) name = `${slug(label)}_${n}`; onChange({ ...d, inputs: [...d.inputs, { name, label, type: 'text', required: true, default: null, description: '' }] }) }} />
      </div>
      <div className="section">
        <h3>Is complete when</h3>
        <p className="small muted">Checked at the end of every run. A run that does not meet it counts as failed.</p>
        {d.completion.map((c, i) => (
          <div key={i} className="paper stack s">
            <div className="row between"><span className="small muted">{i + 1}</span><Button look="quiet" small icon={<X size={14} />} aria-label="Remove" onClick={() => onChange({ ...d, completion: d.completion.filter((_, n) => n !== i) })} /></div>
            <TextField label="In words" value={c.description} onChange={(description) => onChange({ ...d, completion: d.completion.map((x, n) => (n === i ? { ...x, description } : x)) })} />
            <ConditionRow value={c.check} onChange={(check) => onChange({ ...d, completion: d.completion.map((x, n) => (n === i ? { ...x, check } : x)) })} />
          </div>
        ))}
        <div><Button small icon={<Plus size={14} />} onClick={() => onChange({ ...d, completion: [...d.completion, { description: '', check: { left: '', op: 'not_empty' } }] })}>Add a condition</Button></div>
      </div>
      <div className="section">
        <h3>Results</h3>
        {outputs.map(([k, v], i) => <div key={i} className="stack s"><div className="row between"><span className="mono small">{k}</span><Button look="quiet" small icon={<X size={14} />} aria-label={`Remove ${k}`} onClick={() => onChange({ ...d, outputs: Object.fromEntries(outputs.filter((_, n) => n !== i)) })} /></div><AnyInput aria-label={`Value of ${k}`} value={v} onChange={(x) => onChange({ ...d, outputs: { ...d.outputs, [k]: x ?? '' } })} /></div>)}
        <AddNamed label="Name of a result" placeholder="workbook" onAdd={(k) => slug(k) && onChange({ ...d, outputs: { ...d.outputs, [slug(k)]: '' } })} />
        <References list={references} target={last} />
      </div>
      <details className="section">
        <summary>Limits</summary>
        <TextField label="Working time in minutes" type="number" min={1} max={1440} hint="Time spent waiting for people does not count" value={String(Math.round(d.timeout / 60))} onChange={(v) => onChange({ ...d, timeout: Math.min(1440, Math.max(1, Number(v) || 1)) * 60 })} />
        <TextField label="Steps at the same time" type="number" min={1} max={16} value={String(d.concurrency)} onChange={(v) => onChange({ ...d, concurrency: Math.min(16, Math.max(1, Number(v) || 1)) })} />
      </details>
    </fieldset>
  )
}

function AddNamed({ label, placeholder, onAdd }: { label: string; placeholder: string; onAdd: (v: string) => void }) {
  const [v, set] = useState('')
  const add = () => { if (v.trim()) { onAdd(v.trim()); set('') } }
  return <div className="row" style={{ flexWrap: 'nowrap' }}><input className="input" aria-label={label} placeholder={placeholder} value={v} onChange={(e) => set(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); add() } }} /><Button small icon={<Plus size={14} />} onClick={add}>Add</Button></div>
}
