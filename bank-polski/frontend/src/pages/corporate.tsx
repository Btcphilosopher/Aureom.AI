import { Link, Route, Routes, useParams } from 'react-router-dom'
import { useI18n } from '../i18n'
import { Action, Grid, Kpi, Kpis, Load, Page, Panel, Status, Tabs } from '../ui/basics'
import { Chart, Meter } from '../ui/chart'
import { CURRENCIES, F, FormButton, O, currency } from '../ui/form'
import { Facts, List, Table, cols } from '../ui/table'
import { FinancialTable } from './customers'

export default () => <Routes><Route index element={<Overview />} /><Route path=":id" element={<Client />} /></Routes>
const TRADE = ['LETTER_OF_CREDIT', 'GUARANTEE', 'INVOICE_FINANCING'] as const
const NEXT: Record<string, string> = { ORIGINATION: 'DUE_DILIGENCE', DUE_DILIGENCE: 'DEAL_STRUCTURING', DEAL_STRUCTURING: 'EXECUTION', EXECUTION: 'CLOSED' }

function Overview() {
  const i = useI18n()
  const company = F('customer_id', 'customer', { wide: true, filter: { kind: 'COMPANY' } })
  return (
    <Page title={i.t('nav_corporate')} actions={<>
      <FormButton primary wide label={i.t('newInstrument')} perm="corporate.operate" path="/corporate/trade" fields={[F('kind', 'select', { options: TRADE }), F('expires_on', 'date'), company, F('account_id', 'account', { wide: true }), F('counterparty'), F('counterparty_country', 'text', { value: 'PL', max: 2 }), F('amount', 'money'), currency(), F('fee_rate', 'percent', { value: i.lang === 'pl' ? '1,50' : '1.50' }), F('advance_pct', 'percent', { value: '80', when: v => v.kind === 'INVOICE_FINANCING' }), O('terms', 'textarea')]} />
      <FormButton label={i.t('newMandate')} perm="corporate.operate" path="/corporate/mandates" fields={[company, F('kind', 'select', { options: ['M_AND_A_ADVISORY', 'EQUITY_PARTICIPATION', 'MEZZANINE', 'CAPITAL_RAISING'] }), F('value_pln', 'money'), F('title', 'text', { wide: true }), F('fee_pct', 'percent', { value: '1' }), O('target_close', 'date')]} />
    </>}>
      <Tabs tabs={[
        { key: 'clients', label: i.t('companies'), body: () => <List path="/corporate/clients" search={i.t('findCustomer')} link={r => `/corporate/${r.id}`} columns={[...cols('number display_name nip:mono industry annual_revenue:pln deposits_pln loans_pln'), { key: 'trade_pln', type: 'pln', label: i.t('tradeFinance') }, ...cols('kyc_status risk_class')]} /> },
        { key: 'trade', label: i.t('tradeFinance'), body: () => <List path="/corporate/trade" filters={[{ key: 'kind', options: TRADE }, { key: 'status', options: ['IN_APPROVAL', 'ISSUED', 'DOCUMENTS_PRESENTED', 'PAID', 'EXPIRED', 'REJECTED'] }]}
          columns={['reference', 'kind', 'customer', 'counterparty', 'counterparty_country', 'amount', 'currency', 'fee_rate', 'issued_on', 'expires_on', 'status', { key: 'do', label: '', render: r => <div className="actions">
            {r.status === 'ISSUED' && r.kind === 'LETTER_OF_CREDIT' && <FormButton small label={i.t('presentDocuments')} perm="corporate.operate" path={`/corporate/trade/${r.id}/documents`} fields={[F('note', 'textarea')]} />}
            {(r.status === 'DOCUMENTS_PRESENTED' || (r.status === 'ISSUED' && r.kind !== 'LETTER_OF_CREDIT')) && <Action small label={i.t(r.kind === 'INVOICE_FINANCING' ? 'settle' : 'pay')} perm="corporate.approve" path={`/corporate/trade/${r.id}/pay`} confirm={i.t('payInstrumentAsk')} />}</div> }]} /> },
        { key: 'mandates', label: i.t('merchantBanking'), body: () => <Load path="/corporate/mandates">{d => <Panel><Table rows={d} columns={['title', 'customer', 'kind', 'value_pln', 'fee_pct:pct', { key: 'probability', type: 'pct' }, 'expected_fee:pln', 'target_close:date', 'stage:val', { key: 'do', label: '', render: r => NEXT[r.stage] && <div className="actions"><Action small label={i.v(NEXT[r.stage])} perm="corporate.operate" path={`/corporate/mandates/${r.id}/${NEXT[r.stage]}`} /><Action small danger label={i.v('ABANDONED')} perm="corporate.operate" path={`/corporate/mandates/${r.id}/ABANDONED`} confirm={i.t('abandonAsk')} /></div> }]} /></Panel>}</Load> },
      ]} />
    </Page>
  )
}

