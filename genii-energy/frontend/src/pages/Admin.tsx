import { useMutation, useQuery } from '@tanstack/react-query'
import { Download, KeyRound, ShieldCheck, UserPlus } from 'lucide-react'
import { useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { api, client, useRuns } from '../lib/api'
import { count, ago, localTime, words } from '../lib/format'
import type { Agent } from '../lib/types'
import { ResultOf } from '../parts/Result'
import { Badge, Button, Dialog, Empty, Failed, Field, Loading, Note, Panel, Tabs, useComplain, useSay } from '../parts/ui'
import { useCatalogue, useMay, useMe, useStart } from '../state'
import { MfaSetup, PasswordForm } from './SignIn'
import { pathOf } from '../nav'

type Tab = 'system' | 'account' | 'people' | 'audit'
export function AdminPage() {
  const people = useMay('manage_users')
  const audit = useMay('read_audit')
  const [params, setParams] = useSearchParams()
  const tab = (params.get('tab') as Tab | null) ?? 'system'
  const setTab = (t: Tab) => setParams(t === 'system' ? {} : { tab: t }, { replace: true })
  return (
    <>
      <header className="page-head"><div><h1>Administration</h1><p>Installation, people and the record of what happened</p></div><Tabs label="Administration" value={tab} onChange={setTab} options={[{ value: 'system', label: 'System and engines' }, { value: 'account', label: 'My sign-in' }, ...(people ? [{ value: 'people' as const, label: 'People' }] : []), ...(audit ? [{ value: 'audit' as const, label: 'Audit record' }] : [])]} /></header>
      {{ system: <System run={params.get('run')} />, account: <Account />, people: <People />, audit: <Audit /> }[tab]}
    </>
  )
}

interface Status { version: string; environment: string; database: string; redis: boolean; jobs_today: Record<string, number>; oldest_waiting_seconds: number | null; language_model: string | null; note: string }
function System({ run }: { run: string | null }) {
  const q = useQuery({ queryKey: ['system'], queryFn: () => api<Status>('/system') })
  const agents = useQuery({ queryKey: ['agents'], queryFn: () => api<Agent[]>('/agents'), staleTime: Infinity })
  const last = useRuns({ study: 'system.benchmarks', limit: 1 })
  const may = useMay('run_study')
  const start = useStart()
  const go = useNavigate()
  if (!q.data) return <Loading />
  const s = q.data
  const bench = run ?? last.data?.[0]?.id
  return (
    <>
      <Note>{s.note}</Note>
        <Panel title="Installation"><dl className="pairs"><div><dt>Version</dt><dd>{s.version}</dd></div><div><dt>Environment</dt><dd>{words(s.environment)}</dd></div><div><dt>Database</dt><dd>{s.database}</dd></div><div><dt>Announcements</dt><dd>{s.redis ? 'Redis' : 'Database'}</dd></div><div><dt>Language layer</dt><dd>{s.language_model ? `Claude (${s.language_model}), rules as fallback` : 'Rules, without a language model'}</dd></div><div><dt>Work in the last day</dt><dd>{Object.entries(s.jobs_today).map(([k, v]) => `${v} ${k}`).join(', ') || 'none'}</dd></div>{s.oldest_waiting_seconds !== null && s.oldest_waiting_seconds > 30 && <div><dt>Longest wait</dt><dd>{s.oldest_waiting_seconds} s. Start another worker</dd></div>}</dl><p><a href="/api/docs" target="_blank" rel="noreferrer">API documentation</a></p></Panel>
        <Panel title="Agents" className="agents">{agents.data?.map((a) => <details key={a.key} className="fold"><summary>{a.title}<span className="count">{a.studies.length}</span></summary><div><p>{a.mission}.</p>{a.studies.map((x) => <button key={x} type="button" className="link" onClick={() => void go(`${pathOf(x)}?study=${x}`)}>{words(x.split('.')[1])}</button>)}</div></details>)}</Panel>
      <Panel title="Engine validation" side={may && <Button icon={<ShieldCheck size={15} />} busy={start.isPending} onClick={() => start.mutate({ study: 'system.benchmarks' })}>Run the benchmarks</Button>}><p className="muted">Compares the engines of this installation with published cases, closed-form solutions and a second solver.</p></Panel>
      {bench && <ResultOf id={bench} />}
    </>
  )
}

function Account() {
  const me = useMe()
  const say = useSay()
  const refresh = () => client.invalidateQueries({ queryKey: ['me'] })
  const complain = useComplain()
  const change = useMutation({ mutationFn: (id: string) => api('/auth/organisation', { body: { organisation_id: id } }), onError: complain, onSuccess: () => { client.clear(); location.assign('/') } })
  return (
    <div className="split">
      <Panel title="Two-step sign-in">{me.user.mfa ? <Note tone="good">On. A code from your authenticator is asked at every sign-in.</Note> : <><p>Protect your account with a code from an authenticator app.</p><MfaSetup onDone={() => { void refresh(); say('Two-step sign-in is on', 'good') }} /></>}</Panel>
      <Panel title="Password"><PasswordForm onDone={() => say('Password changed. Other sessions were signed out', 'good')} /></Panel>
      {me.organisations.length > 1 && <Panel title="Organisation"><Field label="Work in"><select value={me.organisation.id} onChange={(e) => change.mutate(e.target.value)}>{me.organisations.map((o) => <option key={o.id} value={o.id}>{o.name}, {o.role}</option>)}</select></Field></Panel>}
    </div>
  )
}

interface Member { id: string; name: string; email: string; role: string; mfa: boolean; active: boolean; must_change_password: boolean; since: string; temporary_password?: string | null }
function People() {
  const me = useMe()
  const complain = useComplain()
  const roles = useCatalogue().data?.roles ?? []
  const q = useQuery({ queryKey: ['members'], queryFn: () => api<Member[]>('/members') })
  const [adding, setAdding] = useState(false)
  const [secret, setSecret] = useState<Member | null>(null)
  const [removing, setRemoving] = useState<Member | null>(null)
  const done = { onError: complain, onSuccess: (m: unknown) => { void client.invalidateQueries({ queryKey: ['members'] }); if ((m as Member)?.temporary_password) setSecret(m as Member) } }
  const change = useMutation({ mutationFn: ({ id, ...body }: { id: string; role?: string; reset_password?: boolean; reset_mfa?: boolean }) => api<Member>(`/members/${id}`, { method: 'PATCH', body }), ...done })
  const drop = useMutation({ mutationFn: (id: string) => api(`/members/${id}`, { method: 'DELETE' }), ...done })
  const org = useMutation({ mutationFn: (body: object) => api('/organisation', { method: 'PATCH', body }), onError: complain, onSuccess: () => client.invalidateQueries({ queryKey: ['me'] }) })
  if (!q.data) return <Loading />
  return (
    <>
      <Panel title={me.organisation.name}>
        <div className="field toggle"><label><input type="checkbox" checked={me.organisation.require_mfa} onChange={(e) => org.mutate({ require_mfa: e.target.checked })} />Everybody needs two-step sign-in</label></div>
        <div className="field toggle"><label><input type="checkbox" checked={me.organisation.require_second_person} onChange={(e) => org.mutate({ require_second_person: e.target.checked })} />A review needs somebody other than the author of the version</label></div>
      </Panel>
      <Panel title={count(q.data.length, 'person', 'people')} side={<Button kind="primary" icon={<UserPlus size={15} />} onClick={() => setAdding(true)}>Add a person</Button>} flush>
        <div className="scroll"><table className="grid"><thead><tr><th>Name</th><th>E-mail</th><th>Role</th><th>Two-step</th><th>Since</th><th /></tr></thead><tbody>{q.data.map((m) => <tr key={m.id}><td>{m.name}{m.must_change_password && <small> has a one-time password</small>}</td><td>{m.email}</td><td><select aria-label={`Role of ${m.name}`} value={m.role} onChange={(e) => change.mutate({ id: m.id, role: e.target.value })}>{roles.map((r) => <option key={r} value={r}>{words(r)}</option>)}</select></td><td>{m.mfa ? <Badge tone="good">On</Badge> : <Badge>Off</Badge>}</td><td>{localTime(m.since)}</td><td className="row-actions">{m.id !== me.user.id && <><Button kind="quiet" icon={<KeyRound size={13} />} onClick={() => change.mutate({ id: m.id, reset_password: true })}>New password</Button>{m.mfa && <Button kind="quiet" onClick={() => change.mutate({ id: m.id, reset_mfa: true })}>Reset two-step</Button>}<Button kind="quiet" onClick={() => setRemoving(m)}>Remove</Button></>}</td></tr>)}</tbody></table></div>
      </Panel>
      {adding && <AddPerson roles={roles} onClose={() => setAdding(false)} onDone={(m) => { setAdding(false); done.onSuccess(m) }} />}
      {secret && <Dialog title={`One-time password for ${secret.name}`} onClose={() => setSecret(null)}><p>Hand it over yourself. It works once and is not shown again.</p><p className="secret mono">{secret.temporary_password}</p></Dialog>}
      {removing && <Dialog title={`Remove ${removing.name}?`} onClose={() => setRemoving(null)} foot={<><Button onClick={() => setRemoving(null)}>Keep</Button><Button kind="danger" onClick={() => { drop.mutate(removing.id); setRemoving(null) }}>Remove</Button></>}><p>They lose access at once. Their models, runs and audit records stay.</p></Dialog>}
    </>
  )
}

function AddPerson({ roles, onClose, onDone }: { roles: string[]; onClose: () => void; onDone: (m: Member) => void }) {
  const [f, set] = useState({ name: '', email: '', role: 'engineer' })
  const go = useMutation({ mutationFn: () => api<Member>('/members', { body: f }), onSuccess: onDone })
  const about: Record<string, string> = { viewer: 'Reads models and results', engineer: 'Also builds models, runs studies, imports data', reviewer: 'Also signs reviews', admin: 'Also manages people, sources and security' }
  return <Dialog title="Add a person" onClose={onClose}><form className="form" onSubmit={(e) => { e.preventDefault(); go.mutate() }}><Field label="Name"><input required value={f.name} onChange={(e) => set({ ...f, name: e.target.value })} /></Field><Field label="E-mail"><input type="email" required value={f.email} onChange={(e) => set({ ...f, email: e.target.value })} /></Field><Field label="Role" hint={about[f.role]}><select value={f.role} onChange={(e) => set({ ...f, role: e.target.value })}>{roles.map((r) => <option key={r} value={r}>{words(r)}</option>)}</select></Field><Failed error={go.error} /><Button kind="primary" type="submit" busy={go.isPending}>Add</Button></form></Dialog>
}

interface Entry { number: number; at: string; actor: string; action: string; object_type: string; object_id: string; detail: Record<string, unknown>; hash: string }
function Audit() {
  const [find, setFind] = useState('')
  const q = useQuery({ queryKey: ['audit', find], queryFn: () => api<Entry[]>(`/audit?limit=300${find ? `&action=${encodeURIComponent(find)}` : ''}`) })
  const check = useMutation({ mutationFn: () => api<{ records: number; intact: boolean; first_broken: number | null }>('/audit/verify') })
  return (
    <Panel title="Audit record" side={<><select aria-label="Kind of action" value={find} onChange={(e) => setFind(e.target.value)}><option value="">Everything</option>{['model', 'study', 'report', 'review', 'connector', 'series', 'member', 'organisation', 'sign'].map((x) => <option key={x} value={x}>{words(x)}</option>)}</select><Button icon={<ShieldCheck size={15} />} busy={check.isPending} onClick={() => check.mutate()}>Verify the chain</Button><a className="btn plain" href="/api/audit/export"><Download size={15} />CSV</a></>} flush>
      {check.data && <Note tone={check.data.intact ? 'good' : 'critical'}>{check.data.intact ? `All ${check.data.records} records are unchanged.` : `Record ${check.data.first_broken} does not match its hash. The record was altered.`}</Note>}
      {!q.data ? <Loading /> : q.data.length === 0 ? <Empty title="Nothing here" /> : <div className="scroll"><table className="grid"><thead><tr><th className="n">No.</th><th>When</th><th>Who</th><th>Action</th><th>Detail</th><th>Hash</th></tr></thead><tbody>{q.data.map((e) => <tr key={e.number}><td className="n">{e.number}</td><td title={localTime(e.at)}>{ago(e.at)}</td><td>{e.actor}</td><td>{e.action}</td><td className="wrap">{Object.entries(e.detail ?? {}).filter(([, v]) => v !== null && v !== false && v !== '').map(([k, v]) => `${k} ${typeof v === 'object' ? JSON.stringify(v) : v}`).join(', ').slice(0, 160)}</td><td className="mono">{e.hash.slice(0, 10)}</td></tr>)}</tbody></table></div>}
    </Panel>
  )
}
