import { useState } from 'react'
import { useI18n } from '../i18n'
import { request } from '../lib/api'
import { Grid, Kpi, Kpis, Load, Page, Panel, Status, Tabs } from '../ui/basics'
import { Chart, Meter } from '../ui/chart'
import { F, Form, FormButton, currency } from '../ui/form'
import { List, Table } from '../ui/table'

export default function Treasury() {
  const i = useI18n()
  const irs = (v: any) => v.kind === 'IRS'
  return (
    <Page title={i.t('nav_treasury')} sub={i.t('treasurySub')} actions={
      <FormButton primary label={i.t('newDeal')} perm="treasury.deal" path="/treasury/deals" transform={b => ({ ...b, ...(b.pay_fixed ? { pay_fixed: b.pay_fixed === 'PAY_FIXED' } : {}) })}
        fields={[F('kind', 'select', { options: ['MM_PLACEMENT', 'MM_BORROWING', 'NBP_BILL', 'IRS'] }), F('counterparty_id', 'select', { numeric: true, from: '/treasury/counterparties', as: r => [r.id, `${r.name} (${r.rating})`] }), F('notional', 'money'), currency(), F('rate', 'percent'), F('floating_index', 'select', { options: ['WIBOR3M', 'WIBOR6M', 'POLSTR', 'EURIBOR3M'], when: irs }), F('pay_fixed', 'select', { label: i.f('direction'), options: ['PAY_FIXED', 'RECEIVE_FIXED'], when: irs }), F('start_date', 'date'), F('maturity_date', 'date')]} />}>
      <Tabs tabs={[
        { key: 'position', label: i.t('position'), body: () => <Position /> },
        { key: 'ladder', label: i.t('maturityLadder'), body: () => <Ladder /> },
        { key: 'deals', label: i.t('deals'), body: () => <List path="/treasury/deals" columns={['reference', 'kind', 'counterparty', 'notional', 'currency', 'rate', 'start_date', 'maturity_date', { key: 'accrued', type: 'money' }, { key: 'fair_value', type: 'money' }, 'status']} filters={[{ key: 'kind', options: ['MM_PLACEMENT', 'MM_BORROWING', 'NBP_BILL', 'IRS'] }, { key: 'status', options: ['IN_APPROVAL', 'ACTIVE', 'MATURED', 'REJECTED'] }]} /> },
        { key: 'rates', label: i.t('interestRateRisk'), body: () => <RateRisk path="/treasury/interest-rate-risk" /> },
        { key: 'curves', label: i.t('curves'), body: () => <Curves /> },
        { key: 'counterparties', label: i.t('counterparties'), body: () => <Load path="/treasury/counterparties">{d => <Panel><Table rows={d} columns={['name', 'bic:mono', 'country', 'rating', 'risk_weight:pct', 'limit_pln', 'used:pln', { key: 'share', label: i.t('limitUse'), render: r => { const s = Number(r.used) / Number(r.limit_pln || 1); return <><Meter share={s} tone={s > 1 ? 'bad' : s > 0.8 ? 'warn' : 'good'} label={i.t('limitUse')} /><small>{i.pct(s, 0)}</small></> } }]} /></Panel>}</Load> },
        { key: 'scenario', label: i.t('scenarios'), body: () => <Scenario /> },
      ]} />
    </Page>
  )
}

function Position() {
  const i = useI18n()
  return (
    <Load path="/treasury/overview" options={{ refetchInterval: 60_000 }}>{d => (
      <>
        <Kpis>
          <Kpi label={i.v('available_liquidity')} value={i.compact(d.available_liquidity, 'PLN')} /><Kpi label={i.v('customer_deposits')} value={i.compact(d.total_deposits, 'PLN')} /><Kpi label={i.v('total_lending')} value={i.compact(d.total_lending, 'PLN')} />
          <Kpi label="LCR" value={i.pct(d.liquidity.lcr, 0)} tone={d.liquidity.lcr >= 1 ? 'good' : 'bad'} note="min. 100%" /><Kpi label="NSFR" value={i.pct(d.liquidity.nsfr, 0)} tone={d.liquidity.nsfr >= 1 ? 'good' : 'bad'} note="min. 100%" /><Kpi label={i.v('loan_to_deposit')} value={i.pct(d.liquidity.loan_to_deposit, 0)} />
        </Kpis>
        <Grid>
          <Panel title={i.t('fundsHistory')}><Chart type="line" data={d.history} x="date" series={['deposits', 'loans', 'cash']} /></Panel>
          <Panel title={i.t('liquidAssets')}><Table sortable={false} rows={['cash', 'nbp_account', 'nostro', 'interbank_placed', 'nbp_bills', 'securities', 'interbank_borrowed'].map(k => ({ line: k, amount: d[k] }))} columns="line:val amount:pln" /></Panel>
        </Grid>
        <Panel title={i.t('comingMaturities')}><Table rows={d.maturities} columns="reference kind name notional currency rate maturity_date" /></Panel>
      </>
    )}</Load>
  )
}

