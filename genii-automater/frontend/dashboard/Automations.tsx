import { Archive, Pencil, Play, RotateCcw } from 'lucide-react'
import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { api, useApi } from '../components/api'
import { count, duration, schedule, sentence, when } from '../components/format'
import type { Automation, Dict, Execution, ExecutionDetail, Version } from '../components/types'
import { Button, ConfirmButton, Dialog, Empty, Facts, Loaded, Note, Page, Panel, State, TextField, useAction, useCan } from '../components/ui'
import { Value } from '../components/values'
import { InputFields, ready } from './inputs'
import { PlanView } from './Planning'

const starts = (a: Automation) =>
  a.schedule ? schedule(a.schedule) : a.trigger ? { folder: `When a file arrives in ${a.trigger.config.path ?? 'a folder'}`, email: 'When a message arrives', webhook: 'When its web address is called' }[a.trigger.kind] : 'By hand'

export function Automations() {
  const query = useApi<Automation[]>('/automations')
  const can = useCan()
  const go = useNavigate()
  const [text, setText] = useState('')
  return (
    <Page title="Automations" about="Saved workflows. Each keeps its versions, its runs and its permissions." actions={can('automation:edit') && <Button look="primary" onClick={() => go('/new')}>New automation</Button>}>
      <Loaded query={query}>
        {(rows) => rows.length === 0 ? (
          <Panel><Empty>There are no automations yet. Describe a piece of work in your own words, or build one from a template.<div className="row"><Button look="primary" onClick={() => go('/new')}>Describe the work</Button><Button onClick={() => go('/builder')}>Open the builder</Button></div></Empty></Panel>
        ) : (
          <Panel flush title={<input className="input" style={{ width: 260 }} type="search" placeholder="Find by name" aria-label="Find by name" value={text} onChange={(e) => setText(e.target.value)} />}>
            <div className="scroll"><table>
              <thead><tr><th>Name</th><th>Starts</th><th>Next</th><th>Last run</th><th className="right">Runs</th></tr></thead>
              <tbody>
                {rows.filter((a) => a.name.toLowerCase().includes(text.toLowerCase())).map((a) => (
                  <tr key={a.id} className="link" onClick={() => go(`/automations/${a.id}`)}>
                    <td><Link to={`/automations/${a.id}`} onClick={(e) => e.stopPropagation()} style={{ fontWeight: 560 }}>{a.name}</Link>{!a.plan_approved && <> <span className="tag">Plan to approve</span></>}{!a.enabled && <> <span className="tag">Off</span></>}<div className="small muted">{a.description}</div></td>
                    <td>{starts(a)}</td><td className="num">{a.enabled && a.plan_approved ? when(a.next_run_at) : ''}</td>
                    <td>{a.last_run ? <><State value={a.last_run.state} /><div className="small muted num nowrap">{when(a.last_run.at)}</div></> : <span className="muted">never</span>}</td>
                    <td className="right num">{Object.values(a.runs).reduce((x, y) => x + y, 0)}</td>
                  </tr>
                ))}
              </tbody>
            </table></div>
          </Panel>
        )}
      </Loaded>
    </Page>
  )
}

export function RunDialog({ automation, onClose }: { automation: Automation; onClose: () => void }) {
  const specs = automation.definition?.inputs ?? []
  const [values, setValues] = useState<Dict>(automation.default_inputs)
  const [test, setTest] = useState(false)
  const go = useNavigate()
  const run = useAction(() => api.post<ExecutionDetail>(`/automations/${automation.id}/run`, { inputs: values, test_mode: test }), { refresh: ['/executions', '/automations', '/overview'], then: (r) => go(`/runs/${r.id}`) })
  return (
    <Dialog title={`Run ${automation.name}`} onClose={onClose}>
      <InputFields specs={specs} value={values} onChange={setValues} project={automation.project_id} />
      <label className="check"><input type="checkbox" checked={test} onChange={(e) => setTest(e.target.checked)} /><span>Test run: nothing outside its output folder is changed</span></label>
      <footer><Button onClick={onClose}>Cancel</Button><Button look="primary" busy={run.isPending} disabled={!ready(specs, values)} onClick={() => run.mutate()}>{test ? 'Test' : 'Run'}</Button></footer>
    </Dialog>
  )
}

function Webhook({ id }: { id: string }) {
  const { data, error } = useApi<{ url: string }>(`/automations/${id}/webhook`)
  return data ? <><p className="muted small">Anyone who has this address can start a run. Treat it like a password.</p><input className="input code" readOnly value={data.url} onFocus={(e) => e.target.select()} aria-label="Address" /></> : <p className="muted">{error?.message}</p>
}

