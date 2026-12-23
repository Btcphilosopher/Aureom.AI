import { useState } from 'react'
import { useI18n } from '../i18n'
import { download, useApi } from '../lib/api'
import { useCan, useMe } from '../lib/session'
import { Action, Grid, Kpi, Kpis, Load, Modal, Page, Panel, Status, Tabs } from '../ui/basics'
import { Chart } from '../ui/chart'
import { F, FormButton, O } from '../ui/form'
import { List, Table, cols } from '../ui/table'

export default function Compliance() {
  const i = useI18n()
  return (
    <Page title={i.t('nav_compliance')} actions={<FormButton label={i.t('checkName')} perm="compliance.operate" path="/compliance/screenings/check" fields={[F('name', 'text', { wide: true, label: i.t('nameToCheck') })]} />}>
      <Tabs tabs={[
        { key: 'overview', label: i.t('overview'), body: () => <Overview /> },
        { key: 'kyc', label: 'KYC', body: () => <List path="/customers" search={i.t('findCustomer')} link={r => `/customers/${r.id}?tab=kyc`} filters={[{ key: 'kyc_status', options: ['UNVERIFIED', 'IN_REVIEW', 'VERIFIED', 'REJECTED', 'EXPIRED'], initial: 'UNVERIFIED' }, { key: 'risk_class', options: ['UNASSESSED', 'LOW', 'MEDIUM', 'HIGH', 'PROHIBITED'] }]} columns="number display_name kind branch pep:bool kyc_status risk_class created_at" /> },
        { key: 'alerts', label: 'AML', body: () => <Alerts /> },
        { key: 'sanctions', label: i.t('sanctions'), body: () => <List path="/compliance/screenings" filters={[{ key: 'status', options: ['POTENTIAL_MATCH', 'CONFIRMED', 'FALSE_POSITIVE', 'CLEAR'], initial: 'POTENTIAL_MATCH' }]}
          columns={['subject', 'listed_name', 'list_code', 'listed_country', { key: 'score', type: 'num', render: r => i.pct(r.score, 0) }, { key: 'payment_reference', type: 'mono', link: (r: any) => (r.payment_id ? `/payments/${r.payment_id}` : null) }, 'customer', 'status', 'resolution', { key: 'do', label: '', render: r => r.status === 'POTENTIAL_MATCH' && <FormButton small label={i.t('resolve')} perm="compliance.approve" path={`/compliance/screenings/${r.id}/resolve`} note={i.t('sanctionNote')} transform={b => ({ ...b, confirmed: b.confirmed === 'CONFIRMED' })} fields={[F('confirmed', 'select', { label: i.t('decision'), options: ['CONFIRMED', 'FALSE_POSITIVE'], wide: true }), F('resolution', 'textarea')]} /> }]} /> },
        { key: 'reports', label: i.t('regulatoryReporting'), body: () => <Regulatory /> },
        { key: 'gdpr', label: i.t('gdpr'), body: () => <Gdpr /> },
        { key: 'psd2', label: 'PSD2 / PSD3 / PSR', body: () => <><div className="note">{i.t('psdNote')}</div><Panel><Load path="/compliance/consents">{d => <Table rows={d} columns={['customer', 'tpp_name', 'tpp_id:mono', 'scope', 'granted_at', 'expires_at', { key: 'active', render: r => <Status tone={r.active ? 'good' : 'idle'}>{i.t(r.active ? 'inForce' : 'ended')}</Status> }, { key: 'do', label: '', render: r => r.active && <Action small danger label={i.t('revoke')} perm="compliance.operate" path={`/compliance/consents/${r.id}/revoke`} confirm={i.t('revokeConsentAsk')} /> }]} />}</Load></Panel></> },
      ]} />
    </Page>
  )
}

