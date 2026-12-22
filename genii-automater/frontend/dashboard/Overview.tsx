import { Link, useNavigate } from 'react-router-dom'
import { api, timezone, useApi } from '../components/api'
import { DailyRuns } from '../components/chart'
import { count, duration, number, when } from '../components/format'
import type { Approval, Automation, Execution, Plan } from '../components/types'
import { Empty, LevelMark, Loaded, Page, Panel, State, useAction, useCan, useMe } from '../components/ui'
import { Instruction } from './Planning'

interface Figures {
  days: number; active_automations: number; plans_to_review: number; running: number; paused: number; completed: number; failed: number; rejected: number
  pending_approvals: number; awaiting_input: number; average_seconds: number | null; minutes_saved: number; minutes_saved_runs: number
  documents: number; forms: number; connectors: { name: string; kind: string; status: string }[]
  upcoming: { id: string; name: string; at: string }[]; daily: { date: string; completed: number; failed: number }[]
}

const Figure = ({ name, value, unit, to }: { name: string; value: string; unit?: string; to: string }) => (
  <Link to={to}><div className="name">{name}</div><div className="value num">{value}{unit && <small> {unit}</small>}</div></Link>
)

export function Overview() {
  const { data: me } = useMe()
  const can = useCan()
  const go = useNavigate()
  const figures = useApi<Figures>('/overview?days=30')
  const waiting = useApi<Approval[]>('/approvals')
  const runs = useApi<Execution[]>('/executions?limit=8')
  const plans = useApi<Automation[]>('/automations')
  const toReview = plans.data?.filter((a) => !a.plan_approved) ?? []
  const ask = useAction((v: { instruction: string; files: string[] }) => api.post<Plan>('/plan', { ...v, timezone }), { then: (plan) => go('/new', { state: { plan } }) })
  return (
    <Page title={`Hello, ${me?.name.split(' ')[0]}`}>
      {can('automation:edit') && <Instruction busy={ask.isPending} onPlan={(instruction, files) => ask.mutate({ instruction, files })} />}
      <Loaded query={figures}>
        {(f) => {
          const saved = f.minutes_saved >= 90 ? [number(Math.round(f.minutes_saved / 60)), 'hours'] : [number(Math.round(f.minutes_saved)), 'min']
          return (
            <>
              <div className="figures">
                <Figure name="Active automations" value={number(f.active_automations)} to="/automations" />
                <Figure name="Approvals waiting" value={number(f.pending_approvals)} to="/approvals" />
                <Figure name="Waiting for your input" value={number(f.awaiting_input)} to="/approvals" />
                <Figure name="Running now" value={number(f.running)} to="/runs" />
                <Figure name="Completed, 30 days" value={number(f.completed)} to="/runs?state=completed" />
                <Figure name="Failed, 30 days" value={number(f.failed)} to="/runs?state=failed" />
                <Figure name="Average working time" value={f.average_seconds == null ? 'none yet' : duration(f.average_seconds)} to="/runs" />
                <Figure name="Estimated time saved" value={saved[0]!} unit={saved[1]} to="/automations" />
                <Figure name="Documents read" value={number(f.documents)} to="/documents" />
                <Figure name="Forms completed" value={number(f.forms)} to="/forms" />
              </div>
              <div className="columns">
                <div className="stack">
                  {(waiting.data?.length ?? 0) + toReview.length > 0 && (
                    <Panel title="Waiting for a decision" flush attention>
                      <div className="list">
                        {waiting.data?.map((a) => (
                          <Link key={a.id} to={`/approvals/${a.id}`}><span className="grow"><strong style={{ fontWeight: 580 }}>{a.title}</strong><br /><span className="small muted">{a.automation}, {when(a.created_at)}</span></span>{a.kind === 'approval' ? <LevelMark level={a.level} /> : <State value="waiting_input" />}</Link>
                        ))}
                        {toReview.map((a) => <Link key={a.id} to={`/automations/${a.id}`}><span className="grow"><strong style={{ fontWeight: 580 }}>{a.name}</strong><br /><span className="small muted">A plan to approve, edit or reject</span></span></Link>)}
                      </div>
                    </Panel>
                  )}
                  <Panel title="Recent activity" flush actions={<Link to="/runs">All runs</Link>}>
                    <Loaded query={runs}>
                      {(rows) => rows.length === 0 ? <Empty>Nothing has run yet. Describe a piece of work above, or start from a template in the workflow builder.</Empty> : (
                        <div className="list">{rows.map((r) => <Link key={r.id} to={`/runs/${r.id}`}><span className="grow">{r.automation}{r.test_mode && <span className="muted"> (test)</span>}<br /><span className="small muted">{when(r.created_at)}{r.active_seconds ? `, ${duration(r.active_seconds)} of work` : ''}</span></span><State value={r.state} /></Link>)}</div>
                      )}
                    </Loaded>
                  </Panel>
                </div>
                <div className="stack">
                  <Panel title="Runs in the last 30 days"><DailyRuns days={f.daily} /></Panel>
                  <Panel title="Next" flush>
                    {f.upcoming.length === 0 ? <Empty>No automation is scheduled.</Empty> : <div className="list">{f.upcoming.map((u) => <Link key={u.id} to={`/automations/${u.id}`}><span className="grow">{u.name}</span><span className="muted">{when(u.at)}</span></Link>)}</div>}
                  </Panel>
                  <Panel title="Connections" flush actions={<Link to="/integrations">Manage</Link>}>
                    {f.connectors.length === 0 ? <Empty>No application is connected. Files, forms, documents and reports work without one.</Empty> : <div className="list">{f.connectors.map((c) => <Link key={c.name} to="/integrations"><span className="grow">{c.name}</span><State value={c.status} /></Link>)}</div>}
                  </Panel>
                  {f.minutes_saved_runs > 0 && <p className="small muted">Time saved compares {count(f.minutes_saved_runs, 'completed run')} with how long each automation says the work takes by hand.</p>}
                </div>
              </div>
            </>
          )
        }}
      </Loaded>
    </Page>
  )
}
