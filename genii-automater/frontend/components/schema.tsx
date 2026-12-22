import { Plus, Trash2 } from 'lucide-react'
import { useEffect, useState, type ReactNode } from 'react'
import { sentence } from './format'
import type { Dict, Schema } from './types'
import { Button, Field } from './ui'

type Defs = Record<string, Schema>
const REFERENCE = /\{\{[^]*\}\}/

/** Follow references and drop the "or null" alternative, which an empty field stands for. */
function settle(s: Schema, defs: Defs): Schema & { optional?: boolean } {
  if (s.$ref) return { ...settle(defs[s.$ref.split('/').pop()!] ?? {}, defs), description: s.description, default: s.default }
  if (s.anyOf) {
    const real = s.anyOf.filter((x) => x.type !== 'null')
    if (real.length === 1) return { ...settle(real[0]!, defs), title: s.title, description: s.description, default: s.default, optional: true }
    const secret = real.find((x) => x.writeOnly || x.format === 'password')
    return { ...(secret ?? { type: 'string' }), title: s.title, description: s.description, default: s.default }
  }
  return s
}

/** JSON written by hand, kept as text until it can be read. */
export function JsonInput({ id, value, onChange, rows = 5 }: { id?: string; value: unknown; onChange: (v: unknown) => void; rows?: number }) {
  const [text, setText] = useState(() => (value === undefined ? '' : JSON.stringify(value, null, 2)))
  const [bad, setBad] = useState('')
  const outside = JSON.stringify(value)
  useEffect(() => {
    try { if (JSON.stringify(JSON.parse(text)) === outside) return } catch { if (bad) return }
    setText(value === undefined ? '' : JSON.stringify(value, null, 2))
  }, [outside]) // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <>
      <textarea id={id} rows={rows} spellCheck={false} className={`input code ${bad ? 'bad' : ''}`} value={text}
        onChange={(e) => {
          setText(e.target.value)
          if (!e.target.value.trim()) { setBad(''); onChange(undefined); return }
          try { onChange(JSON.parse(e.target.value)); setBad('') } catch { setBad('This is not complete JSON yet') }
        }} />
      {bad && <span className="error">{bad}</span>}
    </>
  )
}

