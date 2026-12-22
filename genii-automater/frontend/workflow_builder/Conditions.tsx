import { Plus, X } from 'lucide-react'
import type { Condition } from '../components/types'
import { AnyInput } from '../components/schema'
import { Button } from '../components/ui'

const OPS: [string, string, boolean][] = [
  ['eq', 'is', true], ['ne', 'is not', true], ['gt', 'is more than', true], ['ge', 'is at least', true], ['lt', 'is less than', true], ['le', 'is at most', true],
  ['contains', 'contains', true], ['not_contains', 'does not contain', true], ['in', 'is one of', true], ['exists', 'is there', false], ['empty', 'is empty', false],
  ['not_empty', 'is not empty', false], ['is_true', 'is true', false], ['is_false', 'is false', false],
]
const takesRight = (op: string) => OPS.find(([o]) => o === op)?.[2] ?? true

export function ConditionRow({ value, onChange }: { value: Condition; onChange: (c: Condition) => void }) {
  return (
    <div className="stack s">
      <AnyInput aria-label="Value to look at" placeholder="{{ steps.read.type }}" value={value.left} onChange={(left) => onChange({ ...value, left })} />
      <select className="input" aria-label="Comparison" value={value.op} onChange={(e) => onChange(takesRight(e.target.value) ? { ...value, op: e.target.value } : { left: value.left, op: e.target.value })}>{OPS.map(([o, words]) => <option key={o} value={o}>{words}</option>)}</select>
      {takesRight(value.op) && <AnyInput aria-label="Compared with" value={value.right} onChange={(right) => onChange({ ...value, right })} />}
    </div>
  )
}

type Group = { all?: Condition[]; any?: Condition[] }
/** One or more comparisons that all, or at least one of which, must hold. */
export function Conditions({ value, onChange }: { value: Group | undefined; onChange: (g: Group | undefined) => void }) {
  const mode = value?.any?.length ? 'any' : 'all'
  const list = value?.[mode] ?? []
  // A workflow may use both lists; the one not shown here is kept as it is.
  const other = mode === 'any' ? value?.all ?? [] : []
  const put = (rows: Condition[], as: 'all' | 'any' = mode) => onChange(rows.length || other.length ? { ...(other.length ? { all: other } : {}), [as]: rows } : undefined)
  return (
    <div className="stack s">
      {list.length > 1 && !other.length && <select className="input" aria-label="How they combine" value={mode} onChange={(e) => put(list, e.target.value as 'all' | 'any')}><option value="all">All of these</option><option value="any">At least one of these</option></select>}
      {list.map((c, i) => (
        <div key={i} className="paper"><div className="row between"><span className="small muted">{i ? (mode === 'all' ? 'and' : 'or') : 'If'}</span><Button look="quiet" small icon={<X size={14} />} aria-label="Remove" onClick={() => put(list.filter((_, n) => n !== i))} /></div><ConditionRow value={c} onChange={(x) => put(list.map((y, n) => (n === i ? x : y)))} /></div>
      ))}
      {other.length > 0 && <p className="small muted">{other.length} further condition{other.length > 1 ? 's' : ''} must hold as well: {other.map((c) => `${c.left} ${c.op} ${c.right ?? ''}`).join('; ')}</p>}
      <div><Button small icon={<Plus size={14} />} onClick={() => put([...list, { left: '', op: 'eq', right: '' }])}>Add a condition</Button></div>
    </div>
  )
}