/** The dashboard of one company; also shown to the company itself. */
export function CompanyDashboard({ d, own }: { d: any; own?: boolean }) {
  const i = useI18n()
  const currencies = CURRENCIES.filter(c => d.accounts.some((a: any) => a.currency === c))
  return (
    <>
      <Kpis><Kpi label={i.t('totalFunds')} value={i.money(d.total_pln)} /><Kpi label={i.t('plannedPayments')} value={i.money(d.forecast_30d.payments)} /><Kpi label={i.t('plannedInstalments')} value={i.money(d.forecast_30d.instalments)} /><Kpi label={i.t('forecast30')} value={i.money(d.forecast_30d.projected_pln)} /><Kpi label={i.t('waitingForDecision')} value={i.num(d.pending.length)} /></Kpis>
      <Grid>
        <Panel title={i.t('cashFlowWeekly')}><Chart type="bar" data={d.cash_flow} x="week" series={['inflow', 'outflow']} /></Panel>
        <Panel title={i.t('fundsByCurrency')}><Table sortable={false} rows={currencies.map(c => ({ currency: c, balance: d.accounts.filter((a: any) => a.currency === c).reduce((s: number, a: any) => s + Number(a.balance), 0), balance_pln: d.accounts.filter((a: any) => a.currency === c).reduce((s: number, a: any) => s + Number(a.balance_pln), 0) }))} columns="currency balance balance_pln" /></Panel>
      </Grid>
      <Panel title={i.t('nav_accounts')}><Table rows={d.accounts} link={a => `/accounts/${a.id}`} columns="number:iban name currency balance available balance_pln matures_on:date" /></Panel>
      <Panel title={i.t('creditFacilities')}><Table rows={d.facilities} link={own ? undefined : f => `/loans/${f.id}`} columns={['number', 'name:loc', 'currency', { key: 'limit', type: 'money' }, 'drawn:money', 'available', { key: 'use', render: f => <Meter share={Number(f.drawn) / Number(f.limit || 1)} tone={Number(f.drawn) / Number(f.limit || 1) > 0.9 ? 'warn' : 'good'} label={i.t('limitUse')} /> }, 'annual_rate:pct', 'maturity_date', 'collateral_type:val', 'days_past_due:num']} /></Panel>
      <Panel title={i.t('tradeFinance')}><Table rows={d.trade} columns="reference kind counterparty amount currency issued_on expires_on status" /></Panel>
      <Panel title={i.t('financialStatements')}><FinancialTable rows={d.statements} /></Panel>
      <Grid>
        <Panel title={i.t('approvalRules')} actions={!own && <FormButton small label={i.t('addRule')} perm="corporate.approve" method="PUT" path={`/corporate/clients/${d.company.id}/policies`} fields={[F('from_amount_pln', 'money'), F('approvals', 'int')]} />}><Table sortable={false} rows={d.policies} columns="from_amount_pln approvals:num" /></Panel>
        <Panel title={i.t('signatories')}><Table rows={d.signatories} columns="display_name roles:list" /></Panel>
      </Grid>
      {d.pending.length > 0 && <Panel title={i.t('waitingForDecision')}><Table rows={d.pending} columns="title amount_pln required:num requested_at" link={own ? () => '/approvals' : undefined} /></Panel>}
    </>
  )
}

function Client() {
  const { id } = useParams()
  const i = useI18n()
  return (
    <Load path={`/corporate/clients/${id}`}>{d => (
      <Page title={d.company.display_name} sub={<>{d.company.legal_form} · NIP <span className="mono">{d.company.nip}</span> · KRS <span className="mono">{d.company.krs}</span> <Status code={d.company.kyc_status} /> <Status code={d.company.risk_class}>{i.t('risk')}: {i.v(d.company.risk_class)}</Status></>} actions={<Link to={`/customers/${id}`}>{i.t('customerProfile')}</Link>}>
        <Panel title={i.t('companyData')}><Facts columns={3} data={d.company} spec="legal_name regon:mono pkd industry incorporated_on employees:num annual_revenue:pln" /></Panel>
        <CompanyDashboard d={d} />
        {d.mandates.length > 0 && <Panel title={i.t('merchantBanking')}><Table rows={d.mandates} columns="title kind value_pln stage:val target_close:date" /></Panel>}
      </Page>
    )}</Load>
  )
}
