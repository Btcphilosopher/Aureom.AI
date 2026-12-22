import { useState } from 'react'
import { api, useApi } from '../components/api'
import { percent, sentence, when } from '../components/format'
import type { Dict } from '../components/types'
import { Button, ConfirmButton, Dialog, Empty, Facts, Field, Loaded, Note, Page, Panel, State, Tabs, TextField, useAction, useCan, useMe } from '../components/ui'
import { Value } from '../components/values'

export interface System {
  environment: string; database: string; queue: string
  language_model: { available: boolean; provider: string | null; model: string | null; reason: string; documents_may_be_sent: boolean }
  subsystems: { name: string; title: string; implementation: string; connected: boolean; detail: string }[]
  browser: { engine: string; headless: boolean; sessions: number }; desktop: { available: boolean; detail: string; applications: string[]; host_display: boolean }
  ocr: boolean; libreoffice: boolean; allowed_private_hosts: string[]; roles: Record<string, string[]>
  policy: { approve_level3: boolean; require_second_person: boolean; approval_ttl_hours: number; retention_days: number; session_hours: number; auto_accept_confidence: number; review_confidence: number }
}
type Tab = 'account' | 'people' | 'rules' | 'system' | 'audit'
const ROLES: Record<string, string> = { viewer: 'Looks at runs and documents', operator: 'Creates and runs automations', approver: 'Creates and runs automations and approves consequential steps', admin: 'Does all of this and manages people, connections and secrets' }

export function SettingsPage() {
  const [tab, setTab] = useState<Tab>('account')
  const can = useCan()
  const options: [Tab, string][] = [['account', 'Your account'], ...(can('admin') ? [['people', 'People'] as [Tab, string]] : []), ['rules', 'Rules'], ['system', 'System'], ...(can('approvals:decide') ? [['audit', 'Audit trail'] as [Tab, string]] : [])]
  return (
    <Page title="Settings">
      <Tabs value={tab} onChange={setTab} options={options} />
      {tab === 'account' && <Account />}{tab === 'people' && <People />}{tab === 'rules' && <Rules />}{tab === 'system' && <SystemView />}{tab === 'audit' && <Trail />}
    </Page>
  )
}

function Account() {
  const { data: me } = useMe()
  const [current, setCurrent] = useState('')
  const [next, setNext] = useState('')
  const change = useAction(() => api.post('/auth/password', { current, new: next }), { done: 'Your password was changed', then: () => { setCurrent(''); setNext('') } })
  const keys = useApi<{ id: string; label: string; scopes: string[] | null; created_at: string; expires_at: string | null }[]>('/auth/keys')
  const [adding, setAdding] = useState(false)
  const revoke = useAction((id: string) => api.del(`/auth/keys/${id}`), { refresh: ['/auth/keys'], done: 'Revoked' })
  return (
    <>
      <div className="columns even">
        <Panel title="You"><Facts rows={[['Name', me?.name], ['Email', me?.email], ['Organisation', me?.organisation], ['Role', me && `${sentence(me.role)}. ${ROLES[me.role]}.`]]} /></Panel>
        <Panel title="Password">
          <form className="form" onSubmit={(e) => { e.preventDefault(); change.mutate() }}>
            <TextField label="Current password" type="password" autoComplete="current-password" value={current} onChange={setCurrent} required />
            <TextField label="New password" type="password" autoComplete="new-password" minLength={12} hint="At least 12 characters. Signs you out everywhere else." value={next} onChange={setNext} required />
            <div><Button type="submit" busy={change.isPending}>Change password</Button></div>
          </form>
        </Panel>
      </div>
      <Panel title="API keys" flush actions={<Button small onClick={() => setAdding(true)}>Create a key</Button>}>
        <Loaded query={keys}>{(rows) => rows.length === 0 ? <Empty>A key lets another program use the API as you, with no more than your own permissions.</Empty> : (
          <div className="list">{rows.map((k) => <li key={k.id}><span className="grow">{k.label}<br /><span className="small muted">Created {when(k.created_at)}{k.expires_at && `, expires ${when(k.expires_at)}`}. {k.scopes ? `Limited to ${k.scopes.join(', ')}` : 'All of your permissions'}</span></span><ConfirmButton small look="danger" question={`Revoke ${k.label}? Programs that use it stop working at once.`} onConfirm={() => revoke.mutate(k.id)}>Revoke</ConfirmButton></li>)}</div>
        )}</Loaded>
      </Panel>
      {adding && <NewKey onClose={() => setAdding(false)} />}
    </>
  )
}

