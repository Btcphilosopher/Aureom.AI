import { Pencil, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { api, useApi } from '../components/api'
import { sentence, when } from '../components/format'
import { JsonInput } from '../components/schema'
import type { Dict } from '../components/types'
import { Button, ConfirmButton, Dialog, Empty, Loaded, Note, Page, Panel, useAction, useCan } from '../components/ui'
import { Value } from '../components/values'

interface Item { id: string; kind: string; kind_label: string; key: string; value: Dict; sensitive: boolean; project_id: string | null; user_id: string | null; source: string; uses: number; updated_at: string }

/** The first few simple values, so that most entries need not be opened. */
function brief(value: Dict): string {
  const simple = Object.entries(value).filter(([, v]) => v !== null && v !== '' && typeof v !== 'object').slice(0, 3).map(([k, v]) => `${sentence(k)}: ${String(v).slice(0, 60)}`)
  return simple.length ? simple.join(', ') : Object.keys(value).map(sentence).join(', ')
}

export function Memory() {
  const [kind, setKind] = useState('')
  const [project, setProject] = useState('')
  const [text, setText] = useState('')
  const [editing, setEditing] = useState<Item | null>(null)
  const all = useApi<Item[]>('/memory')
  const projects = useApi<string[]>('/projects')
  const can = useCan()
  const kinds = [...new Map((all.data ?? []).map((m) => [m.kind, m.kind_label])).entries()]
  const forget = useAction((id: string) => api.del(`/memory/${id}`), { refresh: ['/memory'], done: 'Forgotten' })
  return (
    <Page title="Memory" about="What automations have learned from approved work. It stays inside your organisation and, unless marked otherwise, inside one project.">
      <Panel flush title={
        <div className="row">
          <select className="input" style={{ width: 'auto' }} aria-label="Kind" value={kind} onChange={(e) => setKind(e.target.value)}><option value="">All kinds</option>{kinds.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>
          <select className="input" style={{ width: 'auto' }} aria-label="Project" value={project} onChange={(e) => setProject(e.target.value)}><option value="">All projects</option>{projects.data?.map((p) => <option key={p}>{p}</option>)}</select>
          <input className="input" style={{ width: 220 }} type="search" placeholder="Find" aria-label="Find" value={text} onChange={(e) => setText(e.target.value)} />
        </div>
      }>
        <Loaded query={all}>{(rows) => {
          const shown = rows.filter((m) => (!kind || m.kind === kind) && (!project || m.project_id === project) && `${m.key} ${JSON.stringify(m.value)}`.toLowerCase().includes(text.toLowerCase()))
          return shown.length === 0 ? <Empty>{rows.length ? 'Nothing matches.' : 'Nothing has been remembered yet. Approved field mappings, layouts and results of finished runs appear here.'}</Empty> : (
            <div className="scroll"><table>
              <thead><tr><th>What</th><th>Kept</th><th>Applies to</th><th>From</th><th className="right">Used</th><th /></tr></thead>
              <tbody>{shown.slice(0, 300).map((m) => (
                <tr key={m.id}>
                  <td className="wrap-any"><strong style={{ fontWeight: 560 }}>{m.key}</strong><div className="small muted">{m.kind_label}{m.sensitive && ', sensitive'}</div></td>
                  <td style={{ minWidth: 260 }}><details><summary className="small muted wrap-any">{brief(m.value)}</summary><div style={{ marginTop: 8 }}><Value value={m.value} /></div></details></td>
                  <td>{m.user_id ? 'One person' : m.project_id ? `Project ${m.project_id}` : 'Whole organisation'}</td>
                  <td className="small wrap-any">{m.source}<div className="muted">{when(m.updated_at)}</div></td><td className="right num">{m.uses}</td>
                  <td className="right" style={{ whiteSpace: 'nowrap' }}>{can('automation:edit') && <><Button small look="quiet" icon={<Pencil size={14} />} aria-label={`Correct ${m.key}`} onClick={() => setEditing(m)} /><ConfirmButton small look="quiet" icon={<Trash2 size={14} />} aria-label={`Forget ${m.key}`} question={`Forget “${m.key}”? Automations will no longer use it.`} onConfirm={() => forget.mutate(m.id)} /></>}</td>
                </tr>
              ))}</tbody>
            </table></div>
          )
        }}</Loaded>
      </Panel>
      {editing && <Correct item={editing} onClose={() => setEditing(null)} />}
    </Page>
  )
}

function Correct({ item, onClose }: { item: Item; onClose: () => void }) {
  const [value, setValue] = useState<unknown>(item.value)
  const save = useAction(() => api.patch(`/memory/${item.id}`, { value }), { refresh: ['/memory'], done: 'Corrected', then: onClose })
  return (
    <Dialog wide title={`Correct “${item.key}”`} onClose={onClose}>
      <Note>The corrected value is used from the next run on.</Note>
      <JsonInput value={value} onChange={setValue} rows={14} />
      <footer><Button onClick={onClose}>Cancel</Button><Button look="primary" busy={save.isPending} disabled={!value || typeof value !== 'object' || Array.isArray(value)} onClick={() => save.mutate()}>Save</Button></footer>
    </Dialog>
  )
}
