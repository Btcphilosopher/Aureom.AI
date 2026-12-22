import { ChevronDown, ChevronRight, Pause, Play, RotateCcw, Square, Undo2 } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { api, useApi } from '../components/api'
import { duration, sentence, when } from '../components/format'
import type { Check, Dict, Execution, ExecutionDetail, NodeSpec, Step } from '../components/types'
import { Button, ConfirmButton, Empty, Facts, LevelMark, Loaded, Note, Page, Panel, State, Tabs, useAction, useCan } from '../components/ui'
import { Value } from '../components/values'
import { Request } from './Approvals'

const LIVE = ['pending', 'running', 'waiting_approval', 'waiting_input']
const TRIGGER: Record<string, string> = { manual: 'Started by hand', schedule: 'Schedule', folder: 'New file', email: 'New message', webhook: 'Webhook' }

export function Executions() {
  const [params, set] = useSearchParams()
  const state = params.get('state') ?? ''
  const [limit, setLimit] = useState(50)
  const go = useNavigate()
  const query = useApi<Execution[]>(`/executions?limit=${limit}${state ? `&state=${state}` : ''}`)
  return (
    <Page title="Execution History" about="Every run with its inputs, steps, decisions and results.">
      <Panel flush title={<select className="input" style={{ width: 'auto' }} aria-label="State" value={state} onChange={(e) => set(e.target.value ? { state: e.target.value } : {})}>
        <option value="">All states</option>{['running', 'waiting_approval', 'waiting_input', 'paused', 'completed', 'failed', 'rejected', 'cancelled'].map((s) => <option key={s} value={s}>{sentence(s)}</option>)}
      </select>}>
        <Loaded query={query}>
          {(rows) => rows.length === 0 ? <Empty>No run {state ? 'is in this state' : 'yet'}.</Empty> : (
            <>
              <div className="scroll"><table>
                <thead><tr><th>Automation</th><th>State</th><th>Started</th><th>By</th><th className="right">Work</th><th className="right">Elapsed</th></tr></thead>
                <tbody>{rows.map((r) => (
                  <tr key={r.id} className="link" onClick={() => go(`/runs/${r.id}`)}>
                    <td><Link to={`/runs/${r.id}`} onClick={(e) => e.stopPropagation()}>{r.automation}</Link>{r.test_mode && <span className="muted"> (test)</span>}</td>
                    <td><State value={r.state} /></td><td className="num">{when(r.started_at ?? r.created_at)}</td>
                    <td className="muted">{TRIGGER[r.trigger] ?? sentence(r.trigger)}</td><td className="right num">{duration(r.active_seconds)}</td><td className="right num">{duration(r.elapsed_seconds)}</td>
                  </tr>
                ))}</tbody>
              </table></div>
              {rows.length === limit && <div style={{ padding: 12 }}><Button small onClick={() => setLimit(Math.min(limit + 100, 500))}>Show more</Button></div>}
            </>
          )}
        </Loaded>
      </Panel>
    </Page>
  )
}

/** Seconds since a moment, counting while the run is under way. */
function Elapsed({ since, still }: { since: string; still: boolean }) {
  const [now, tick] = useState(Date.now())
  useEffect(() => { if (!still) return; const t = setInterval(() => tick(Date.now()), 1000); return () => clearInterval(t) }, [still])
  return <span className="num">{duration((now - new Date(since).getTime()) / 1000)}</span>
}

const Checks = ({ checks }: { checks: Check[] }) => (
  <ul className="stack s">{checks.map((c, i) => <li key={i} className="row tight" style={{ alignItems: 'flex-start' }}><State value={c.ok ? 'completed' : 'failed'} bare /><span className="wrap-any">{sentence(c.description)}{!c.ok && c.found !== undefined && <span className="muted"> (found {JSON.stringify(c.found)})</span>}{c.detail && <span className="muted"> {c.detail}</span>}</span></li>)}</ul>
)

