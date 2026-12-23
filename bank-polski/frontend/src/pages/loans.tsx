import { useState } from 'react'
import { Link, Route, Routes, useNavigate, useParams } from 'react-router-dom'
import { useI18n } from '../i18n'
import { request, useApi } from '../lib/api'
import { useCan } from '../lib/session'
import { Action, Grid, Kpi, Kpis, Load, Page, Panel, Status, Tabs } from '../ui/basics'
import { Chart, Meter } from '../ui/chart'
import { F, Form, FormButton, O, type Field } from '../ui/form'
import { Facts, List, Table, cols } from '../ui/table'

export default () => <Routes><Route index element={<Overview />} /><Route path="applications/:id" element={<Application />} /><Route path=":id" element={<Loan />} /></Routes>
const APPLICATION_STATUS = ['SUBMITTED', 'ASSESSED', 'IN_APPROVAL', 'APPROVED', 'DECLINED', 'DISBURSED', 'WITHDRAWN'] as const
const COLLATERAL = ['RESIDENTIAL', 'COMMERCIAL_PROPERTY', 'EQUIPMENT', 'RECEIVABLES', 'CASH', 'LAND'] as const

/** Fields of a credit application; companies give cash flows where persons give income. */
export function applicationFields(products: any[], company: (v: any) => boolean, i: ReturnType<typeof useI18n>): Field[] {
  const product = (v: any) => products.find(p => p.code === v.product_code)
  return [
    F('product_code', 'select', { options: products.map(p => [p.code, i.loc(p)]) }), F('amount', 'money', { hint: 'PLN' }), F('term_months', 'int'), F('repayment_type', 'select', { options: ['ANNUITY', 'DECREASING', 'BULLET'], value: 'ANNUITY', when: v => !product(v)?.revolving }),
    F('purpose', 'text', { wide: true }), F('monthly_income', 'money', { when: v => !company(v) }), O('monthly_obligations', 'money', { when: v => !company(v) }),
    F('annual_cash_flow', 'money', { when: company, hint: 'EBITDA' }), O('annual_debt_service', 'money', { when: company }),
    F('collateral_type', 'select', { options: COLLATERAL, when: v => !!product(v)?.secured }), F('collateral_value', 'money', { when: v => !!product(v)?.secured }), O('collateral_ref', 'text', { hint: i.t('collateralHint'), when: v => !!product(v)?.secured }),
  ]
}

function Overview() {
  const i = useI18n()
  const nav = useNavigate()
  const products = useApi('/lending/products').data ?? []
  const isCompany = (v: any) => products.find((p: any) => p.code === v.product_code)?.segment === 'CORPORATE'
  return (
    <Page title={i.t('nav_loans')} actions={products.length > 0 && <FormButton primary wide label={i.t('newApplication')} perm="lending.originate" path="/lending/applications" onDone={r => nav(`/loans/applications/${r.id}`)}
      fields={[F('customer_id', 'customer', { wide: true }), F('settlement_account_id', 'account', { wide: true, filter: { currency: 'PLN', status: 'ACTIVE' } }), ...applicationFields(products, isCompany, i)]} />}>
      <Tabs tabs={[
        { key: 'portfolio', label: i.t('portfolio'), body: () => <Portfolio /> },
        { key: 'applications', label: i.t('applications'), body: () => <List path="/lending/applications" search={i.t('findApplication')} link={r => `/loans/applications/${r.id}`} columns="reference customer product:loc amount currency term_months:num score:num rating pd recommendation:status status created_at" filters={[{ key: 'status', options: APPLICATION_STATUS }, { key: 'product', options: products.map((p: any) => [p.code, i.loc(p)]) }]} /> },
        { key: 'loans', label: i.t('activeLoans'), body: () => <Loans /> },
        { key: 'arrears', label: i.t('arrears'), body: () => <Loans arrears /> },
        { key: 'calculator', label: i.t('mortgageCalculator'), body: () => <Calculator /> },
        { key: 'products', label: i.t('products'), body: () => <Panel><Table rows={products} columns="code name:loc segment base_index margin max_amount:pln max_term:num max_ltv:pct lgd origination_fee:pct" /></Panel> },
      ]} />
    </Page>
  )
}

