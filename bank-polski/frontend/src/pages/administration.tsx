import { useState } from 'react'
import { useI18n } from '../i18n'
import { useApi } from '../lib/api'
import { POLAND } from '../lib/poland'
import { useCan, useMe } from '../lib/session'
import { Action, Grid, Kpi, Kpis, Load, Modal, Page, Panel, Status, Tabs, useToast } from '../ui/basics'
import { F, FormButton, O } from '../ui/form'
import { Facts, List, Table } from '../ui/table'
import { Integrity } from './accounts'

const VOIVODESHIPS = ['dolnośląskie', 'kujawsko-pomorskie', 'lubelskie', 'lubuskie', 'łódzkie', 'małopolskie', 'mazowieckie', 'opolskie', 'podkarpackie', 'podlaskie', 'pomorskie', 'śląskie', 'świętokrzyskie', 'warmińsko-mazurskie', 'wielkopolskie', 'zachodniopomorskie'].map(x => [x, x] as [string, string])

export default function Administration() {
  const i = useI18n()
  const can = useCan()
  return (
    <Page title={i.t('nav_administration')}>
      <Tabs tabs={[
        { key: 'branches', label: i.t('branches'), show: can('org.view'), body: () => <Branches /> },
        { key: 'employees', label: i.t('employees'), show: can('org.view'), body: () => <Employees /> },
        { key: 'performance', label: i.t('performance'), show: can('org.view'), body: () => <Panel title={i.t('performance')}><Load path="/organisation/performance">{d => <Table rows={d} columns="name job:loc city customers:num deposits:pln loans:pln" />}</Load></Panel> },
        { key: 'tasks', label: i.t('tasks'), show: can('org.view'), body: () => <Tasks /> },
        { key: 'users', label: i.t('usersRoles'), show: can('iam.view'), body: () => <Users /> },
        { key: 'sessions', label: i.t('sessions'), show: can('iam.view'), body: () => <Panel title={i.t('activeSessions')}><Load path="/identity/sessions?active=true" options={{ refetchInterval: 30_000 }}>{d => <Table rows={d} columns={['username', 'kind', 'created_at', 'last_seen_at', 'expires_at', 'ip', 'user_agent', { key: 'do', label: '', render: r => <Action small danger label={i.t('endSession')} perm={['iam.manage', 'iam.approve']} method="DELETE" path={`/identity/sessions/${r.id}`} confirm={i.t('endSessionAsk', { user: r.username })} /> }]} />}</Load></Panel> },
        { key: 'audit', label: i.t('auditTrail'), show: can('audit.view'), body: () => <Audit /> },
        { key: 'eod', label: i.t('endOfDay'), show: can('system.operate', 'audit.view', 'accounting.view'), body: () => <EndOfDay /> },
        { key: 'integrity', label: i.t('integrityChecks'), show: can('system.operate', 'audit.view', 'accounting.view'), body: () => <Integrity /> },
      ]} />
    </Page>
  )
}

