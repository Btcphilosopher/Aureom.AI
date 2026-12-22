import { FileInput } from '../components/files'
import { JsonInput } from '../components/schema'
import type { Dict, InputSpec } from '../components/types'
import { Field } from '../components/ui'

const filled = (v: unknown) => v !== undefined && v !== null && v !== '' && !(Array.isArray(v) && !v.length)
export const ready = (specs: InputSpec[], values: Dict) => specs.every((s) => !s.required || filled(values[s.name]) || filled(s.default))

/** What a workflow asks for when it starts. */
export function InputFields({ specs, value, onChange, project }: { specs: InputSpec[]; value: Dict; onChange: (v: Dict) => void; project?: string }) {
  const set = (name: string, v: unknown) => { const next = { ...value }; if (filled(v)) next[name] = v; else delete next[name]; onChange(next) }
  return (
    <div className="form">
      {specs.map((s) => {
        const v = value[s.name] ?? s.default
        return (
          <Field key={s.name} label={<>{s.label || s.name}{!s.required && <span className="muted" style={{ fontWeight: 400 }}> (optional)</span>}</>} hint={s.description}>
            {(id) => {
              switch (s.type) {
                case 'file': case 'folder': return <FileInput id={id} pick={s.type} project={project} value={v ? [String(v)] : []} onChange={(x) => set(s.name, x[0])} />
                case 'files': return <FileInput id={id} pick="files" project={project} value={(v as string[]) ?? []} onChange={(x) => set(s.name, x)} />
                case 'boolean': return <label className="check"><input id={id} type="checkbox" checked={Boolean(v)} onChange={(e) => onChange({ ...value, [s.name]: e.target.checked })} /><span>Yes</span></label>
                case 'number': return <input id={id} className="input" type="number" value={String(v ?? '')} onChange={(e) => set(s.name, e.target.value === '' ? undefined : Number(e.target.value))} />
                case 'date': return <input id={id} className="input" type="date" value={String(v ?? '')} onChange={(e) => set(s.name, e.target.value)} />
                case 'list': case 'object': return <JsonInput id={id} value={v} onChange={(x) => set(s.name, x)} />
                default: return <input id={id} className="input" value={String(v ?? '')} onChange={(e) => set(s.name, e.target.value)} />
              }
            }}
          </Field>
        )
      })}
    </div>
  )
}
