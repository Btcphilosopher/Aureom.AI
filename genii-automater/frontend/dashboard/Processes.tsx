import { Upload } from 'lucide-react'
import { useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { api, timezone, useApi } from '../components/api'
import { Bars } from '../components/chart'
import { count, duration, percent, sentence, when } from '../components/format'
import type { Automation } from '../components/types'
import { Button, ConfirmButton, Dialog, Empty, Field, Loaded, Loading, Note, Page, Panel, State, TextField, useAction, useCan, useMe } from '../components/ui'

interface Activity { activity: string; application: string; times: number; median_seconds: number; p90_seconds: number; share: number }
interface Recommendation { id: string; kind: string; title: string; reason: string; instruction?: string; automation_id?: string; steps?: string[]; hours_saved_per_month: number; evidence: number; assumption?: string; confidence?: string }
interface Analysis {
  days: number; cases: { runs: number; observed: number }; enough_data: boolean
  patterns: { steps: string[]; applications: string[]; cases: number; share: number; median_seconds: number; per_month: number; document_types: string[] }[]
  documents: { type: string; cases: number; per_month: number }[]; data_entry: { between: string[]; times: number; cases: number }[]
  observed_steps: Activity[]; run_steps: Activity[]; bottlenecks: { kind: string; text: string }[]; recommendations: Recommendation[]
  rework: { activity: string; cases: number; share: number; extra_seconds: number }[]
}
interface Consent { id: string; user_id: string; person: string; purpose: string; applications: string[]; granted_at: string; expires_at: string | null; state: string; events: number }

export function Processes() {
  const history = useApi<Analysis>('/process?days=180')
  const [log, setLog] = useState<{ name: string; result: Analysis } | null>(null)
  const input = useRef<HTMLInputElement>(null)
  const can = useCan()
  const read = useAction(async (f: File) => {
    const body = new FormData()
    body.append('file', f)
    return { name: f.name, result: await api.post<Analysis>('/process/log', body) }
  }, { then: setLog })
  return (
    <Page title="Process Intelligence" about="Finds repeated work, delays and things worth automating in histories you have approved. Nobody is observed without their own, visible agreement." actions={can('automation:edit') && (
      <>
        <input ref={input} type="file" accept=".csv" hidden onChange={(e) => { if (e.target.files?.[0]) read.mutate(e.target.files[0]); e.target.value = '' }} />
        <Button icon={<Upload size={15} />} busy={read.isPending} onClick={() => input.current?.click()}>Analyse a task history</Button>
      </>
    )}>
      {read.isPending && <Loading />}
      {log ? (
        <>
          <Note>Showing {log.name}, {count(log.result.cases.observed, 'case')}. The file itself is not stored. <Button small look="quiet" onClick={() => setLog(null)}>Back to this installation's history</Button></Note>
          <Results a={log.result} given />
        </>
      ) : <Loaded query={history}>{(a) => <Results a={a} />}</Loaded>}
      <Observation />
    </Page>
  )
}

function Results({ a, given }: { a: Analysis; given?: boolean }) {
  const can = useCan()
  const go = useNavigate()
  const accept = useAction((r: Recommendation) => api.post<Automation>(`/process/recommendations/${r.id}/accept`, { timezone }), { refresh: ['/process', '/automations'], then: (x) => go(`/automations/${x.id}`) })
  const dismiss = useAction((r: Recommendation) => api.post(`/process/recommendations/${r.id}/dismiss`), { refresh: ['/process'] })
  const steps = a.observed_steps.length ? a.observed_steps : a.run_steps
  return (
    <>
      {!a.enough_data && <Note>There is not enough history yet to say anything reliable. This page fills once a kind of work has been done three times. You can also hand over a task history as a CSV file with the columns case, activity, application, start and end.</Note>}
      <Panel title="Worth doing" flush>
        {a.recommendations.length === 0 ? <Empty>No suggestions at the moment.</Empty> : (
          <div className="list">{a.recommendations.map((r) => (
            <li key={r.id} style={{ flexWrap: 'wrap' }}>
              <div className="grow" style={{ minWidth: 260 }}>
                <strong style={{ fontWeight: 580 }}>{r.title}</strong>{r.hours_saved_per_month > 0 && <span> saves about {r.hours_saved_per_month} hours a month</span>}
                <p className="muted">{r.reason} {r.assumption}</p>
                {r.steps && <p className="small">{r.steps.join(' → ')}</p>}
              </div>
              {can('automation:edit') && <div className="row">
                {r.kind === 'automate' ? <Button small look="primary" busy={accept.isPending} onClick={() => (given ? go('/new', { state: { instruction: r.instruction } }) : accept.mutate(r))}>Review the workflow</Button>
                  : ['schedule', 'remove_step'].includes(r.kind) ? <Button small look="primary" busy={accept.isPending} onClick={() => accept.mutate(r)}>{r.kind === 'schedule' ? 'Schedule it' : 'Remove the step'}</Button>
                  : r.automation_id && <Link to={`/automations/${r.automation_id}`}>Open</Link>}
                {!given && <Button small look="quiet" onClick={() => dismiss.mutate(r)}>Not useful</Button>}
              </div>}
            </li>
          ))}</div>
        )}
      </Panel>
      <div className="columns even">
        {a.patterns.length > 0 && <Panel title="Repeated work" flush><div className="list">{a.patterns.slice(0, 6).map((p, i) => <li key={i}><div><strong style={{ fontWeight: 560 }}>{p.steps.join(' → ')}</strong><p className="muted small">{count(p.cases, 'case')} ({percent(p.share)}), about {p.per_month} a month, {duration(p.median_seconds)} each, in {p.applications.join(', ')}</p></div></li>)}</div></Panel>}
        {steps.length > 0 && <Panel title={a.observed_steps.length ? 'Typical time per activity' : 'Typical time per step of your runs'}><Bars rows={steps.slice(0, 8).map((s) => ({ name: s.activity, value: s.median_seconds, text: duration(s.median_seconds), note: s.application }))} /></Panel>}
        {a.bottlenecks.length > 0 && <Panel title="What holds work up"><ul className="stack s">{a.bottlenecks.map((b, i) => <li key={i}>{b.text}</li>)}</ul></Panel>}
        {a.data_entry.length > 0 && <Panel title="Data moved by hand"><ul className="stack s">{a.data_entry.map((d) => <li key={d.between.join()}>{d.between.join(' and ')}: back and forth {d.times} times in {count(d.cases, 'case')}</li>)}</ul></Panel>}
        {a.documents.length > 0 && <Panel title="Documents handled"><Bars rows={a.documents.map((d) => ({ name: sentence(d.type), value: d.cases, text: String(d.cases), note: `about ${d.per_month} a month` }))} /></Panel>}
      </div>
    </>
  )
}

function Observation() {
  const query = useApi<Consent[]>('/process/consents')
  const { data: me } = useMe()
  const [asking, setAsking] = useState(false)
  const stop = useAction((id: string) => api.del<{ events_deleted: number }>(`/process/consents/${id}`), { refresh: ['/process'], done: (r) => `Ended. ${count(r.events_deleted, 'recorded activity', 'recorded activities')} deleted.` })
  return (
    <Panel title="Who is being observed" flush actions={<Button small onClick={() => setAsking(true)}>Share my own activity</Button>}>
      <Loaded query={query}>{(rows) => rows.length === 0 ? <Empty>Nobody. Only you can agree to share your activity, for named applications and a limited time. Everyone in the organisation can see it here, and you can end it at any time.</Empty> : (
        <div className="scroll"><table><thead><tr><th>Person</th><th>Purpose</th><th>Applications</th><th>Until</th><th className="right">Recorded</th><th>State</th><th /></tr></thead>
          <tbody>{rows.map((c) => <tr key={c.id}><td>{c.person}</td><td>{c.purpose}</td><td>{c.applications.join(', ')}</td><td className="num">{when(c.expires_at)}</td><td className="right num">{c.events}</td><td>{c.state === 'active' ? <State value="running" /> : sentence(c.state)}</td><td className="right">{c.state === 'active' && c.user_id === me?.user_id && <ConfirmButton small look="danger" question="End this and delete what was recorded?" onConfirm={() => stop.mutate(c.id)}>End</ConfirmButton>}</td></tr>)}</tbody></table></div>
      )}</Loaded>
      {asking && <Agree onClose={() => setAsking(false)} />}
    </Panel>
  )
}

function Agree({ onClose }: { onClose: () => void }) {
  const [purpose, setPurpose] = useState('')
  const [apps, setApps] = useState('')
  const [days, setDays] = useState('30')
  const list = apps.split('\n').map((x) => x.trim()).filter(Boolean)
  const agree = useAction(() => api.post('/process/consents', { purpose, applications: list, days: Number(days) }), { refresh: ['/process'], done: 'Recorded', then: onClose })
  return (
    <Dialog title="Share my own activity" onClose={onClose}>
      <p>Only the activity, application, kind of document and times are kept. Contents, keystrokes and screenshots are not. Everyone in {'your organisation'} can see that you agreed to this.</p>
      <TextField label="What is it for?" value={purpose} onChange={setPurpose} placeholder="Find out what slows down supplier onboarding" autoFocus />
      <Field label="Applications" hint="One on each line. Nothing else is recorded.">{(id) => <textarea id={id} className="input" rows={3} value={apps} onChange={(e) => setApps(e.target.value)} />}</Field>
      <TextField label="For how many days" type="number" min={1} max={180} value={days} onChange={setDays} />
      <footer><Button onClick={onClose}>Cancel</Button><Button look="primary" busy={agree.isPending} disabled={purpose.length < 5 || !list.length} onClick={() => agree.mutate()}>I agree</Button></footer>
    </Dialog>
  )
}