const Loans = ({ arrears }: { arrears?: boolean }) => {
  const i = useI18n()
  return <List path="/lending/loans" fixed={arrears ? { arrears: true } : {}} search={i.t('findLoan')} link={r => `/loans/${r.id}`} columns="number customer product:loc outstanding currency annual_rate:pct next_due overdue_amount days_past_due:num stage:num status"
    filters={[{ key: 'segment', options: ['CONSUMER', 'MORTGAGE', 'CORPORATE'] }, { key: 'stage', options: [['1', '1'], ['2', '2'], ['3', '3']] }, { key: 'status', options: ['ACTIVE', 'REPAID', 'WRITTEN_OFF'] }]} />
}

function Portfolio() {
  const i = useI18n()
  return (
    <Load path="/lending/portfolio">{d => (
      <>
        <Kpis><Kpi label={i.v('loan_portfolio')} value={i.compact(d.totals.outstanding, 'PLN')} /><Kpi label={i.t('activeLoans')} value={i.num(d.totals.loans)} /><Kpi label={i.f('avg_rate')} value={i.pct(d.totals.avg_rate)} /><Kpi label={i.v('npl')} value={i.money(d.totals.npl ?? 0)} /><Kpi label={i.v('allowance')} value={i.money(d.allowance)} /></Kpis>
        <Grid>
          <Panel title={i.t('byProduct')}><Table rows={d.by_product} columns="name:loc loans:num outstanding:pln avg_rate:pct" /></Panel>
          <Panel title={i.t('repaymentCalendar')}><Chart type="stacked" data={d.repayments} x="month" series={['principal', 'interest']} /></Panel>
          <Panel title={i.t('arrears')}><Table sortable={false} rows={d.arrears} columns={[{ key: 'bucket', label: i.f('days_past_due') }, { key: 'loans', type: 'num' }, 'outstanding:pln']} /></Panel>
          <Panel title={i.t('ifrsStages')}><Table sortable={false} rows={d.by_stage} columns={[{ key: 'stage', render: r => i.v(`STAGE_${r.stage}`) }, { key: 'loans', type: 'num' }, 'outstanding:pln']} /></Panel>
        </Grid>
      </>
    )}</Load>
  )
}

export function Schedule({ rows, paid }: { rows: any[]; paid?: boolean }) {
  const i = useI18n()
  const [all, setAll] = useState(false)
  return <><Table dense sortable={false} rows={all ? rows : rows.slice(0, 24)} columns={cols(`no:num due_date opening:pln principal:pln interest:pln total:pln closing:pln${paid ? ' paid_on status' : ''}`).map(c => (c.key === 'total' ? { ...c, render: r => i.amount(r.total ?? (Number(r.principal) + Number(r.interest)).toFixed(2)) } : c))} />{rows.length > 24 && !all && <p style={{ padding: '10px 0 0' }}><button type="button" onClick={() => setAll(true)}>{i.t('showAllRows', { n: rows.length })}</button></p>}</>
}

export function Calculator() {
  const i = useI18n()
  const [r, setR] = useState<any>(null)
  return (
    <>
      <Panel title={i.t('mortgageCalculator')}>
        <Form submitLabel={i.t('calculate')} submit={b => request('/lending/calculator/mortgage', 'POST', b)} onDone={setR}
          fields={[F('property_value', 'money', { value: '650000' }), F('down_payment', 'money', { value: '130000' }), F('years', 'int', { value: '25' }), F('margin', 'percent', { value: i.lang === 'pl' ? '2,10' : '2.10' }), O('base_rate', 'percent', { hint: i.t('baseRateHint') }), F('repayment_type', 'select', { options: ['ANNUITY', 'DECREASING'], value: 'ANNUITY' }), O('monthly_income', 'money'), O('monthly_obligations', 'money')]} />
      </Panel>
      {r && <>
        <Kpis><Kpi label={i.f('first_instalment')} value={i.money(r.summary.first_instalment)} /><Kpi label={i.f('last_instalment')} value={i.money(r.summary.last_instalment)} /><Kpi label={i.f('total_interest')} value={i.money(r.summary.total_interest)} /><Kpi label={i.f('rate')} value={i.pct(r.rate)} note={`WIBOR 3M ${i.pct(r.base_rate)}`} /><Kpi label="LTV" value={i.pct(r.ltv, 1)} />{r.dsti && <Kpi label="DSTI" value={i.pct(r.dsti, 1)} note={`${i.t('stressed')} ${i.pct(r.dsti_stressed, 1)}`} />}</Kpis>
        <Grid>
          <Panel title={i.t('rateScenarios')}><Table sortable={false} rows={r.scenarios} selected={s => s.shift_bp === 0} columns={[{ key: 'shift_bp', type: 'num', render: s => `${s.shift_bp > 0 ? '+' : ''}${i.num(s.shift_bp / 100, 2)} ${i.t('pp')}` }, 'rate', 'first_instalment:pln', 'total_interest:pln']} /></Panel>
          <Panel title={i.t('debtOverTime')}><Chart type="line" zero data={r.schedule.filter((_: any, n: number) => n % 6 === 0).map((s: any) => ({ date: s.due_date.slice(0, 7), closing: s.closing }))} x="date" series={['closing']} /></Panel>
        </Grid>
        <Panel title={i.t('schedule')}><Schedule rows={r.schedule} /></Panel>
        <p><small>{i.t('calculatorLegal')}</small></p>
      </>}
    </>
  )
}