function StepRow({ step, child, project }: { step: Step; child: boolean; project: string }) {
  const [open, setOpen] = useState(false)
  const simulated = Boolean((step.output as Dict | null)?.simulated)
  const { warnings, ...output } = (step.output ?? {}) as Dict
  return (
    <li className={`${child ? 'child' : ''} ${step.state === 'running' ? 'now' : ''}`}>
      <span className="state"><State value={step.state} bare /></span>
      <span><button className="name" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? <ChevronDown size={13} /> : <ChevronRight size={13} />} {step.name}</button>
        {step.progress && step.state === 'running' && <span className="muted"> {step.progress}</span>}
        {simulated && <span className="tag" style={{ marginLeft: 8 }}>test, not carried out</span>}
        {step.attempts > 1 && <span className="muted small"> {step.attempts} attempts</span>}
      </span>
      <span className="row tight"><span className="muted small num">{duration(step.duration)}</span><LevelMark level={step.level} bare /></span>
      {step.error && <div className="detail" style={{ color: 'var(--critical-ink)' }}>{sentence(step.error.message)}</div>}
      {!open && Array.isArray(warnings) && warnings.length > 0 && <div className="detail small" style={{ color: 'var(--muted)' }}>{warnings.length === 1 ? String(warnings[0]) : `${warnings.length} things to note`}</div>}
      {open && (
        <div className="detail stack s" style={{ padding: '6px 0 8px' }}>
          <Facts rows={[['Block', <span key="t" className="mono">{step.type}</span>], ['Application', step.application], ['Started', when(step.started_at)]]} />
          {step.verification?.checks && step.verification.checks.length > 0 && <><h3>Checked afterwards</h3><Checks checks={step.verification.checks} /></>}
          {Array.isArray(warnings) && warnings.length > 0 && <><h3>To note</h3>{warnings.map((w, i) => <Note key={i} kind="warning">{String(w)}</Note>)}</>}
          {step.params && Object.keys(step.params).length > 0 && <details><summary><h3 style={{ display: 'inline' }}>Input</h3></summary><div className="paper" style={{ marginTop: 6 }}><Value value={step.params} project={project} /></div></details>}
          {Object.keys(output).length > 0 && <details open><summary><h3 style={{ display: 'inline' }}>Result</h3></summary><div className="paper" style={{ marginTop: 6 }}><Value value={output} project={project} /></div></details>}
        </div>
      )}
    </li>
  )
}

/** What the run's browser shows now. The picture is fetched again as long as the run is working. */
function LiveBrowser({ id }: { id: string }) {
  const sessions = useApi<{ execution_id: string; url: string }[]>('/browser/sessions', { refetchInterval: 3000 })
  const [n, tick] = useState(0)
  const session = sessions.data?.find((s) => s.execution_id === id)
  useEffect(() => { if (!session) return; const t = setInterval(() => tick((x) => x + 1), 1500); return () => clearInterval(t) }, [session])
  if (!session) return null
  return (
    <Panel title="Browser" actions={<span className="mono small muted wrap-any">{session.url}</span>}>
      <img src={`/api/v1/executions/${id}/view?n=${n}`} alt="What the automation's browser shows" style={{ width: '100%', display: 'block', border: '1px solid var(--line)' }} />
    </Panel>
  )
}

function inOrder(nodes: NodeSpec[]): NodeSpec[] { return nodes.flatMap((n) => [n, ...(n.body ? inOrder(n.body.nodes) : [])]) }

