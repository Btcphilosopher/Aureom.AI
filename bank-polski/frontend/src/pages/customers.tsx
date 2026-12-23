import { useState } from 'react'
import { Route, Routes, useNavigate, useParams } from 'react-router-dom'
import { useI18n } from '../i18n'
import { useApi } from '../lib/api'
import { useCan } from '../lib/session'
import { Grid, Kpi, Kpis, Load, Page, Panel, Status, Tabs } from '../ui/basics'
import { F, Form, FormButton, O, type Field } from '../ui/form'
import { Facts, List, Table, cols } from '../ui/table'
import { OpenAccount } from './accounts'

const LEGAL_FORMS = ['S.A.', 'sp. z o.o.', 'sp. j.', 'sp. k.', 'P.S.A.', 'JDG'].map(x => [x, x] as [string, string])
const INDUSTRIES = ['AGRICULTURE', 'AUTOMOTIVE', 'CONSTRUCTION', 'ENERGY', 'FOOD', 'FURNITURE', 'HEALTHCARE', 'IT_SERVICES', 'LOGISTICS', 'MANUFACTURING', 'REAL_ESTATE', 'RETAIL_TRADE'] as const
export default () => <Routes><Route index element={<Overview />} /><Route path=":id" element={<Customer />} /></Routes>

const branch = F('branch_id', 'select', { numeric: true, from: '/organisation/branches', as: r => [r.id, r.name] })
const contact: Field[] = [O('email'), O('phone', 'text', { hint: '+48…' }), O('street', 'text', { wide: true }), O('postcode'), O('city')]

function Overview() {
  const i = useI18n()
  const nav = useNavigate()
  const can = useCan()
  const open = (r: any) => nav(`/customers/${r.id}`)
  const list = (kind: string, columns: string) => <List path="/customers" fixed={{ kind }} search={i.t('findCustomer')} link={r => `/customers/${r.id}`} columns={columns}
    filters={[{ key: 'kyc_status', options: ['UNVERIFIED', 'IN_REVIEW', 'VERIFIED', 'REJECTED', 'EXPIRED'] }, { key: 'risk_class', options: ['UNASSESSED', 'LOW', 'MEDIUM', 'HIGH', 'PROHIBITED'] }]} />
  return (
    <Page title={i.t('nav_customers')} actions={<>
      <FormButton label={i.t('newPerson')} perm="customers.manage" primary wide path="/customers/individuals" note={i.t('kycNote')} onDone={open}
        fields={[F('first_name'), F('last_name'), F('birth_date', 'date'), O('pesel', 'text', { max: 11 }), O('id_doc_type', 'select', { options: ['ID_CARD', 'PASSPORT', 'RESIDENCE_CARD'] }), O('id_doc_number'), O('id_doc_expires', 'date'), F('nationality', 'text', { value: 'PL', max: 2 }), ...contact, F('country', 'text', { value: 'PL', max: 2 }), O('occupation'), O('monthly_income', 'money'), O('monthly_obligations', 'money'), branch, O('pep', 'bool', { hint: i.t('pepHint') })]} />
      <FormButton label={i.t('newCompany')} perm="customers.manage" wide path="/customers/companies" note={i.t('kycNote')} onDone={open}
        transform={({ owner_name, owner_share, ...b }) => ({ ...b, beneficial_owners: owner_name ? [{ full_name: owner_name, share_pct: owner_share ?? '100' }] : [] })}
        fields={[F('legal_name', 'text', { wide: true }), F('legal_form', 'select', { options: LEGAL_FORMS }), F('nip', 'text', { max: 13 }), O('krs', 'text', { max: 10 }), O('regon'), O('pkd'), O('industry', 'select', { options: INDUSTRIES }), O('incorporated_on', 'date'), O('employees', 'int'), O('annual_revenue', 'money'), O('owner_name'), O('owner_share', 'decimal', { hint: '%' }), ...contact, branch]} />
    </>}>
      <Tabs tabs={[
        { key: 'people', label: i.t('individuals'), body: () => list('INDIVIDUAL', 'number display_name city branch deposits loans kyc_status risk_class') },
        { key: 'companies', label: i.t('companies'), body: () => list('COMPANY', 'number display_name nip:mono industry branch deposits loans kyc_status risk_class') },
        { key: 'cases', label: i.t('customerService'), show: can('customers.service'), body: () => <Cases /> },
      ]} />
    </Page>
  )
}