function Ladder() {
  const i = useI18n()
  const [behavioural, set] = useState(true)
  return (
    <Load path={`/treasury/ladder?behavioural=${behavioural}`}>{d => (
      <>
        <div className="filters" style={{ paddingInline: 0 }}><label className="check"><input type="checkbox" checked={behavioural} onChange={e => set(e.target.checked)} /><span>{i.t('behavioural', { share: i.pct(d.core_share, 0) })}</span></label></div>
        <Kpis><Kpi label={i.v('funding_requirement_30d')} value={i.money(d.funding_requirement_30d)} tone={Number(d.funding_requirement_30d) > 0 ? 'warn' : 'good'} note={i.t(Number(d.funding_requirement_30d) > 0 ? 'fundingNeeded' : 'fundingCovered')} /></Kpis>
        <Grid><Panel title={i.v('liquidity_gap')}><Chart type="bar" data={d.rows} x="bucket" series={['gap']} /></Panel><Panel title={i.t('cumulativeGap')}><Chart type="bar" data={d.rows} x="bucket" series={['cumulative']} /></Panel></Grid>
        <Panel title={i.t('maturityLadder')}><Table sortable={false} rows={d.rows} columns="bucket:val liquid:pln loans:pln securities:pln interbank_assets:pln inflow:pln deposits:pln interbank_liabilities:pln bonds_issued:pln outflow:pln gap:pln cumulative:pln" /></Panel>
      </>
    )}</Load>
  )
}

export function RateRisk({ path }: { path: string }) {
  const i = useI18n()
  return (
    <Load path={path}>{d => (
      <>
        <Panel title={i.v('repricing_gap')}><Chart type="bar" data={d.buckets} x="bucket" series={['gap']} /></Panel>
        <Grid>
          <Panel title={i.t('repricing')}><Table sortable={false} rows={d.buckets} columns="bucket:val assets:pln liabilities:pln gap:pln" /></Panel>
          <Panel title={i.t('rateShifts')}><Table sortable={false} rows={d.shifts} columns={[{ key: 'bp', type: 'num', label: i.f('rate_bp') }, 'eve:pln', 'eve_ratio:pct', 'nii:pln']} /></Panel>
        </Grid>
      </>
    )}</Load>
  )
}

function Curves() {
  const i = useI18n()
  return (
    <Load path="/treasury/curves">{(d: any[]) => {
      const names = [...new Set(d.map(r => r.curve))]
      const tenor = (n: number) => (n < 30 ? `${n} ${i.t('daysShort')}` : n < 365 ? `${Math.round(n / 30)} ${i.t('monthsShort')}` : `${Math.round(n / 365)} ${i.t('yearsShort')}`)
      return <Grid>{names.map(c => <Panel key={c} title={i.v(c)}><Chart type="line" unit="RATIO" zero data={d.filter(r => r.curve === c).sort((a, b) => a.tenor_days - b.tenor_days).map(r => ({ tenor: tenor(r.tenor_days), rate: Number(r.rate) }))} x="tenor" series={['rate']} /></Panel>)}</Grid>
    }}</Load>
  )
}

export function ScenarioResult({ r }: { r: any }) {
  const i = useI18n()
  return (
    <>
      <Kpis><Kpi label={i.t('totalEffect')} value={i.money(r.total)} /><Kpi label={i.v('own_funds')} value={i.compact(r.own_funds_after, 'PLN')} previous={r.own_funds_before} now={r.own_funds_after} good="up" /><Kpi label={i.v('capital_ratio')} value={i.pct(r.capital_ratio_after)} note={`${i.t('before')} ${i.pct(r.capital_ratio_before)}`} /><Kpi label="LCR" value={i.pct(r.lcr_after, 0)} note={`${i.t('before')} ${i.pct(r.lcr_before, 0)}`} /><Kpi label={i.t('result')} value={<Status tone={r.passes ? 'good' : 'bad'}>{i.t(r.passes ? 'limitsKept' : 'limitsBroken')}</Status>} /></Kpis>
      <Panel title={i.t('effects')}><Chart type="hbar" data={r.effects.filter((e: any) => e.amount)} x="effect" series={['amount']} /></Panel>
    </>
  )
}

function Scenario() {
  const i = useI18n()
  const [r, setR] = useState<any>(null)
  return (
    <>
      <Panel title={i.t('scenarioAnalysis')}><Form submitLabel={i.t('calculate')} submit={b => request('/treasury/scenario', 'POST', { ...b, fx_pct: Number(b.fx_pct), runoff_pct: Number(b.runoff_pct) })} onDone={setR} fields={[F('rate_bp', 'int', { value: '200' }), F('fx_pct', 'decimal', { value: '10' }), F('runoff_pct', 'decimal', { value: '15' })]} /></Panel>
      {r && <ScenarioResult r={r} />}
    </>
  )
}