function Overview() {
  const i = useI18n()
  return (
    <Load path="/compliance/dashboard">{d => (
      <>
        <Kpis><Kpi label={i.v('alerts_open')} value={i.num(d.open_alerts)} /><Kpi label={i.v('screenings_open')} value={i.num(d.open_screenings)} tone={d.open_screenings ? 'warn' : 'good'} note={i.t(d.open_screenings ? 'needsAction' : 'done')} /><Kpi label={i.t('heldPayments')} value={i.num(d.held_payments)} /><Kpi label={i.v('sar_filed')} value={i.num(d.reported)} /><Kpi label={i.v('reviews_due')} value={i.num(d.reviews_due)} /><Kpi label={i.v('gdpr_open')} value={i.num(d.gdpr_open)} /></Kpis>
        <Grid><Panel title={i.v('kyc_status')}><Chart type="hbar" unit="COUNT" data={d.kyc} x="kyc_status" series={['n']} /></Panel><Panel title={i.v('customers_by_risk')}><Chart type="hbar" unit="COUNT" data={d.risk} x="risk_class" series={['n']} /></Panel></Grid>
        <Panel title={i.v('alerts_by_rule')}><Table rows={d.alerts} columns={['rule_code', 'severity', { key: 'open', type: 'num', label: i.v('alerts_open') }, { key: 'total', type: 'num' }]} /></Panel>
      </>
    )}</Load>
  )
}

function Alerts() {
  const i = useI18n()
  const [a, setA] = useState<any>(null)
  const can = useCan()
  return (
    <>
      <List path="/compliance/alerts" onRow={setA} filters={[{ key: 'status', options: ['OPEN', 'INVESTIGATING', 'DISMISSED', 'REPORTED'] }, { key: 'severity', options: ['LOW', 'MEDIUM', 'HIGH', 'CRITICAL'] }, { key: 'rule', label: i.f('rule_code'), options: ['LARGE_CROSS_BORDER', 'OUT_OF_PROFILE', 'STRUCTURING', 'SANCTIONS_MATCH'] }]} columns="rule_code severity customer payment_reference:mono assignee status sar_reference:mono created_at" />
      {a && <Modal title={i.v(a.rule_code)} onClose={() => setA(null)}>
        <p><Status code={a.severity} /> <Status code={a.status} /></p>
        <dl className="facts c1">{a.customer && <div><dt>{i.f('customer')}</dt><dd>{a.customer}</dd></div>}{a.payment_reference && <div><dt>{i.f('payment_reference')}</dt><dd className="mono">{a.payment_reference}</dd></div>}{Object.entries(a.details ?? {}).filter(([, x]) => typeof x !== 'object').map(([k, x]) => <div key={k}><dt>{i.f(k)}</dt><dd>{String(x)}</dd></div>)}{a.outcome && <div><dt>{i.f('outcome')}</dt><dd>{a.outcome}</dd></div>}{a.sar_reference && <div><dt>{i.f('sar_reference')}</dt><dd className="mono">{a.sar_reference}</dd></div>}</dl>
        {['OPEN', 'INVESTIGATING'].includes(a.status) && can('compliance.operate') && <div className="actions" style={{ marginTop: 14 }}><FormButton primary label={i.t('decide')} path={`/compliance/alerts/${a.id}/action`} note={i.t('sarNote')} onDone={() => setA(null)} fields={[F('status', 'select', { label: i.t('decision'), wide: true, options: a.status === 'OPEN' ? ['INVESTIGATING', 'DISMISSED', 'REPORTED'] : ['DISMISSED', 'REPORTED'] }), F('outcome', 'textarea')]} /></div>}
      </Modal>}
    </>
  )
}