function Cases() {
  const i = useI18n()
  return <List path="/customers/cases" columns={[...cols('subject customer category due_on'), { key: 'overdue', render: r => (r.overdue ? <Status tone="bad">{i.t('late')}</Status> : '–') }, 'status', { key: 'do', label: '', render: r => r.status !== 'RESOLVED' && <FormButton small label={i.t('resolve')} perm="customers.service" path={`/customers/cases/${r.id}/resolve`} note={r.detail} fields={[F('subject', 'text', { value: r.subject, wide: true }), F('body', 'textarea', { label: i.f('resolution') })]} /> }]}
    filters={[{ key: 'status', options: ['OPEN', 'IN_PROGRESS', 'RESOLVED'] }]} />
}

function Customer() {
  const { id } = useParams()
  const i = useI18n()
  const can = useCan()
  const [reveal, setReveal] = useState(false)
  const r = useApi(`/customers/${id}${reveal ? '?reveal=true' : ''}`)
  return (
    <Load of={r}>{c => (
      <Page title={c.display_name} sub={<><span className="mono">{c.number}</span> · {i.v(c.kind)} · {c.branch} <Status code={c.kyc_status} /> <Status code={c.risk_class}>{i.t('risk')}: {i.v(c.risk_class)}</Status>{c.pep && <> <Status tone="warn">PEP</Status></>}</>}
        actions={<>
          <FormButton label={i.t('editContact')} perm="customers.manage" method="PATCH" path={`/customers/${id}/contact`} fields={contact} initial={Object.fromEntries(['email', 'phone', 'street', 'postcode', 'city'].map(k => [k, c[k] ?? '']))} />
          <FormButton label={i.t('newCase')} perm="customers.service" path={`/customers/${id}/cases`} fields={[F('category', 'select', { options: ['COMPLAINT', 'ENQUIRY', 'CARD', 'PAYMENT', 'LOAN', 'TECHNICAL'] }), F('subject', 'text', { wide: true }), O('detail', 'textarea')]} />
          <FormButton label={i.t('grantAccess')} perm="customers.manage" path={`/customers/${id}/users`} fields={[F('username'), F('display_name', 'text', { value: c.display_name }), O('approver', 'bool')]} />
          <OpenAccount customer={c.id} />
        </>}>
        <Kpis><Kpi label={i.t('totalSavings')} value={i.money(c.totals?.deposits_pln)} /><Kpi label={i.t('totalDebt')} value={i.money(c.totals?.loans_pln)} /><Kpi label={i.t('nav_accounts')} value={i.num(c.accounts.length)} /><Kpi label={i.t('nav_loans')} value={i.num(c.loans.length)} /><Kpi label={i.f('kyc_next_review')} value={i.date(c.kyc_next_review)} /></Kpis>
        <Tabs tabs={[
          { key: 'holdings', label: i.t('holdings'), body: () => <>
            <Panel title={i.t('nav_accounts')}><Table rows={c.accounts} columns="number:iban product:loc role:val currency balance available status" link={a => `/accounts/${a.id}`} /></Panel>
            <Panel title={i.t('nav_loans')}><Table rows={c.loans} columns="number product:loc principal outstanding currency annual_rate:pct next_due next_amount:money days_past_due:num status" link={l => `/loans/${l.id}`} /></Panel>
            <Panel title={i.t('cards')}><Table rows={c.cards} columns={[{ key: 'kind', render: c => i.v(`CARD_${c.kind}`) }, { key: 'last4', render: x => `•••• ${x.last4}` }, 'embossed_name', 'expires_on', 'daily_limit:money', 'status']} /></Panel>
          </> },
          { key: 'profile', label: i.t('profile'), body: () => <Grid>
            <Panel title={i.t('personalData')} actions={can('customers.sensitive') && <button type="button" className="small" aria-pressed={reveal} onClick={() => setReveal(!reveal)}>{i.t(reveal ? 'hideNumbers' : 'showNumbers')}</button>}>
              {c.individual ? <Facts columns={1} data={c.individual} spec="first_name last_name birth_date pesel:mono id_doc_type:val id_doc_number:mono id_doc_expires:date nationality occupation monthly_income:pln monthly_obligations:pln" />
                : <Facts columns={1} data={c.company} spec="legal_name legal_form nip:mono krs:mono regon:mono pkd industry incorporated_on employees:num annual_revenue:pln" />}
            </Panel>
            <Panel title={i.t('contact')}><Facts columns={1} data={c} spec="email phone street postcode city country manager created_at" /></Panel>
            {c.beneficial_owners && <Panel title={i.t('beneficialOwners')}><Table rows={c.beneficial_owners} columns={['full_name', 'nationality', { key: 'share_pct', type: 'num', render: o => `${i.num(o.share_pct, 1)}%` }, 'pep:bool']} /></Panel>}
          </Grid> },
          { key: 'kyc', label: 'KYC', body: () => <Kyc id={c.id} reviews={c.kyc_reviews ?? c.reviews ?? []} /> },
          { key: 'finance', label: i.t('financialStatements'), show: c.kind === 'COMPANY' && can('corporate.view'), body: () => <Finance id={c.id} /> },
          { key: 'service', label: i.t('customerService'), body: () => <Service id={c.id} cases={c.cases} users={c.users} /> },
        ]} />
      </Page>
    )}</Load>
  )
}