export function ExecutionPage() {
  const { id = '' } = useParams()
  const [tab, setTab] = useState<'steps' | 'details' | 'audit'>('steps')
  const can = useCan()
  const query = useApi<ExecutionDetail>(`/executions/${id}`, { refetchInterval: (q) => (q.state.data && ['pending', 'running'].includes(q.state.data.state) ? 4000 : false) })
  const audit = useApi<{ seq: number; at: string; actor: string; action: string; step_key: string | null; level: number | null; detail: Dict }[]>(`/executions/${id}/audit`, { enabled: tab === 'audit' })
  const fresh = ['/executions', '/approvals', '/overview', '/automations']
  const act = useAction((what: 'pause' | 'resume' | 'cancel') => api.post(`/executions/${id}/${what}`), { refresh: fresh })
  const undo = useAction(() => api.post<{ steps: { step: string; undone: boolean; detail: string }[] }>(`/executions/${id}/rollback`), { refresh: fresh, done: (r) => r.steps.map((s) => `${s.step}: ${s.undone ? 'undone' : s.detail}`).join('. ') || 'There was nothing to undo' })
  return (
    <Loaded query={query}>
      {(x) => {
        const live = LIVE.includes(x.state)
        const doing = x.steps.filter((s) => s.state === 'running')
        const seen = new Set(x.steps.map((s) => s.node_id))
        const later = live ? inOrder(x.definition.nodes).filter((n) => !seen.has(n.id)) : []
        const asks = x.approvals.filter((a) => a.state === 'pending')
        const over = !live && x.state !== 'paused'
        const run = can('automation:run')
        return (
          <Page title={x.automation} about={<><State value={x.state} />{x.test_mode && <> <span className="tag">Test run</span></>}{x.control && <> <span className="muted">{x.control === 'pause' ? 'Pausing after the current step' : 'Stopping'}</span></>}</>}
            actions={run && (
              <>
                {live && <Button icon={<Pause size={15} />} disabled={Boolean(x.control)} busy={act.isPending} onClick={() => act.mutate('pause')}>Pause</Button>}
                {['paused', 'failed'].includes(x.state) && <Button look="primary" icon={x.state === 'failed' ? <RotateCcw size={15} /> : <Play size={15} />} busy={act.isPending} onClick={() => act.mutate('resume')}>{x.state === 'failed' ? 'Try again from the failed step' : 'Resume'}</Button>}
                {!over && <ConfirmButton look="danger" icon={<Square size={14} />} question="Stop this run? Finished steps stay as they are." onConfirm={() => act.mutate('cancel')}>Terminate</ConfirmButton>}
                {over && x.steps.some((s) => s.reversible && s.state === 'completed') && <ConfirmButton icon={<Undo2 size={15} />} question="Undo the steps of this run that can be undone?" onConfirm={() => undo.mutate()}>Undo</ConfirmButton>}
              </>
            )}>
            {x.error && <Note kind="critical">{sentence(x.error.message)}</Note>}
            {asks.map((a) => <Panel key={a.id} attention title={a.title} actions={a.kind === 'approval' && <LevelMark level={a.level} />}><Request request={a} /></Panel>)}
            <div className="columns">
              <div className="stack">
                <Panel flush title={<Tabs value={tab} onChange={setTab} options={[['steps', 'Steps'], ['details', 'Inputs and settings'], ['audit', 'Audit trail']]} />}>
                  {tab === 'steps' && (
                    <ul className="docket">
                      {x.steps.map((s) => <StepRow key={s.key} step={s} child={s.key.includes('[')} project={x.project_id} />)}
                      {later.map((n) => <li key={n.id} className="pending"><span className="state"><State value="pending" bare /></span><span>{n.name || n.type}</span><span /></li>)}
                    </ul>
                  )}
                  {tab === 'details' && <div className="body" style={{ padding: 16 }}><Facts rows={[
                    ['Run', <span key="i" className="mono">{x.id}</span>], ['Version', <Link key="v" to={`/automations/${x.automation_id}`}>{x.version}</Link>], ['Started', TRIGGER[x.trigger] ?? sentence(x.trigger)], ['On behalf of', x.run_as], ['Project', x.project_id],
                    ...Object.entries(x.inputs).map(([k, v]): [string, React.ReactNode] => [x.definition.inputs.find((s) => s.name === k)?.label || sentence(k), <Value key={k} value={v} project={x.project_id} />]),
                  ]} /></div>}
                  {tab === 'audit' && <Loaded query={audit}>{(events) => (
                    <div className="scroll"><table><thead><tr><th>No.</th><th>Time</th><th>Event</th><th>Detail</th></tr></thead>
                      <tbody>{[...events].reverse().map((e) => <tr key={e.seq}><td className="num muted">{e.seq}</td><td className="num" style={{ whiteSpace: 'nowrap' }}>{new Date(e.at).toLocaleTimeString()}</td><td>{sentence(e.action.replace('.', ' '))}{e.step_key && <div className="mono small muted">{e.step_key}</div>}</td><td className="small"><details><summary className="muted">Show</summary><Value value={e.detail} /></details></td></tr>)}</tbody></table></div>
                  )}</Loaded>}
                </Panel>
              </div>
              <div className="stack">
                {live && <Panel title="Now">
                  <Facts rows={[
                    ['Step', doing.length ? doing.map((d) => d.name).join(', ') : x.state === 'pending' ? 'Waiting to start' : asks.length ? 'Waiting for a person' : 'Between steps'],
                    ['Application', [...new Set(doing.map((d) => d.application))].join(', ')], ['Elapsed', x.started_at && <Elapsed since={x.started_at} still />],
                    ['Steps', `${x.steps.filter((s) => s.state === 'completed').length} done, ${later.length + doing.length} to go`],
                  ]} />
                </Panel>}
                {live && <LiveBrowser id={id} />}
                {x.outputs && Object.values(x.outputs).some(Boolean) && <Panel title="Results"><div className="stack">{Object.entries(x.outputs).filter(([, v]) => v !== null && v !== '' && !(Array.isArray(v) && !v.length)).map(([k, v]) => <div key={k} className="stack s"><h3>{sentence(k)}</h3><Value value={v} project={x.project_id} /></div>)}</div></Panel>}
                {x.completion && <Panel title="Completion"><Checks checks={x.completion.checks} /></Panel>}
                {over && <Panel title="Time"><Facts rows={[['Started', when(x.started_at)], ['Finished', when(x.finished_at)], ['Working', duration(x.active_seconds)], ['Elapsed', duration(x.elapsed_seconds)]]} /></Panel>}
              </div>
            </div>
          </Page>
        )
      }}
    </Loaded>
  )
}