function Regulatory() {
  const i = useI18n()
  const me = useMe()
  const [open, setOpen] = useState<number | null>(null)
  const last = new Date(+me.business_date.slice(0, 4), +me.business_date.slice(5, 7) - 1, 0)
  const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
  const catalogue = useApi('/compliance/reports/catalogue')
  return (
    <>
      <div className="note">{i.t('regulatoryNote')}</div>
      <Panel title={i.t('preparedReports')} actions={<FormButton primary label={i.t('prepareReport')} perm="compliance.operate" path="/compliance/reports" onDone={r => setOpen(r.id)} fields={[F('code', 'select', { wide: true, from: '/compliance/reports/catalogue', as: r => [r.code, `${r.authority} · ${i.loc(r)}`] }), F('period_from', 'date', { value: iso(new Date(last.getFullYear(), last.getMonth(), 1)) }), F('period_to', 'date', { value: iso(last) })]} />}>
        <Load path="/compliance/reports">{d => <Table rows={d} onRow={r => setOpen(r.id)} columns={['code', 'authority', 'period_end', 'version:num', 'author', 'created_at', 'status', { key: 'do', label: '', render: r => r.status === 'VALIDATED' && <Action small label={i.t('submitForApproval')} perm="compliance.operate" path={`/compliance/reports/${r.id}/submit`} /> }]} />}</Load>
      </Panel>
      <Panel title={i.t('reportCatalogue')}><Load of={catalogue}>{d => <Table rows={d} columns="authority code name:loc frequency" />}</Load></Panel>
      {open && <Modal wide title={i.t('report')} onClose={() => setOpen(null)}><Load path={`/compliance/reports/${open}`}>{r => <RegulatoryReport r={r} />}</Load></Modal>}
    </>
  )
}

function RegulatoryReport({ r }: { r: any }) {
  const i = useI18n()
  const lists = Object.entries(r.content).filter(([, x]) => Array.isArray(x) && x.length && typeof x[0] === 'object') as [string, any[]][]
  const plain = Object.entries(r.content).filter(([, x]) => x === null || typeof x !== 'object')
  const spec = (row: any) => cols(Object.keys(row).filter(k => !k.endsWith('_en') && !['name', 'accounts', 'id'].includes(k) && typeof row[k] !== 'object').map(k => (k.endsWith('_pl') ? `${k.slice(0, -3)}:loc` : k)).join(' '))
  return (
    <>
      <p><b className="mono">{r.code}</b> · {r.authority} · {i.date(r.period_end)} · {i.f('version')} {r.version} <Status code={r.status} /></p>
      <Table sortable={false} dense rows={r.validation} columns={['rule:val', { key: 'result', render: x => <Status tone={x.passed ? 'good' : 'bad'}>{i.t(x.passed ? 'passed' : 'failed')}</Status> }]} />
      {plain.length > 0 && <dl className="facts c2">{plain.map(([k, x]) => <div key={k}><dt>{i.f(k)}</dt><dd>{typeof x === 'number' || /^-?\d+\.\d+$/.test(String(x)) ? i.num(x as any, Math.abs(Number(x)) < 20 ? 4 : 2) : String(x ?? '–')}</dd></div>)}</dl>}
      {lists.map(([k, rows]) => <section key={k} style={{ marginTop: 14 }}>{k !== 'rows' && <h3>{i.f(k)}</h3>}<Table dense rows={rows} columns={spec(rows[0])} /></section>)}
    </>
  )
}

function Gdpr() {
  const i = useI18n()
  return (
    <Panel title={i.t('gdprRequests')} actions={<FormButton label={i.t('newRequest')} perm="compliance.operate" path="/compliance/gdpr" fields={[F('customer_id', 'customer', { wide: true }), F('kind', 'select', { options: ['ACCESS', 'RECTIFICATION', 'ERASURE', 'PORTABILITY', 'OBJECTION'] }), O('detail', 'textarea')]} />}>
      <Load path="/compliance/gdpr">{d => <Table rows={d} columns={['customer', 'kind', 'detail', 'due_on', 'status', 'outcome', { key: 'do', label: '', render: r => r.status === 'OPEN' && <div className="actions"><Export r={r} /><FormButton small label={i.t('complete')} perm="compliance.approve" path={`/compliance/gdpr/${r.id}/complete`} note={r.kind === 'ERASURE' ? i.t('erasureNote') : undefined} fields={[F('outcome', 'textarea'), O('refuse', 'bool')]} /></div> }]} />}</Load>
    </Panel>
  )
}
function Export({ r }: { r: any }) {
  const i = useI18n()
  const can = useCan()
  return can('compliance.approve') && ['ACCESS', 'PORTABILITY'].includes(r.kind) ? <button type="button" className="small" onClick={() => void download(`/compliance/gdpr/${r.id}/export`, `gdpr-${r.id}.json`)}>{i.t('dataCopy')}</button> : null
}