/** Equirectangular map: longitudes are compressed by the cosine of 52° N. */
function BranchMap({ rows, selected, pick }: { rows: any[]; selected?: number; pick: (b: any) => void }) {
  const i = useI18n()
  const k = Math.cos((52 * Math.PI) / 180)
  const X = (lon: number) => (lon - 14) * k * 78 + 12
  const Y = (lat: number) => (55 - lat) * 78 + 10
  const most = Math.max(...rows.map(r => Number(r.deposits)), 1)
  const size = (r: any) => 5 + 13 * Math.sqrt(Number(r.deposits) / most)
  // labels: below the circle, else above, right or left of it, where they cover no other label
  const placed: { x: number; y: number; w: number }[] = []
  const label = (r: any) => {
    const [x, y, s, w] = [X(Number(r.lon)), Y(Number(r.lat)), size(r), r.city.length * 5.8]
    const places = [[x, y + s + 11], [x, y - s - 5], [x + s + 4 + w / 2, y + 4], [x - s - 4 - w / 2, y + 4]].map(([x, y]) => ({ x, y, w }))
    const free = places.find(p => placed.every(q => Math.abs(p.x - q.x) > (p.w + q.w) / 2 + 2 || Math.abs(p.y - q.y) > 12)) ?? places[0]
    placed.push(free)
    return <text key={r.id} x={free.x} y={free.y} textAnchor="middle">{r.city}</text>
  }
  const cities = new Map<string, any>()
  for (const r of [...rows].sort((a, b) => Number(b.deposits) - Number(a.deposits))) if (!cities.has(r.city)) cities.set(r.city, r)
  return (
    <svg className="map" viewBox="0 0 518 500" role="group" aria-label={i.t('branchMap')}>
      <path d={`M${POLAND.map(([x, y]) => `${X(x).toFixed(1)} ${Y(y).toFixed(1)}`).join('L')}Z`} />
      {[...rows].sort((a, b) => Number(b.deposits) - Number(a.deposits)).map(r => (
        <circle key={r.id} cx={X(Number(r.lon))} cy={Y(Number(r.lat))} r={size(r)} className={r.id === selected ? 'on' : undefined} tabIndex={0} role="button" aria-label={r.name} onClick={() => pick(r)} onKeyDown={e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); pick(r) } }}>
          <title>{`${r.name}: ${i.compact(r.deposits, 'PLN')}`}</title>
        </circle>
      ))}
      {[...cities.values()].map(label)}
    </svg>
  )
}

function Branches() {
  const i = useI18n()
  const [b, setB] = useState<any>(null)
  const [region, setRegion] = useState('')
  const staff = useApi(b ? `/organisation/branches/${b.id}` : null)
  return (
    <Load path="/organisation/branches">{(all: any[]) => {
      const rows = all.filter(r => !region || r.voivodeship === region)
      const sum = (k: string) => rows.reduce((a, r) => a + Number(r[k]), 0)
      return <>
        <div className="filters" style={{ paddingInline: 0 }}><label><span>{i.f('voivodeship')}</span><select value={region} onChange={e => setRegion(e.target.value)}><option value="">{i.t('all')}</option>{VOIVODESHIPS.map(([x]) => <option key={x}>{x}</option>)}</select></label>
          <div className="actions"><FormButton primary wide label={i.t('newBranch')} perm="org.manage" path="/organisation/branches" transform={x => ({ ...x, lat: Number(x.lat), lon: Number(x.lon) })} fields={[F('code', 'text', { max: 12 }), F('name'), F('kind', 'select', { options: ['BRANCH', 'REGIONAL', 'CORPORATE_CENTRE'], value: 'BRANCH' }), F('voivodeship', 'select', { options: VOIVODESHIPS }), F('city'), F('address'), F('postcode', 'text', { max: 6 }), O('phone'), F('lat', 'decimal'), F('lon', 'decimal')]} /></div></div>
        <Kpis><Kpi label={i.t('branches')} value={i.num(rows.length)} /><Kpi label={i.t('employees')} value={i.num(sum('employees'))} /><Kpi label={i.t('nav_customers')} value={i.num(sum('customers'))} /><Kpi label={i.t('nav_deposits')} value={i.compact(sum('deposits'), 'PLN')} /><Kpi label={i.t('nav_loans')} value={i.compact(sum('loans'), 'PLN')} /></Kpis>
        <Grid>
          <Panel title={i.t('branchMap')}><BranchMap rows={rows} selected={b?.id} pick={setB} /><small>{i.t('mapLegend')}</small></Panel>
          {b ? <Panel title={b.name} actions={<Status code={b.status === 'OPEN' ? 'OPEN_ACCOUNT' : b.status}>{i.v(`BRANCH_${b.status}`)}</Status>}><Facts columns={1} data={b} spec="code kind address postcode city voivodeship phone opened_on:date employees:num customers:num accounts:num deposits loans fee_income_30d:pln open_cases:num avg_days:num" />{staff.data && <div style={{ marginTop: 14 }}><Table dense rows={staff.data.staff} columns={['last_name', 'first_name', 'name:loc', 'customers:num']} /></div>}</Panel>
            : <Panel title={i.v('top_branches')}><Table rows={[...rows].sort((x, y) => Number(y.deposits) - Number(x.deposits)).slice(0, 14)} onRow={setB} columns="name deposits loans" /></Panel>}
        </Grid>
        <Panel title={i.t('branchDirectory')}><Table rows={rows} onRow={setB} selected={r => r.id === b?.id} columns="code name kind voivodeship city address employees:num customers:num deposits loans fee_income_30d:pln open_cases:num" /></Panel>
      </>
    }}</Load>
  )
}

