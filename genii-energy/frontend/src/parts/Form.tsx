import { RotateCcw } from 'lucide-react'
import { useEffect, useState } from 'react'
import { num, unit, words } from '../lib/format'
import { choices, names, plain, type Plain } from '../lib/schema'
import type { Component, Schema, Values } from '../lib/types'
import { Fold, IconButton } from './ui'

interface Props {
  schema: Schema
  values: Values
  onChange: (values: Values) => void
  components?: Record<string, Component>
  study?: string
  errors?: Record<string, string>
  skip?: string[]
  assumed?: Record<string, string>
  only?: string[]
}

/** A form made from the engine's own description of its inputs: names, units, limits and choices all come from there. */
export function Form({ schema, values, onChange, components, study, errors = {}, skip = [], assumed = {}, only }: Props) {
  const fields = Object.entries(schema.properties ?? {}).filter(([k]) => !skip.includes(k) && (!only || only.includes(k)))
  const main = fields.filter(([, s]) => !s.advanced)
  const rest = fields.filter(([, s]) => s.advanced)
  const one = ([key, raw]: [string, Schema]) => (
    <Input key={key} name={key} s={plain(raw, schema)} raw={raw} value={values[key]} error={errors[key]} assumed={assumed[key]} options={referTo(key, study, components, plain(raw, schema))} onChange={(v) => onChange({ ...values, [key]: v })} />
  )
  return (
    <div className="form">
      {main.map(one)}
      {rest.length > 0 && <Fold title="More settings" count={rest.length}><div className="form">{rest.map(one)}</div></Fold>}
    </div>
  )
}

function referTo(key: string, study: string | undefined, components: Props['components'], s: Plain) {
  const kinds = names(key, study, s)
  return kinds && choices(kinds, components)
}

const TITLES: Record<string, string> = { bus: 'Busbar', bus_from: 'From busbar', bus_to: 'To busbar', bus_hv: 'High-voltage busbar', bus_lv: 'Low-voltage busbar', node: 'Hydrogen node', node_from: 'From hydrogen node', node_to: 'To hydrogen node', line_type: 'Conductor type' }

function Input({ name, s, raw, value, onChange, error, options, assumed }: { name: string; s: Plain; raw: Schema; value: unknown; onChange: (v: unknown) => void; error?: string; options: Component[] | null; assumed?: string }) {
  const title = TITLES[name] ?? (s.title && s.title.toLowerCase() !== name.replace(/_/g, ' ') ? s.title : words(name))
  const base = raw.default
  const changed = base !== undefined && value !== undefined && JSON.stringify(value) !== JSON.stringify(base)
  const label = <span className="field-label">{title}{s.unit && <small>{unit(s.unit)}</small>}</span>
  const reset = changed && <IconButton label={`Back to ${base === null ? 'empty' : num(base)}`} className="reset" onClick={() => onChange(base)}><RotateCcw size={12} /></IconButton>
  let control
  if (options) {
    control = <select value={String(value ?? '')} onChange={(e) => onChange(e.target.value || null)}><option value="">{s.optional ? 'Chosen by the engine' : 'Choose…'}</option>{options.map((c) => <option key={c.id} value={c.id}>{c.name}{typeof c.v_nom_kv === 'number' && !c.name.includes('kV') ? `, ${c.v_nom_kv} kV` : ''}</option>)}</select>
  } else if (s.type === 'boolean') {
    return <div className="field toggle"><label><input type="checkbox" checked={Boolean(value)} onChange={(e) => onChange(e.target.checked)} />{title}</label>{reset}</div>
  } else if (s.enum) {
    control = <select value={String(value ?? '')} onChange={(e) => onChange(e.target.value === '' ? null : s.enum!.find((x) => String(x) === e.target.value))}>{(s.optional || value === undefined || value === null) && <option value="">{s.optional ? 'Not set' : 'Choose…'}</option>}{s.enum.map((x) => <option key={x} value={x}>{LONG[String(x)] ?? words(String(x))}</option>)}</select>
  } else if (s.type === 'number' || s.type === 'integer') {
    control = <NumberInput value={value as number | null | undefined} whole={s.type === 'integer'} placeholder={s.optional ? 'Set by the engine' : ''} onChange={onChange} />
  } else if (s.type === 'array' && s.items && plain(s.items, raw).enum) {
    const list = (value ?? []) as string[]
    return <fieldset className="field many">{<legend className="field-label">{title}</legend>}<div>{plain(s.items, raw).enum!.map((x) => <label key={x}><input type="checkbox" checked={list.includes(String(x))} onChange={(e) => onChange(e.target.checked ? [...list, x] : list.filter((y) => y !== x))} />{LONG[String(x)] ?? words(String(x))}</label>)}</div>{error && <span className="field-error">{error}</span>}</fieldset>
  } else if (s.type === 'array' && s.items?.type === 'number') {
    control = <NumbersInput value={value as number[] | null | undefined} onChange={onChange} />
  } else if (s.type === 'array' || s.type === 'object') {
    control = <JsonInput value={value} onChange={onChange} />
  } else if (s.pattern?.startsWith('^\\d{4}')) {
    control = <input type="date" value={String(value ?? '').slice(0, 10)} onChange={(e) => onChange(e.target.value)} />
  } else {
    control = <input type="text" value={String(value ?? '')} maxLength={s.maxLength} placeholder={s.optional ? 'Chosen by the engine' : ''} onChange={(e) => onChange(e.target.value === '' && s.optional ? null : e.target.value)} />
  }
  return (
    <label className={`field ${error ? 'bad' : ''}`}>
      {label}
      <span className="control">{control}{reset}</span>
      {assumed && <span className="field-hint assumed">Assumed: {assumed}</span>}
      {error && <span className="field-error">{error}</span>}
    </label>
  )
}