function NewKey({ onClose }: { onClose: () => void }) {
  const { data: me } = useMe()
  const [label, setLabel] = useState('')
  const [days, setDays] = useState('90')
  const [scopes, setScopes] = useState<string[]>([])
  const make = useAction(() => api.post<{ token: string }>('/auth/keys', { label, days: days ? Number(days) : null, scopes: scopes.length ? scopes : null }), { refresh: ['/auth/keys'] })
  if (make.data) return <Dialog title="Your new key" onClose={onClose}><Note kind="warning">Copy it now. It is not shown again.</Note><input className="input code" readOnly value={make.data.token} onFocus={(e) => e.target.select()} aria-label="Key" autoFocus /><footer><Button look="primary" onClick={onClose}>Done</Button></footer></Dialog>
  return (
    <Dialog title="Create an API key" onClose={onClose}>
      <TextField label="What will use it?" value={label} onChange={setLabel} autoFocus />
      <TextField label="Valid for days" type="number" min={1} max={3650} value={days} onChange={setDays} hint="Leave empty for no end" />
      <Field label="Permissions" hint="Choose none for all of yours">{() => <div className="row">{me?.scopes.map((s) => <label key={s} className="check mono small"><input type="checkbox" checked={scopes.includes(s)} onChange={(e) => setScopes(e.target.checked ? [...scopes, s] : scopes.filter((x) => x !== s))} />{s}</label>)}</div>}</Field>
      <footer><Button onClick={onClose}>Cancel</Button><Button look="primary" busy={make.isPending} disabled={!label} onClick={() => make.mutate()}>Create</Button></footer>
    </Dialog>
  )
}

interface Person { id: string; name: string; email: string; role: string; disabled: boolean }
function People() {
  const query = useApi<Person[]>('/users')
  const { data: me } = useMe()
  const [adding, setAdding] = useState(false)
  const change = useAction(({ id, ...body }: { id: string } & Dict) => api.patch(`/users/${id}`, body), { refresh: ['/users'], done: 'Saved' })
  return (
    <Panel title="People" flush actions={<Button small onClick={() => setAdding(true)}>Add a person</Button>}>
      <Loaded query={query}>{(rows) => (
        <div className="scroll"><table><thead><tr><th>Name</th><th>Email</th><th>Role</th><th>Access</th></tr></thead><tbody>{rows.map((u) => (
          <tr key={u.id}><td>{u.name}{u.id === me?.user_id && <span className="muted"> (you)</span>}</td><td className="wrap-any">{u.email}</td>
            <td><select className="input" style={{ width: 'auto' }} aria-label={`Role of ${u.name}`} value={u.role} disabled={u.id === me?.user_id} onChange={(e) => change.mutate({ id: u.id, role: e.target.value })}>{Object.keys(ROLES).map((r) => <option key={r} value={r}>{sentence(r)}</option>)}</select></td>
            <td>{u.id === me?.user_id ? 'Active' : u.disabled ? <Button small onClick={() => change.mutate({ id: u.id, disabled: false })}>Give access again</Button> : <ConfirmButton small look="danger" question={`Take away the access of ${u.name}? They are signed out at once.`} onConfirm={() => change.mutate({ id: u.id, disabled: true })}>Take away access</ConfirmButton>}</td></tr>
        ))}</tbody></table></div>
      )}</Loaded>
      <div style={{ padding: 16 }}><Facts rows={Object.entries(ROLES).map(([r, t]) => [sentence(r), t])} /></div>
      {adding && <AddPerson onClose={() => setAdding(false)} />}
    </Panel>
  )
}

function AddPerson({ onClose }: { onClose: () => void }) {
  const [f, set] = useState({ name: '', email: '', role: 'operator', password: '' })
  const add = useAction(() => api.post('/users', f), { refresh: ['/users'], done: `${f.name} can sign in now`, then: onClose })
  const put = (k: keyof typeof f) => (v: string) => set({ ...f, [k]: v })
  return (
    <Dialog title="Add a person" onClose={onClose}>
      <TextField label="Name" value={f.name} onChange={put('name')} autoFocus />
      <TextField label="Email" type="email" value={f.email} onChange={put('email')} />
      <Field label="Role" hint={ROLES[f.role]}>{(id) => <select id={id} className="input" value={f.role} onChange={(e) => put('role')(e.target.value)}>{Object.keys(ROLES).map((r) => <option key={r} value={r}>{sentence(r)}</option>)}</select>}</Field>
      <TextField label="First password" type="password" autoComplete="new-password" minLength={12} hint="At least 12 characters. Give it to them directly; they can change it under Settings." value={f.password} onChange={put('password')} />
      <footer><Button onClick={onClose}>Cancel</Button><Button look="primary" busy={add.isPending} disabled={!f.name || !f.email || f.password.length < 12} onClick={() => add.mutate()}>Add</Button></footer>
    </Dialog>
  )
}