function Employees() {
  const i = useI18n()
  const ref = useApi('/organisation/reference').data
  const branches = (ref?.branches ?? []).map((b: any) => [b.id, b.name] as [number, string])
  const roles = (ref?.job_roles ?? []).map((r: any) => [r.code, i.loc(r)] as [string, string])
  return <List path="/organisation/employees" search={i.t('findEmployee')} filters={[{ key: 'department', options: (ref?.departments ?? []).map((d: any) => [d.code, i.loc(d)]) }, { key: 'branch_id', options: branches.map(([a, b]: [number, string]) => [String(a), b]) }, { key: 'status', options: ['ACTIVE', 'ON_LEAVE', 'LEFT'] }]}
    actions={<FormButton primary label={i.t('newEmployee')} perm="org.manage" path="/organisation/employees" fields={[F('first_name'), F('last_name'), F('email', 'text', { wide: true }), F('branch_id', 'select', { numeric: true, options: branches }), F('job_role_code', 'select', { options: roles }), F('hired_on', 'date')]} />}
    columns={['number', 'last_name', 'first_name', 'job:loc', 'branch', 'email', 'username', 'customers:num', 'hired_on', 'status', { key: 'do', label: '', render: r => <FormButton small label={i.t('edit')} perm="org.manage" method="PATCH" path={`/organisation/employees/${r.id}`} fields={[F('branch_id', 'select', { numeric: true, options: branches, value: r.branch_id }), F('job_role_code', 'select', { options: roles, value: r.job_role_code }), F('status', 'select', { options: ['ACTIVE', 'ON_LEAVE', 'LEFT'], value: r.status })]} /> }]} />
}

function Tasks() {
  const i = useI18n()
  const ref = useApi('/organisation/reference').data
  const departments = (ref?.departments ?? []).map((d: any) => [d.code, i.loc(d)] as [string, string])
  const name = (code: string) => departments.find(([c]: [string, string]) => c === code)?.[1] ?? code
  return <List path="/organisation/tasks" filters={[{ key: 'status', options: ['OPEN', 'IN_PROGRESS', 'DONE', 'CANCELLED'] }, { key: 'department', options: departments }]}
    actions={<FormButton primary label={i.t('newTask')} perm="org.view" path="/organisation/tasks" fields={[F('title', 'text', { wide: true }), F('department_code', 'select', { options: departments }), F('priority', 'select', { options: ['LOW', 'NORMAL', 'HIGH', 'CRITICAL'], value: 'NORMAL' }), O('due_on', 'date'), O('detail', 'textarea')]} />}
    columns={['title', { key: 'department_code', render: r => name(r.department_code) }, 'priority', 'assignee', 'due_on', 'status', { key: 'do', label: '', render: r => ['OPEN', 'IN_PROGRESS'].includes(r.status) && <Action small perm="org.view" label={i.t(r.status === 'OPEN' ? 'start' : 'finish')} path={`/organisation/tasks/${r.id}/${r.status === 'OPEN' ? 'IN_PROGRESS' : 'DONE'}`} /> }]} />
}