export function Kyc({ id, reviews }: { id: number; reviews?: any[] }) {
  const i = useI18n()
  const can = useCan()
  const r = useApi(can('compliance.view') ? `/compliance/kyc/${id}/requirements` : null)
  return (
    <>
      {can('compliance.view') && <Load of={r}>{d => (
        <Grid>
          <Panel title={i.t('kycReview')}>
            {d.kyc_status === 'IN_REVIEW' ? <p>{i.t('kycWaiting')}</p> : can('compliance.operate') ? (
              <Form key={id} path={`/compliance/kyc/${id}/reviews`} submitLabel={i.t('submitForApproval')} fields={[...d.checklist.map((k: string) => O(k, 'bool', { label: i.v(k) })), F('proposed_risk', 'select', { options: ['LOW', 'MEDIUM', 'HIGH', 'PROHIBITED'], value: d.minimum_risk }), O('notes', 'textarea')]}
                transform={b => ({ checklist: Object.fromEntries(d.checklist.map((k: string) => [k, b[k]])), proposed_risk: b.proposed_risk, notes: b.notes })} />
            ) : <p>{i.t('kycNoPermission')}</p>}
          </Panel>
          <Panel title={i.t('riskFactors')}>
            <Facts columns={1} data={d} spec="kyc_status minimum_risk:val reasons:list" />
          </Panel>
        </Grid>
      )}</Load>}
      {r.data && <Panel title={i.t('screenings')}><Table rows={r.data.screenings} columns={['subject', 'listed_name', 'list_code', { key: 'score', type: 'num', render: s => i.pct(s.score, 0) }, 'status', 'created_at']} /></Panel>}
      {reviews && <Panel title={i.t('reviewHistory')}><Table rows={reviews} columns="due_diligence proposed_risk:val analyst decided_by notes status created_at decided_at" /></Panel>}
    </>
  )
}

function Finance({ id }: { id: number }) {
  const i = useI18n()
  const m = (n: string) => F(n, 'money')
  return <Load path={`/corporate/clients/${id}`}>{d => <Panel title={i.t('financialStatements')} actions={<FormButton label={i.t('add')} perm="customers.manage" path={`/customers/${id}/financials`} fields={[F('fiscal_year', 'int'), m('revenue'), m('ebitda'), m('net_profit'), m('total_assets'), m('total_debt'), m('equity'), m('debt_service')]} />}><FinancialTable rows={d.statements} /></Panel>}</Load>
}
export const FinancialTable = ({ rows }: { rows: any[] }) => <Table rows={rows} columns="fiscal_year revenue:pln ebitda:pln net_profit:pln total_assets:pln total_debt:pln equity:pln ebitda_margin:pct debt_to_ebitda:dec2 equity_ratio:pct dscr:dec2" />

function Service({ id, cases, users }: { id: number; cases: any[]; users: any[] }) {
  const i = useI18n()
  const can = useCan()
  const m = useApi(can('customers.service') ? `/customers/${id}/messages` : null)
  return (
    <>
      <Grid>
        <Panel title={i.t('cases')}><Table rows={cases ?? []} columns="subject category due_on status" /></Panel>
        <Panel title={i.t('onlineAccess')}><Table rows={users ?? []} columns="username display_name last_login_at status" /></Panel>
      </Grid>
      {can('customers.service') && <Panel title={i.t('messages')} actions={<FormButton label={i.t('writeMessage')} submitLabel={i.t('send')} path={`/customers/${id}/messages`} fields={[F('subject', 'text', { wide: true, max: 150 }), F('body', 'textarea', { max: 5000 })]} />}><Load of={m}>{d => <Messages rows={d} />}</Load></Panel>}
    </>
  )
}
export function Messages({ rows }: { rows: any[] }) {
  const i = useI18n()
  if (!rows.length) return <div className="empty">{i.t('nothingHere')}</div>
  return <>{rows.map(m => <article key={m.id} className={m.from_bank ? 'message bank' : 'message'}><header><b>{m.subject}</b><small>{m.from_bank ? 'Bank Polski' : i.t('customer')} · {i.time(m.sent_at)}</small></header><p>{m.body}</p></article>)}</>
}