function Rules() {
  const query = useApi<System>('/system')
  return (
    <Loaded query={query}>{({ policy: p }) => (
      <>
        <Panel title="When a person has to approve"><Facts rows={[
          ['Read', 'Runs without asking'], ['Prepare', 'Runs without asking. Results are drafts and new files.'],
          ['Modify', p.approve_level3 ? 'Asks first, unless an approval in the same workflow already covers it' : 'Runs without asking, by the setting of this installation'],
          ['Commit', 'Always asks first. This cannot be switched off.'], ['Who may decide', p.require_second_person ? 'Another person than the one who started the run' : 'Approvers and administrators, their own runs included'], ['Requests expire', `After ${p.approval_ttl_hours} hours`],
        ]} /></Panel>
        <Panel title="Data"><Facts rows={[
          ['Accepted from a source', `Values matched with at least ${percent(p.auto_accept_confidence)} confidence`], ['Marked for checking', `Matches between ${percent(p.review_confidence)} and ${percent(p.auto_accept_confidence)}. Anything lower stays empty.`],
          ['Runs and results kept', p.retention_days ? `${p.retention_days} days` : 'Until you delete them'], ['Signed in for', `${p.session_hours} hours`],
        ]} /></Panel>
        <p className="muted small">These rules are set where the server is started, in its environment. That way an automation cannot loosen them.</p>
      </>
    )}</Loaded>
  )
}

function SystemView() {
  const query = useApi<System>('/system')
  return (
    <Loaded query={query}>{(s) => (
      <>
        <Panel title="Language model">
          {s.language_model.available ? <Facts rows={[['Provider', sentence(s.language_model.provider ?? '')], ['Model', s.language_model.model], ['Used for', 'Understanding instructions and drafting text. It proposes plans; it cannot approve or run anything.'], ['Document contents', s.language_model.documents_may_be_sent ? 'May be sent to the provider' : 'Never sent to the provider']]} />
            : <Note>Not connected: {s.language_model.reason}. Instructions are understood by built-in rules, which cover the kinds of work listed on the start page.</Note>}
        </Panel>
        <Panel title="GENII subsystems" flush><div className="scroll"><table><tbody>{s.subsystems.map((x) => <tr key={x.name}><td>{x.title}</td><td>{x.connected ? <State value="verified" /> : <span className="muted">Not connected</span>}</td><td className="muted">{x.connected ? `${sentence(x.implementation)}: ${x.detail}` : ''}</td></tr>)}</tbody></table></div></Panel>
        <Panel title="This installation"><Facts rows={[['Environment', sentence(s.environment)], ['Database', s.database], ['Runs are carried out by', s.queue === 'local' ? 'This server' : 'Separate workers'], ['Browser', `${sentence(s.browser.engine)}, up to ${s.browser.sessions} at a time`], ['Scanned pages', s.ocr ? 'Can be read' : 'Cannot be read: Tesseract is not installed'], ['PDF conversion', s.libreoffice ? 'LibreOffice' : 'Unavailable: LibreOffice is not installed'], ['Private addresses allowed', s.allowed_private_hosts.join(', ') || 'None']]} /></Panel>
      </>
    )}</Loaded>
  )
}

interface Event { seq: number; at: string; actor_name: string; action: string; execution_id: string | null; level: number | null; detail: Dict; hash: string }
function Trail() {
  const [limit, setLimit] = useState(100)
  const query = useApi<Event[]>(`/audit?limit=${limit}`)
  const verify = useAction(() => api.get<{ intact: boolean; events: number; head?: string; first_bad_seq?: number }>('/audit/verify'))
  return (
    <Panel title="Everything that was done" flush actions={<Button small busy={verify.isPending} onClick={() => verify.mutate()}>Check that it is intact</Button>}>
      {verify.data && <div style={{ padding: 16 }}><Note kind={verify.data.intact ? 'good' : 'critical'}>{verify.data.intact ? <>All {verify.data.events} events are unchanged and in order. Keep this value elsewhere to notice later if the newest events were removed: <span className="mono wrap-any">{verify.data.head}</span></> : `The trail has been altered from event ${verify.data.first_bad_seq} on.`}</Note></div>}
      <Loaded query={query}>{(rows) => (
        <>
          <div className="scroll"><table><thead><tr><th>No.</th><th>Time</th><th>Who</th><th>What</th><th>Detail</th></tr></thead>
            <tbody>{rows.map((e) => <tr key={e.seq}><td className="num muted">{e.seq}</td><td className="num" style={{ whiteSpace: 'nowrap' }}>{when(e.at)}</td><td>{e.actor_name === 'genii' ? 'The platform' : e.actor_name}</td><td>{sentence(e.action.replace('.', ' '))}</td><td className="small"><details><summary className="muted">Show</summary><Value value={e.detail} /></details></td></tr>)}</tbody></table></div>
          {rows.length === limit && <div style={{ padding: 12 }}><Button small onClick={() => setLimit(Math.min(limit + 200, 1000))}>Show more</Button></div>}
        </>
      )}</Loaded>
    </Panel>
  )
}