const LONG: Record<string, string> = {
  '3ph': 'Three-phase', '2ph': 'Phase to phase', '1ph': 'Phase to earth', newton: 'Newton-Raphson', fast_decoupled: 'Fast decoupled', dc: 'DC', ac: 'AC', pem: 'PEM', soec: 'Solid oxide', ccgt: 'Combined-cycle gas turbine', ocgt: 'Open-cycle gas turbine',
  chp: 'Combined heat and power', csp: 'Concentrated solar', solar_pv: 'Solar PV', wind_offshore: 'Offshore wind', wind_onshore: 'Onshore wind', ev_charging: 'Vehicle charging',
}

function NumberInput({ value, onChange, whole, placeholder }: { value: number | null | undefined; onChange: (v: unknown) => void; whole: boolean; placeholder: string }) {
  const [text, setText] = useState(value === null || value === undefined ? '' : String(value))
  useEffect(() => {
    setText((t) => (Number(t.replace(/,/g, '')) === value && t.trim() !== '' ? t : value === null || value === undefined ? '' : Number.isNaN(value) ? t : String(value)))
  }, [value])
  return <input type="text" inputMode={whole ? 'numeric' : 'decimal'} value={text} placeholder={placeholder} onChange={(e) => {
    setText(e.target.value)
    const t = e.target.value.replace(/,/g, '').trim()
    onChange(t === '' ? null : Number(t))
  }} />
}

function NumbersInput({ value, onChange }: { value: number[] | null | undefined; onChange: (v: unknown) => void }) {
  const [text, setText] = useState((value ?? []).join(', '))
  return <textarea rows={2} value={text} placeholder="Numbers with commas or new lines between them; empty for the engine's own" onChange={(e) => {
    setText(e.target.value)
    const list = e.target.value.split(/[\s,;]+/).filter(Boolean).map(Number)
    onChange(list.length ? list : null)
  }} />
}

function JsonInput({ value, onChange }: { value: unknown; onChange: (v: unknown) => void }) {
  const [text, setText] = useState(value === undefined || value === null ? '' : JSON.stringify(value, null, 1))
  const [bad, setBad] = useState(false)
  return <><textarea rows={4} className="mono" value={text} placeholder="JSON" onChange={(e) => {
    setText(e.target.value)
    try {
      onChange(e.target.value.trim() ? JSON.parse(e.target.value) : null)
      setBad(false)
    } catch {
      setBad(true)
    }
  }} />{bad && <span className="field-error">This is not complete JSON yet; the last complete value is used</span>}</>
}