function Users() {
  const i = useI18n()
  const ref = useApi('/identity/roles').data
  const [role, setRole] = useState<any>(null)
  const staff = (ref?.roles ?? []).filter((r: any) => r.audience === 'STAFF')
  const roleName = (code: string) => { const r = ref?.roles.find((x: any) => x.code === code); return r ? i.loc(r) : code }
  const permission = (code: string) => { const p = ref?.permissions.find((x: any) => x.code === code); return p ? i.loc(p) : code }
  const toast = useToast()
  return (
    <>
      <List path="/identity/users" search={i.t('findUser')} filters={[{ key: 'kind', options: ['STAFF', 'CUSTOMER', 'SYSTEM'] }]} size={25}
        actions={<FormButton primary label={i.t('newUser')} perm="iam.manage" path="/identity/users" fields={[F('username'), F('display_name'), F('locale', 'select', { options: [['pl', 'Polski'], ['en', 'English']], value: 'pl' })]} onDone={r => toast(r.initial_password ? `${i.t('initialPassword')}: ${r.initial_password}` : i.t('done'))} />}
        columns={['username', 'display_name', { key: 'roles', render: r => r.roles.map(roleName).join(', ') || '–' }, 'mfa_enabled:bool', 'last_login_at', 'status', { key: 'do', label: '', render: r => r.kind === 'STAFF' && <div className="actions">
          <FormButton small label={i.t('changeRoles')} perm="iam.manage" method="PUT" path={`/identity/users/${r.id}/roles`} note={i.t('rolesNote')} transform={b => ({ roles: Object.keys(b).filter(k => b[k]) })} fields={staff.map((x: any) => O(x.code, 'bool', { label: i.loc(x), value: r.roles.includes(x.code) }))} />
          <Action small danger={r.status === 'ACTIVE'} label={i.t(r.status === 'ACTIVE' ? 'disable' : 'enable')} perm="iam.manage" path={`/identity/users/${r.id}/status/${r.status === 'ACTIVE' ? 'DISABLED' : 'ACTIVE'}`} confirm={i.t('changeAccessAsk', { user: r.display_name })} /></div> }]} />
      <Panel title={i.t('rolesPermissions')}>{ref && <Table rows={ref.roles} onRow={setRole} columns={['code', 'name:loc', 'audience', 'approval_limit_pln', 'members:num', { key: 'permissions', type: 'num', render: r => i.num(r.permissions.length) }]} />}</Panel>
      {role && <Modal title={i.loc(role)} onClose={() => setRole(null)}><ul>{role.permissions.map((p: string) => <li key={p}>{permission(p)} <small className="mono">{p}</small></li>)}</ul></Modal>}
    </>
  )
}

function Audit() {
  const i = useI18n()
  const [r, setR] = useState<any>(null)
  return (
    <>
      <List path="/identity/audit" dates search={i.t('findAudit')} onRow={setR} size={100} columns={['at:time', 'username', 'service', { key: 'action', render: x => i.v(x.action.replace(/\./g, '_')) }, 'entity_type:val', 'entity_id', 'ip', { key: 'audit_ref', type: 'mono' }]} />
      {r && <Modal title={i.v(r.action.replace(/\./g, '_'))} onClose={() => setR(null)}><Facts columns={1} data={r} spec="at:time username service entity_type:val entity_id ip request_id:mono audit_ref:mono" /><h3 style={{ margin: '14px 0 6px' }}>{i.t('details')}</h3><pre>{JSON.stringify(r.details, null, 2)}</pre><p style={{ marginTop: 10 }}><small>{i.t('contentHash')}</small><br /><span className="mono" style={{ whiteSpace: 'normal', overflowWrap: 'anywhere' }}>{r.record_hash}</span></p></Modal>}
    </>
  )
}

function EndOfDay() {
  const i = useI18n()
  const me = useMe()
  const toast = useToast()
  return (
    <Load path="/core/eod?days=5">{d => <>
      <Kpis><Kpi label={i.t('businessDate')} value={i.date(d.state.business_date)} /><Kpi label={i.t('phase')} value={i.v(`PHASE_${d.state.phase}`)} /><Kpi label={i.t('monthEnd')} value={i.t(d.month_end ? 'yes' : 'no')} /></Kpis>
      <Panel title={i.t('endOfDay')} actions={<Action primary label={i.t('runEod')} perm="system.operate" path="/core/eod/run" confirm={i.t('runEodAsk', { date: i.date(me.business_date) })} onDone={r => toast(`${i.t('businessDate')}: ${i.date(r.business_date)}`)} />}>
        <Table rows={d.runs} columns={['business_date', { key: 'step', render: r => i.v(`step_${r.step}`) }, 'status', 'finished_at', { key: 'result', render: r => <span className="mono">{Object.entries(r.result ?? {}).filter(([, x]) => typeof x !== 'object').slice(0, 4).map(([k, x]) => `${k}=${x}`).join(' ')}</span> }]} />
      </Panel>
    </>}</Load>
  )
}