export function AutomationPage() {
  const { id = '' } = useParams()
  const query = useApi<Automation>(`/automations/${id}`)
  const runs = useApi<Execution[]>(`/executions?automation_id=${id}&limit=20`)
  const versions = useApi<Version[]>(`/automations/${id}/versions`)
  const [running, setRunning] = useState(false)
  const [refusing, setRefusing] = useState<string | null>(null)
  const can = useCan()
  const go = useNavigate()
  const fresh = ['/automations', '/overview']
  const change = useAction((body: Dict) => api.patch(`/automations/${id}`, body), { refresh: fresh })
  const decide = useAction((ok: boolean) => api.post(`/automations/${id}/plan/${ok ? 'approve' : 'reject'}`, ok ? {} : { reason: refusing ?? '' }), { refresh: fresh, done: 'Recorded', then: (_, ok) => { if (!ok) go('/automations') } })
  const archive = useAction(() => api.del(`/automations/${id}`), { refresh: fresh, done: 'Archived. Its history stays.', then: () => go('/automations') })
  const restore = useAction((v: number) => api.post(`/automations/${id}/versions/${v}/restore`), { refresh: fresh, done: 'Restored as a new version' })
  return (
    <Loaded query={query}>
      {(a) => (
        <Page title={a.name} about={a.description} actions={
          <>
            {can('automation:edit') && <Button icon={<Pencil size={15} />} onClick={() => go(`/builder/${id}`)}>Edit</Button>}
            {can('automation:run') && a.plan_approved && <Button look="primary" icon={<Play size={15} />} onClick={() => setRunning(true)}>Run</Button>}
          </>
        }>
          {!a.plan_approved && a.plan && (
            <Panel attention title="Approve this plan before it can run">
              <PlanView plan={a.plan} />
              {can('automation:run') && <div className="row" style={{ marginTop: 16 }}>
                {refusing === null ? <><Button look="primary" busy={decide.isPending} onClick={() => decide.mutate(true)}>Approve</Button><Button onClick={() => go(`/builder/${id}`)}>Edit</Button><Button look="danger" onClick={() => setRefusing('')}>Reject</Button></>
                  : <><div className="grow"><TextField label="Reason" value={refusing} onChange={setRefusing} autoFocus /></div><Button look="danger" busy={decide.isPending} onClick={() => decide.mutate(false)}>Reject</Button><Button onClick={() => setRefusing(null)}>Back</Button></>}
              </div>}
            </Panel>
          )}
          <div className="columns">
            <div className="stack">
              <Panel title="Runs" flush>
                <Loaded query={runs}>{(rows) => rows.length === 0 ? <Empty>This automation has not run yet.</Empty> : <div className="list">{rows.map((r) => <Link key={r.id} to={`/runs/${r.id}`}><span className="grow num">{when(r.created_at)}{r.test_mode && <span className="muted"> (test)</span>}</span><span className="muted num">{duration(r.active_seconds)}</span><State value={r.state} /></Link>)}</div>}</Loaded>
              </Panel>
              <Panel title="Versions" flush>
                <Loaded query={versions}>{(rows) => <div className="list">{rows.map((v) => <li key={v.version}><span className="num" style={{ fontWeight: 580 }}>{v.version}</span><span className="grow">{sentence(v.note || 'changed')}<br /><span className="small muted">{when(v.created_at)}, {count(v.definition.nodes.length, 'step')}</span></span>{v.version === a.version ? <span className="tag">Current</span> : can('automation:edit') && <Button small icon={<RotateCcw size={13} />} onClick={() => restore.mutate(v.version)}>Restore</Button>}</li>)}</div>}</Loaded>
              </Panel>
            </div>
            <div className="stack">
              <Panel title="About">
                <Facts rows={[
                  ['Starts', starts(a)], ['Next run', a.enabled && a.plan_approved ? when(a.next_run_at) : null], ['Asked for', a.instruction && `“${a.instruction}”`], ['Takes by hand', a.manual_minutes ? `${a.manual_minutes} minutes` : null], ['Project', a.project_id],
                  ['Id', <span key="i" className="mono">{a.id}</span>],
                  ...Object.entries(a.default_inputs).map(([k, v]): [string, React.ReactNode] => [a.definition?.inputs.find((s) => s.name === k)?.label || sentence(k), <Value key={k} value={v} project={a.project_id} />]),
                ]} />
              </Panel>
              {a.trigger?.kind === 'webhook' && can('automation:edit') && <Panel title="Web address"><div className="stack s"><Webhook id={id} /></div></Panel>}
              {can('automation:edit') && <Panel title="Manage"><div className="stack">
                <label className="check"><input type="checkbox" checked={a.enabled} onChange={(e) => change.mutate({ enabled: e.target.checked })} /><span>Switched on{(a.schedule || a.trigger) && <span className="muted">. When off, it does not start by itself.</span>}</span></label>
                <div><ConfirmButton look="danger" small icon={<Archive size={14} />} question={`Archive ${a.name}? It can no longer run. Its history stays.`} onConfirm={() => archive.mutate()}>Archive</ConfirmButton></div>
              </div></Panel>}
              {!a.enabled && <Note>This automation is switched off.</Note>}
            </div>
          </div>
          {running && <RunDialog automation={a} onClose={() => setRunning(false)} />}
        </Page>
      )}
    </Loaded>
  )
}