function Application() {
  const { id } = useParams()
  const i = useI18n()
  const can = useCan()
  const metric = (k: string, x: any) => (k === 'instalment' || k === 'exposure_after' ? i.money(x) : ['rate', 'dsti', 'dsti_stressed', 'ltv', 'equity_ratio', 'exposure_to_own_funds'].includes(k) ? i.pct(x) : i.num(x, 2))
  return (
    <Load path={`/lending/applications/${id}`}>{a => {
      const s = a.assessments[0]
      return (
        <Page title={`${i.t('application')} ${a.reference}`} sub={<>{i.loc(a, 'product')} · {a.customer} <Status code={a.status} /></>} actions={<>
          {['SUBMITTED', 'ASSESSED'].includes(a.status) && <Action label={i.t(s ? 'assessAgain' : 'assess')} perm="lending.assess" primary={!s} path={`/lending/applications/${id}/assess`} />}
          {a.status === 'ASSESSED' && <Action primary label={i.t('submitForDecision')} perm="lending.assess" path={`/lending/applications/${id}/submit`} />}
          {a.status === 'APPROVED' && <Action primary label={i.t('disburse')} perm="lending.service" path={`/lending/applications/${id}/disburse`} confirm={i.t('disburseAsk', { amount: i.money(a.amount, a.currency) })} />}
        </>}>
          <div className="note">{i.t('humanDecision')}</div>
          <Kpis><Kpi label={i.f('amount')} value={i.money(a.amount, a.currency)} /><Kpi label={i.f('term_months')} value={i.num(a.term_months)} />{s && <><Kpi label={i.f('score')} value={i.num(s.score)} note={s.model_version} /><Kpi label={i.f('rating')} value={s.rating} note={`PD ${i.pct(s.pd)}`} /><Kpi label={i.f('recommendation')} value={<Status code={s.recommendation} />} note={i.t('modelOnly')} /></>}</Kpis>
          <Grid>
            <Panel title={i.t('application')}><Facts columns={1} data={a} spec={[{ key: 'customer', link: (r: any) => (can('customers.view') ? `/customers/${r.customer_id}` : null) }, 'purpose', 'repayment_type', ...(a.customer_kind === 'INDIVIDUAL' ? ['monthly_income:pln', 'monthly_obligations:pln'] : ['annual_cash_flow:pln', 'annual_debt_service:pln']), ...(a.collateral_type ? ['collateral_type:val', 'collateral_value:pln', 'collateral_ref:mono'] : []), 'created_at']} /></Panel>
            {a.decision && <Panel title={i.t('humanDecisionTitle')}><Facts columns={1} data={a.decision} spec="status required:num" /><Table rows={a.decision.votes} sortable={false} columns="user decision:status comment at:time" />{a.decision_reason && <p style={{ marginTop: 12 }}>{a.decision_reason}</p>}{a.loan_id && <p style={{ marginTop: 12 }}><Link to={`/loans/${a.loan_id}`}>{i.t('goToLoan')}</Link></p>}</Panel>}
          </Grid>
          {s && <Grid>
            <Panel title={i.t('scoreFactors')}><Table sortable={false} rows={s.factors} columns={[{ key: 'code', type: 'val', label: i.f('factor') }, { key: 'value', type: 'num', render: f => (['DSTI', 'LTV', 'EQUITY_RATIO'].includes(f.code) ? i.pct(f.value) : i.num(f.value, Number.isInteger(Number(f.value)) ? 0 : 2)) }, { key: 'points', type: 'num', render: f => `${f.points > 0 ? '+' : ''}${i.num(f.points)}` }]} /></Panel>
            <Panel title={i.t('metrics')}>
              <dl className="facts c1">{Object.entries(s.metrics).filter(([k]) => k !== 'bureau').map(([k, x]) => <div key={k}><dt>{i.f(k)}</dt><dd>{metric(k, x)}</dd></div>)}<div><dt>{i.f('bureau')}</dt><dd>{i.num(s.metrics.bureau.score)} · {i.v(s.metrics.bureau.source)}</dd></div></dl>
              {s.breaches.length > 0 && <Table sortable={false} rows={s.breaches} columns={[{ key: 'code', label: i.t('criteriaNotMet'), render: b => <Status tone="bad">{i.v(b.code)}</Status> }, ...(['value', 'limit'] as const).map(key => ({ key, type: 'num' as const, render: (b: any) => (b[key] === null ? '–' : b.code === 'INTERNAL_ARREARS' || b.code === 'DSCR_MIN' ? i.num(b[key], b.code === 'DSCR_MIN' ? 2 : 0) : i.pct(b[key])) }))]} />}
            </Panel>
          </Grid>}
        </Page>
      )
    }}</Load>
  )
}

