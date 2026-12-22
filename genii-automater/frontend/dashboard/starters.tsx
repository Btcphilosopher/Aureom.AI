import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { api, useApi } from '../components/api'
import type { Dict, ExecutionDetail, NodeType, Template } from '../components/types'
import { Button, Dialog, LevelMark, Loaded, Panel, useAction, useCan } from '../components/ui'
import { InputFields, ready } from './inputs'

function Start({ template, onClose }: { template: Template; onClose: () => void }) {
  const [values, setValues] = useState<Dict>({})
  const [test, setTest] = useState(false)
  const go = useNavigate()
  const run = useAction(() => api.post<ExecutionDetail>('/workflows/execute', { definition: template.definition, inputs: values, test_mode: test }), { refresh: ['/executions', '/automations', '/overview'], then: (r) => go(`/runs/${r.id}`) })
  return (
    <Dialog title={template.name} onClose={onClose}>
      <p>{template.description}</p>
      <InputFields specs={template.definition.inputs} value={values} onChange={setValues} />
      <label className="check"><input type="checkbox" checked={test} onChange={(e) => setTest(e.target.checked)} /><span>Test run: nothing outside its output folder is changed</span></label>
      <footer>
        <Button onClick={() => go('/builder', { state: { definition: template.definition, inputs: values } })}>Change the steps first</Button>
        <Button look="primary" busy={run.isPending} disabled={!ready(template.definition.inputs, values)} onClick={() => run.mutate()}>{test ? 'Test' : 'Run'}</Button>
      </footer>
    </Dialog>
  )
}

/** Ready-made work of one engine: choose the files and it runs like any other automation. */
export function Starters({ title, ids }: { title: string; ids: string[] }) {
  const query = useApi<Template[]>('/workflows/templates', { staleTime: Infinity })
  const [chosen, setChosen] = useState<Template | null>(null)
  const can = useCan()
  return (
    <Panel title={title} flush>
      <Loaded query={query}>{(all) => (
        <div className="list">{ids.map((id) => all.find((t) => t.id === id)).filter((t) => t !== undefined).map((t) => (
          <li key={t.id}><span className="grow"><strong style={{ fontWeight: 580 }}>{t.name}</strong><br /><span className="muted">{t.description}</span></span>{can('automation:edit') && <Button small onClick={() => setChosen(t)}>Start</Button>}</li>
        ))}</div>
      )}</Loaded>
      {chosen && <Start template={chosen} onClose={() => setChosen(null)} />}
    </Panel>
  )
}

/** What an engine can do inside a workflow, with the level each block needs. */
export function Blocks({ categories }: { categories: string[] }) {
  const query = useApi<NodeType[]>('/workflows/nodes', { staleTime: Infinity })
  return (
    <Panel title="Blocks for your own workflows" flush actions={<Link to="/builder">Workflow builder</Link>}>
      <Loaded query={query}>{(all) => (
        <div className="scroll"><table><tbody>{all.filter((n) => categories.includes(n.category)).map((n) => (
          <tr key={n.type}><td><strong style={{ fontWeight: 560 }}>{n.title}</strong><div className="muted small">{n.description}</div></td><td><LevelMark level={n.level} /></td></tr>
        ))}</tbody></table></div>
      )}</Loaded>
    </Panel>
  )
}