/** A value of any simple type: numbers and yes/no are recognised, everything else is text. */
export function AnyInput({ value, onChange, className = '', ...rest }: { value: unknown; onChange: (v: unknown) => void } & Omit<React.InputHTMLAttributes<HTMLInputElement>, 'value' | 'onChange'>) {
  const shown = value === undefined || value === null ? '' : typeof value === 'object' ? JSON.stringify(value) : String(value)
  const read = (t: string): unknown => {
    if (t === '') return undefined
    if (t === 'true' || t === 'false') return t === 'true'
    if (/^-?(0|[1-9]\d*)(\.\d*[1-9])?$/.test(t) && t.length < 16) return Number(t)
    if (/^[[{]/.test(t) && !t.startsWith('{{')) { try { return JSON.parse(t) } catch { return t } }
    return t
  }
  return <input className={`input ${REFERENCE.test(shown) ? 'code' : ''} ${className}`} value={shown} onChange={(e) => onChange(read(e.target.value))} {...rest} />
}

export type Override = (name: string, value: unknown, set: (v: unknown) => void, id: string) => ReactNode | undefined

/** One value described by a JSON Schema. Text of the form {{ … }} is accepted anywhere: it takes the value from another step. */
function Control({ id, name, schema, value, onChange, defs, depth, references }: {
  id: string; name: string; schema: Schema; value: unknown; onChange: (v: unknown) => void; defs: Defs; depth: number; references: boolean
}) {
  const s = settle(schema, defs)
  if (references && typeof value === 'string' && REFERENCE.test(value) && s.type !== 'string')
    return <input id={id} className="input code" value={value} onChange={(e) => onChange(e.target.value || undefined)} />
  if (s.enum) {
    return (
      <select id={id} className="input" value={String(value ?? s.default ?? '')} onChange={(e) => onChange(e.target.value || undefined)}>
        {(value ?? s.default) === undefined && <option value="">Choose</option>}
        {s.enum.map((o) => <option key={o} value={o}>{sentence(o)}</option>)}
      </select>
    )
  }
  if (s.type === 'boolean') {
    return <label className="check"><input id={id} type="checkbox" checked={Boolean(value ?? s.default)} onChange={(e) => onChange(e.target.checked)} /><span>Yes</span></label>
  }
  if (s.type === 'integer' || s.type === 'number') {
    return <input id={id} type="number" className="input" value={String(value ?? '')} placeholder={s.default != null ? String(s.default) : ''} onChange={(e) => onChange(e.target.value === '' ? undefined : Number(e.target.value))} />
  }
  if (s.type === 'string') {
    const long = ['body', 'message', 'sql', 'text', 'summary'].includes(name) || String(value ?? '').includes('\n')
    const shared = { id, value: String(value ?? ''), placeholder: s.default ? String(s.default) : '', className: `input ${references && REFERENCE.test(String(value ?? '')) ? 'code' : ''}` }
    return long ? <textarea rows={4} {...shared} onChange={(e) => onChange(e.target.value || undefined)} /> : <input {...shared} onChange={(e) => onChange(e.target.value || undefined)} />
  }
  if (s.type === 'array') {
    const item = settle(s.items ?? {}, defs)
    if (item.type === 'string' && !item.enum) {
      const list = Array.isArray(value) ? value : []
      return (
        <>
          <textarea id={id} className="input" rows={Math.max(2, Math.min(6, list.length + 1))} value={list.join('\n')} onChange={(e) => onChange(e.target.value ? e.target.value.split('\n') : undefined)} onBlur={() => { const kept = list.filter((x) => String(x).trim()); onChange(kept.length ? kept : undefined) }} />
          <span className="hint">One on each line</span>
        </>
      )
    }
    if (item.enum) {
      const list = (Array.isArray(value) ? value : (s.default as unknown[]) ?? []) as string[]
      return <div className="row">{item.enum.map((o) => <label key={o} className="check"><input type="checkbox" checked={list.includes(o)} onChange={(e) => onChange(e.target.checked ? [...list, o] : list.filter((x) => x !== o))} /><span>{o}</span></label>)}</div>
    }
    if (item.properties && depth < 2) {
      const list = (Array.isArray(value) ? value : []) as Dict[]
      const put = (i: number, v: Dict) => onChange(list.map((x, n) => (n === i ? v : x)))
      return (
        <div className="stack s">
          {list.map((x, i) => (
            <div key={i} className="paper">
              <div className="row between"><strong className="small">{i + 1}</strong><Button look="quiet" small icon={<Trash2 size={14} />} aria-label="Remove" onClick={() => onChange(list.filter((_, n) => n !== i))} /></div>
              <SchemaFields schema={item} defs={defs} value={x} onChange={(v) => put(i, v)} depth={depth + 1} references={references} />
            </div>
          ))}
          <div><Button small icon={<Plus size={14} />} onClick={() => onChange([...list, {}])}>Add</Button></div>
        </div>
      )
    }
  }
  if (s.properties && depth < 3) return <div className="paper"><SchemaFields schema={s} defs={defs} value={(value ?? {}) as Dict} onChange={(v) => onChange(Object.keys(v).length ? v : undefined)} depth={depth + 1} references={references} /></div>
  if (references && typeof value === 'string') return <input id={id} className="input code" value={value} onChange={(e) => onChange(e.target.value || undefined)} />
  if (!s.type && !s.properties && (value === undefined || value === null || typeof value !== 'object')) return <AnyInput id={id} value={value} onChange={onChange} />
  return <JsonInput id={id} value={value} onChange={onChange} />
}

/** A form for an object described by a JSON Schema: what a block or a connection needs. */
export function SchemaFields({ schema, defs, value, onChange, depth = 0, references = false, override, errors, skip = [] }: {
  schema: Schema; defs?: Defs; value: Dict; onChange: (v: Dict) => void; depth?: number; references?: boolean
  override?: Override; errors?: Record<string, string>; skip?: string[]
}) {
  const known = defs ?? schema.$defs ?? {}
  const set = (name: string, v: unknown) => {
    const next = { ...value }
    if (v === undefined) delete next[name]
    else next[name] = v
    onChange(next)
  }
  const names = Object.keys(schema.properties ?? {}).filter((n) => !skip.includes(n))
  if (!names.length) return <p className="muted small">There is nothing to set.</p>
  return (
    <div className="form">
      {names.map((name) => {
        const s = schema.properties![name]!
        const required = schema.required?.includes(name)
        const flat = settle(s, known)
        const linked = typeof value[name] === 'string' && REFERENCE.test(value[name])
        const linkable = references && !linked && flat.type !== 'string' && flat.type !== undefined
        const label = <>{sentence(name)}{!required && <span className="muted" style={{ fontWeight: 400 }}> (optional)</span>}</>
        const secret = s.writeOnly || s.format === 'password' || s.anyOf?.some((x) => x.writeOnly)
        const hint = secret ? 'Store the value under Secrets, then write secret://NAME here' : s.description
        const own = flat.type !== 'string' && references && linked
        const link = (linkable || own) && <button type="button" className="link small" onClick={() => set(name, own ? undefined : '{{  }}')}>{own ? 'Enter it here instead' : 'Take it from another step'}</button>
        return (
          <Field key={name} label={label} error={errors?.[name]} hint={hint || link ? <>{hint}{hint && link && '. '}{link}</> : undefined}>
            {(fid) => override?.(name, value[name], (v) => set(name, v), fid) ?? <Control id={fid} name={name} schema={s} value={value[name]} onChange={(v) => set(name, v)} defs={known} depth={depth} references={references} />}
          </Field>
        )
      })}
    </div>
  )
}