function Loan() {
  const { id } = useParams()
  const i = useI18n()
  const can = useCan()
  return (
    <Load path={`/lending/loans/${id}`}>{l => {
      const repaid = 1 - Number(l.outstanding) / Number(l.principal || 1)
      return (
        <Page title={`${i.t('loan')} ${l.number}`} sub={<>{i.loc(l, 'product')} · {l.customer} <Status code={l.status} />{l.days_past_due > 0 && <> <Status tone="bad">{i.t('daysLate', { n: l.days_past_due })}</Status></>}</>} actions={l.status === 'ACTIVE' && <>
          {l.revolving && <FormButton primary label={i.t('drawdown')} perm="lending.service" path={`/lending/loans/${id}/draw`} fields={[F('amount', 'money', { hint: `${i.f('undrawn')}: ${i.money(l.undrawn, l.currency)}` })]} />}
          <FormButton label={i.t('prepay')} perm="lending.service" path={`/lending/loans/${id}/prepay`} note={i.t('prepayNote')} fields={[O('amount', 'money', { hint: i.t('prepayHint') })]} />
          <FormButton label={i.t('writeOff')} danger perm="lending.service" path={`/lending/loans/${id}/write-off`} fields={[F('reason', 'textarea')]} />
          <Link to={`/loans/applications/${l.application_id}`}>{i.t('application')}</Link>
        </>}>
          <Kpis><Kpi label={i.f('outstanding')} value={i.money(l.outstanding, l.currency)} /><Kpi label={i.f('principal')} value={i.money(l.principal, l.currency)} /><Kpi label={i.f('annual_rate')} value={i.pct(l.annual_rate)} note={l.base_index ? `${i.v(l.base_index)} ${i.pct(l.base_rate)} + ${i.pct(l.margin)}` : undefined} /><Kpi label={i.f('interest_accrued')} value={i.money(l.interest_accrued, l.currency)} /><Kpi label={i.f('stage')} value={l.stage} note={i.v(`STAGE_${l.stage}`)} /></Kpis>
          <Grid>
            <Panel title={i.t('details')}><Facts columns={1} data={l} spec={[{ key: 'customer', link: (r: any) => (can('customers.view') ? `/customers/${r.customer_id}` : null) }, 'settlement_account', 'start_date', 'maturity_date', 'repayment_type', 'term_months:num', ...(l.collateral_type ? ['collateral_type:val', 'collateral_value:pln', 'collateral_ref:mono'] : []), 'origination_pd:pct', 'current_pd:pct']} />{!l.revolving && <><Meter share={repaid} tone="good" label={i.t('repaidShare')} /><small>{i.t('repaidShare')}: {i.pct(repaid, 1)}</small></>}</Panel>
            <Panel title={i.t('provisions')}><Table rows={l.provisions} dense columns="run_date stage:num pd lgd ead:pln ecl:pln" /></Panel>
          </Grid>
          {l.schedule.length > 0 && <Panel title={i.t('schedule')}><Schedule rows={l.schedule} paid /></Panel>}
        </Page>
      )
    }}</Load>
  )
}
