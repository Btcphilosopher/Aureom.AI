import { useState } from 'react'
import { Link, Navigate, Route, Routes, useNavigate, useParams } from 'react-router-dom'
import { useI18n } from '../i18n'
import { useApi, useSend } from '../lib/api'
import { useCan } from '../lib/session'
import Approvals from '../pages/approvals'
import { CardActions, StatementPage, Statements, Transactions } from '../pages/accounts'
import { CompanyDashboard } from '../pages/corporate'
import { Messages } from '../pages/customers'
import { Exchange } from '../pages/fx'
import { Calculator, Schedule, applicationFields } from '../pages/loans'
import { PAYMENT_STATUS } from '../pages/payments'
import { BatchForm, transferFields } from '../pages/transfers'
import { Action, ErrorNote, Grid, Kpi, Kpis, Load, Modal, Page, Panel, Status, Tabs, useToast } from '../ui/basics'
import { Chart } from '../ui/chart'
import { F, Form, FormButton, O, currency, type Field } from '../ui/form'
import { Facts, List, Table } from '../ui/table'

export default function Portal() {
  const o = useApi('/portal/overview')
  return (
    <Load of={o}>{d => (
      <Routes>
        <Route path="/" element={<Overview d={d} />} />
        <Route path="/accounts/:id" element={<Account d={d} />} />
        <Route path="/accounts/:id/statement" element={<StatementPage base="/portal/accounts" />} />
        <Route path="/company" element={<Company />} />
        <Route path="/transfers" element={<Transfers d={d} />} />
        <Route path="/payments" element={<Payments />} />
        <Route path="/savings" element={<Savings d={d} />} />
        <Route path="/loans" element={<Loans d={d} />} />
        <Route path="/cards" element={<Cards d={d} />} />
        <Route path="/approvals" element={<Approvals />} />
        <Route path="/messages" element={<Inbox />} />
        <Route path="/profile" element={<Profile d={d} />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    )}</Load>
  )
}

type Props = { d: any }
/** The customer's own accounts as a choice. */
function useAccounts(d: any) {
  const i = useI18n()
  return (name: string, keep: (a: any) => boolean = () => true, more: Partial<Field> = {}): Field => {
    const own = d.accounts.filter((a: any) => a.status === 'ACTIVE' && keep(a))
    return F(name, 'select', { numeric: true, wide: true, options: own.map((a: any) => [a.id, `${i.loc(a, 'product')} · ${i.iban(a.number)} · ${i.money(a.available, a.currency)}`]), value: own[0]?.id ?? '', ...more })
  }
}
const pays = (a: any) => ['CURRENT', 'BUSINESS'].includes(a.family)

const Tile = ({ a }: { a: any }) => {
  const i = useI18n()
  return <Link to={`/accounts/${a.id}`} className={`account ${a.family}`}><span>{i.loc(a, 'product')}</span><strong>{i.money(a.balance, a.currency)}</strong>{a.family === 'CREDIT_CARD' && <small>{i.t('owed')}</small>}<small className="mono">{i.iban(a.number)}</small><small>{i.f('available')}: {i.money(a.available, a.currency)}{a.role !== 'OWNER' && ` · ${i.v(a.role)}`}</small></Link>
}
const Signed = ({ r }: { r: any }) => { const i = useI18n(); return <span>{r.side === 'D' ? '−' : '+'}{i.money(r.amount, r.currency)}</span> }

function Overview({ d }: Props) {
  const i = useI18n()
  const can = useCan()
  return (
    <Page title={i.t('welcome', { name: d.customer.display_name })} actions={<>{d.accounts.some((a: any) => a.family === 'CURRENT') && <Blik d={d} />}{can('portal.pay') && <Link to="/transfers"><button type="button" className="primary" tabIndex={-1}>{i.t('newTransfer')}</button></Link>}</>}>
      {d.customer.kyc_status !== 'VERIFIED' && <div className="note">{i.t('kycPending')}</div>}
      <Kpis><Kpi label={i.t('totalSavings')} value={i.money(d.totals.deposits_pln)} /><Kpi label={i.t('totalDebt')} value={i.money(d.totals.loans_pln)} /></Kpis>
      <div className="accounts">{d.accounts.filter((a: any) => a.status !== 'CLOSED').map((a: any) => <Tile key={a.id} a={a} />)}</div>
      <Grid>
        <Panel title={i.t('recentTransactions')}><Table sortable={false} rows={d.recent ?? []} columns={['booking_date', 'description', { key: 'amount', type: 'num', render: r => <Signed r={r} /> }]} /></Panel>
        <div>
          <Panel title={i.t('fundsOverTime')}><Chart type="line" data={d.balance_history ?? []} x="date" series={['balance']} /></Panel>
          <Panel title={i.t('scheduledPayments')}><Table sortable={false} rows={d.upcoming ?? []} columns="execute_on creditor_name amount currency status" /></Panel>
        </div>
      </Grid>
      {d.loans.length > 0 && <Panel title={i.t('p_loans')}><Table rows={d.loans} columns="product:loc outstanding currency next_due next_amount:money status" link={() => '/loans'} /></Panel>}
    </Page>
  )
}

function Blik({ d }: Props) {
  const i = useI18n()
  const account = useAccounts(d)('account_id', a => a.family === 'CURRENT' && a.currency === 'PLN')
  const { run } = useSend()
  const [code, setCode] = useState<any>(null)
  const [error, setError] = useState<unknown>(null)
  const show = async () => { setError(null); try { setCode(await run(`/portal/blik/code?account_id=${account.value}`)) } catch (e) { setCode({}); setError(e) } }
  return (
    <>
      <button type="button" onClick={show}>{i.t('blikCode')}</button>
      {code && <Modal title={i.t('blikCode')} onClose={() => setCode(null)}><ErrorNote error={error} />{code.code && <><p className="big-code">{code.code.slice(0, 3)} {code.code.slice(3)}</p><p style={{ textAlign: 'center' }}>{i.t('blikValid', { until: i.time(code.expires_at) })}</p></>}</Modal>}
    </>
  )
}

function Account({ d }: Props) {
  const { id } = useParams()
  const i = useI18n()
  const nav = useNavigate()
  const a = d.accounts.find((x: any) => x.id === Number(id))
  if (!a) return <Navigate to="/" replace />
  return (
    <Page title={i.loc(a, 'product')} sub={<><span className="mono">{i.iban(a.number)}</span> <Status code={a.status} /></>} actions={a.family === 'TERM_DEPOSIT' && a.status === 'ACTIVE' && <Action danger label={i.t('breakDeposit')} path={`/portal/accounts/${id}/break`} confirm={i.t('breakDepositAsk')} onDone={() => nav('/savings')} />}>
      <Kpis><Kpi label={i.f('balance')} value={i.money(a.balance, a.currency)} /><Kpi label={i.f('available')} value={i.money(a.available, a.currency)} /><Kpi label={i.f('held')} value={i.money(a.held, a.currency)} /><Kpi label={i.f('interest_rate')} value={i.pct(a.interest_rate)} />{a.matures_on && <Kpi label={i.f('matures_on')} value={i.date(a.matures_on)} />}</Kpis>
      <Tabs tabs={[{ key: 'history', label: i.t('transactions'), body: () => <Transactions base={`/portal/accounts/${id}`} /> }, { key: 'statements', label: i.t('statements'), body: () => <Statements account={{ ...a, statements: [] }} base="/accounts" /> }]} />
    </Page>
  )
}

const Company = () => <Load path="/portal/company">{d => <Page title={d.company.display_name} sub={`NIP ${d.company.nip} · KRS ${d.company.krs}`}><CompanyDashboard d={d} own /></Page>}</Load>

function Transfers({ d }: Props) {
  const i = useI18n()
  const nav = useNavigate()
  const toast = useToast()
  const can = useCan()
  const pick = useAccounts(d)
  const from = pick('debtor_account_id', pays)
  const fields = transferFields(i, from)
  const sent = (r: any) => { toast(i.v(r.status)); nav('/payments') }
  const company = d.customer.kind === 'COMPANY'
  if (!can('portal.pay')) return <Page title={i.t('p_transfers')}><div className="empty">{i.t('noPermission')}</div></Page>
  return (
    <Page title={i.t('p_transfers')} sub={company ? i.t('companyApprovalNote') : undefined}>
      <Tabs tabs={[
        { key: 'domestic', label: i.t('domestic'), body: () => <Panel><Form fields={fields.domestic} path="/portal/transfers" transform={b => ({ ...b, currency: 'PLN' })} submitLabel={i.t('sendPayment')} onDone={sent} /></Panel> },
        { key: 'own', label: i.t('betweenOwn'), body: () => <Panel><Form path="/portal/transfers" submitLabel={i.t('sendPayment')} onDone={sent} fields={[from, F('to', 'select', { wide: true, options: d.accounts.filter((a: any) => a.status === 'ACTIVE' && a.currency === 'PLN' && ['CURRENT', 'SAVINGS', 'BUSINESS', 'CREDIT_CARD'].includes(a.family)).map((a: any) => [a.number, `${i.loc(a, 'product')} · ${i.iban(a.number)}`]) }), F('amount', 'money'), F('title', 'text', { value: i.t('ownTransfer') })]} transform={({ to, ...b }) => ({ ...b, creditor_iban: to, creditor_name: d.customer.display_name, currency: 'PLN' })} /></Panel> },
        { key: 'phone', label: 'BLIK', show: !company, body: () => <Panel title={i.t('blikPhone')}><Form path="/portal/blik/phone" submitLabel={i.t('sendPayment')} onDone={sent} fields={[pick('account_id', a => a.family === 'CURRENT' && a.currency === 'PLN'), F('phone', 'text', { hint: '+48500000002', max: 12 }), F('name', 'text', { label: i.f('creditor_name') }), F('amount', 'money'), F('title', 'text', { value: i.t('blikPhone') })]} /></Panel> },
        { key: 'sepa', label: 'SEPA', body: () => <Panel><Form fields={fields.sepa} path="/portal/transfers" transform={b => ({ ...b, currency: 'EUR', rail: 'SEPA' })} submitLabel={i.t('sendPayment')} onDone={sent} /></Panel> },
        { key: 'swift', label: 'SWIFT', body: () => <Panel><Form fields={fields.swift} path="/portal/transfers" submitLabel={i.t('sendPayment')} onDone={sent} /></Panel> },
        { key: 'tax', label: i.t('taxPayment'), body: () => <Panel><Form fields={fields.tax} path="/portal/tax" submitLabel={i.t('sendPayment')} onDone={sent} /></Panel> },
        { key: 'standing', label: i.t('standingOrder'), body: () => <Panel><Form fields={fields.standing} path="/portal/standing-orders" onDone={() => { toast(i.t('done')); nav('/payments?tab=standing') }} /></Panel> },
        { key: 'batch', label: i.t('batchFile'), show: company, body: () => <BatchForm fields={fields.batch} path="/portal/batches" /> },
        { key: 'exchange', label: i.t('exchange'), body: () => <Panel title={i.t('exchange')}><Exchange sell={{ ...pick('sell_account_id'), wide: false }} buy={{ ...pick('buy_account_id', a => a.currency !== 'PLN'), wide: false }} /></Panel> },
      ]} />
    </Page>
  )
}

function Payments() {
  const i = useI18n()
  return (
    <Page title={i.t('p_payments')}>
      <Tabs tabs={[
        { key: 'list', label: i.t('p_payments'), body: () => <List path="/portal/payments" filters={[{ key: 'status', options: PAYMENT_STATUS }]} columns={['execute_on', 'reference', 'creditor_name', 'title', 'amount', 'currency', 'fee', 'rail', 'status', { key: 'do', label: '', render: r => ['SCHEDULED', 'PENDING_APPROVAL'].includes(r.status) && <Action small danger label={i.t('cancelPayment')} path={`/portal/payments/${r.id}/cancel`} confirm={i.t('cancelPaymentAsk')} /> }]} /> },
        { key: 'standing', label: i.t('standingOrders'), body: () => <Panel><Load path="/portal/standing-orders">{d => <Table rows={d} columns={['creditor_name', 'title', 'amount', 'currency', 'frequency', 'next_run', 'status', { key: 'do', label: '', render: r => r.status !== 'ENDED' && <Action small danger label={i.t('end')} path={`/portal/standing-orders/${r.id}/cancel`} confirm={i.t('endOrderAsk')} /> }]} />}</Load></Panel> },
        { key: 'mandates', label: i.t('directDebits'), body: () => <Panel><Load path="/portal/mandates">{d => <Table rows={d} columns={['creditor_name', 'reference', 'max_amount:pln', 'signed_on', 'status', { key: 'do', label: '', render: r => r.status === 'ACTIVE' && <Action small danger label={i.t('revoke')} path={`/portal/mandates/${r.id}/revoke`} confirm={i.t('revokeAsk')} /> }]} />}</Load></Panel> },
      ]} />
    </Page>
  )
}

function useProducts(d: any) {
  const products = useApi('/accounts/products').data ?? []
  const audience = d.customer.kind === 'COMPANY' ? 'COMPANY' : 'INDIVIDUAL'
  return products.filter((p: any) => p.active !== false && [audience, 'BOTH'].includes(p.audience))
}

function Savings({ d }: Props) {
  const i = useI18n()
  const pick = useAccounts(d)
  const products = useProducts(d)
  const deposits = products.filter((p: any) => p.family === 'TERM_DEPOSIT')
  const accounts = products.filter((p: any) => ['CURRENT', 'SAVINGS', 'BUSINESS'].includes(p.family))
  const mine = d.accounts.filter((a: any) => a.status !== 'CLOSED' && ['SAVINGS', 'TERM_DEPOSIT'].includes(a.family))
  return (
    <Page title={i.t('p_savings')} actions={products.length > 0 && <>
      <FormButton primary label={i.t('openDeposit')} path="/portal/accounts" fields={[F('product_code', 'select', { wide: true, options: deposits.map((p: any) => [p.code, `${i.loc(p)} · ${i.pct(p.interest_rate)}`]) }), pick('funding_account_id', a => pays(a) && a.currency === 'PLN'), F('amount', 'money', { hint: 'PLN' }), F('maturity_action', 'select', { options: ['PAY_OUT', 'ROLL_OVER'], value: 'PAY_OUT' })]} />
      <FormButton label={i.t('openAccount')} path="/portal/accounts" fields={[F('product_code', 'select', { wide: true, options: accounts.map((p: any) => [p.code, `${i.loc(p)} · ${i.pct(p.interest_rate)}`]) }), currency(), O('name', 'text', { max: 60 })]} />
    </>}>
      {mine.length ? <div className="accounts">{mine.map((a: any) => <Tile key={a.id} a={a} />)}</div> : <div className="empty">{i.t('nothingHere')}</div>}
      <Panel title={i.t('offer')}><Table rows={[...deposits, ...accounts]} columns="name:loc family:val interest_rate:pct term_months:num min_opening:money monthly_fee:money" /></Panel>
    </Page>
  )
}

function Loans({ d }: Props) {
  const i = useI18n()
  const pick = useAccounts(d)
  const company = d.customer.kind === 'COMPANY'
  const products = (useApi('/lending/products').data ?? []).filter((p: any) => (p.segment === 'CORPORATE') === company)
  const apps = useApi('/portal/loan-applications')
  const [open, setOpen] = useState<any>(null)
  return (
    <Page title={i.t('p_loans')} actions={products.length > 0 && <FormButton primary wide label={i.t('applyForLoan')} path="/portal/loan-applications" note={i.t('applyNote')} fields={[...applicationFields(products, () => company, i), pick('settlement_account_id', a => pays(a) && a.currency === 'PLN')]} />}>
      <Tabs tabs={[
        { key: 'mine', label: i.t('p_loans'), body: () => <>
          <Panel title={i.t('activeLoans')}><Table rows={d.loans} onRow={setOpen} columns="number product:loc principal outstanding currency annual_rate:pct next_due next_amount:money maturity_date status" /></Panel>
          <Panel title={i.t('applications')}><Load of={apps}>{x => <Table rows={x} columns="reference name:loc amount currency term_months:num created_at status decision_reason" />}</Load></Panel>
        </> },
        { key: 'calculator', label: i.t('mortgageCalculator'), show: !company, body: () => <Calculator /> },
      ]} />
      {open && <Modal wide title={`${i.t('schedule')} · ${open.number}`} onClose={() => setOpen(null)}><Load path={`/portal/loans/${open.id}/schedule`}>{x => <Schedule rows={Array.isArray(x) ? x : x.schedule} paid />}</Load></Modal>}
    </Page>
  )
}

function Cards({ d }: Props) {
  const i = useI18n()
  const [open, setOpen] = useState<any>(null)
  return (
    <Page title={i.t('p_cards')} actions={d.customer.kind === 'INDIVIDUAL' && <FormButton primary label={i.t('requestCreditCard')} path="/portal/cards" note={i.t('applyNote')} fields={[F('limit', 'money', { hint: 'PLN', wide: true })]} />}>
      <Panel><Table rows={d.cards} onRow={setOpen} columns={[{ key: 'last4', label: i.f('number'), render: c => `•••• ${c.last4}` }, { key: 'kind', render: c => i.v(`CARD_${c.kind}`) }, 'embossed_name', 'expires_on', 'daily_limit:money', 'online_enabled:bool', 'contactless_enabled:bool', 'status', { key: 'do', label: '', render: c => <div className="actions">
        {c.status === 'ACTIVE' && <FormButton small label={i.t('settings')} method="PUT" path={`/portal/cards/${c.id}/settings`} fields={[F('daily_limit', 'money', { wide: true, value: c.daily_limit }), O('online_enabled', 'bool', { value: c.online_enabled }), O('contactless_enabled', 'bool', { value: c.contactless_enabled })]} />}
        <CardActions card={c} base="/portal/cards" /></div> }]} /></Panel>
      {open && <Panel title={`${i.t('transactions')} · •••• ${open.last4}`}><Load path={`/portal/cards/${open.id}/transactions`}>{x => <Table rows={x} columns="booked_on merchant channel amount currency status" />}</Load></Panel>}
    </Page>
  )
}

function Inbox() {
  const i = useI18n()
  return (
    <Page title={i.t('p_messages')} actions={<FormButton primary label={i.t('writeMessage')} submitLabel={i.t('send')} path="/portal/messages" fields={[F('subject', 'text', { wide: true, max: 140 }), F('body', 'textarea', { max: 4000 })]} />}>
      <Panel><Load path="/portal/messages">{d => <Messages rows={d} />}</Load></Panel>
    </Page>
  )
}

function Profile({ d }: Props) {
  const i = useI18n()
  return (
    <Load path="/portal/profile">{p => (
      <Page title={i.t('p_profile')} sub={<><span className="mono">{p.number}</span> <Status code={p.kyc_status} /></>}>
        <Grid>
          <Panel title={i.t('personalData')}>{p.individual ? <Facts columns={1} data={p.individual} spec="first_name last_name birth_date pesel:mono id_doc_type:val id_doc_number:mono id_doc_expires:date occupation" /> : <Facts columns={1} data={p.company ?? p} spec="legal_name legal_form nip:mono krs:mono regon:mono industry" />}</Panel>
          <Panel title={i.t('contact')}><Facts columns={1} data={p} spec="email phone street postcode city branch manager" /><p style={{ marginTop: 10 }}><small>{i.t('changeDataHint')}</small></p></Panel>
        </Grid>
        <Panel title={i.t('thirdParties')}><p>{i.t('thirdPartiesHint')}</p><Load path="/portal/consents">{c => <Table rows={c} columns={['tpp_name', 'scope', { key: 'account_ids', label: i.t('nav_accounts'), render: r => r.account_ids.map((x: number) => i.iban(d.accounts.find((a: any) => a.id === x)?.number)).join(', ') }, 'granted_at', 'expires_at', 'revoked_at', { key: 'do', label: '', render: r => !r.revoked_at && <Action small danger label={i.t('revoke')} path={`/portal/consents/${r.id}/revoke`} confirm={i.t('revokeConsentAsk')} /> }]} />}</Load></Panel>
      </Page>
    )}</Load>
  )
}
