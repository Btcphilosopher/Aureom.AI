import { useState } from 'react'
import { useI18n } from '../i18n'
import { request } from '../lib/api'
import { useMe } from '../lib/session'
import { Action, Grid, Kpi, Kpis, Load, Page, Panel, Status, Tabs, type Tone } from '../ui/basics'
import { Chart, Meter } from '../ui/chart'
import { F, Form, FormButton, O } from '../ui/form'
import { Table } from '../ui/table'
import { RateRisk, ScenarioResult } from './treasury'

const CATEGORIES = ['INTERNAL_FRAUD', 'EXTERNAL_FRAUD', 'EMPLOYMENT', 'CLIENTS_PRODUCTS', 'PHYSICAL_ASSETS', 'SYSTEM_FAILURE', 'PROCESS'] as const

export default function Risk() {
  const i = useI18n()
  return (
    <Page title={i.t('nav_risk')} actions={<FormButton label={i.t('reportEvent')} perm="risk.run" path="/risk/events" fields={[F('category', 'select', { options: CATEGORIES }), F('occurred_on', 'date', { value: useMe().business_date }), F('title', 'text', { wide: true }), O('gross_loss', 'money'), O('recovered', 'money'), O('detail', 'textarea')]} />}>
      <Tabs tabs={[
        { key: 'limits', label: i.t('riskLimits'), body: () => <Limits /> },
        { key: 'credit', label: i.t('creditRisk'), body: () => <Credit /> },
        { key: 'concentration', label: i.t('concentration'), body: () => <Concentration /> },
        { key: 'market', label: i.t('marketRisk'), body: () => <Market /> },
        { key: 'liquidity', label: i.t('liquidityRisk'), body: () => <Liquidity /> },
        { key: 'rates', label: i.t('interestRateRisk'), body: () => <RateRisk path="/risk/interest-rate" /> },
        { key: 'capital', label: i.t('capitalAdequacy'), body: () => <Capital /> },
        { key: 'stress', label: i.t('stressTests'), body: () => <Stress /> },
        { key: 'events', label: i.t('operationalRisk'), body: () => <Events /> },
      ]} />
    </Page>
  )
}

function Limits() {
  const i = useI18n()
  const show = (x: any, unit: string) => (unit === 'PLN' ? i.money(x) : i.pct(x))
  const use = (l: any) => (l.direction === 'MAX' ? Number(l.value) / Number(l.hard_limit || 1) : Number(l.hard_limit) / Math.max(Number(l.value), 1e-9))
  return (
    <Load path="/risk/limits">{(d: any[]) => {
      const n = (s: string) => d.filter(l => l.status === s).length
      return <>
        <Kpis><Kpi label={i.t('limitsKept')} value={i.num(n('OK'))} /><Kpi label={i.v('WARNING')} value={i.num(n('WARNING'))} /><Kpi label={i.v('limits_breached')} value={i.num(n('BREACH'))} tone={n('BREACH') ? 'bad' : 'good'} note={i.t(n('BREACH') ? 'needsAction' : 'allLimitsKept')} /></Kpis>
        <Panel><Table rows={d} columns={['category', 'name:loc', { key: 'value', type: 'num', render: l => show(l.value, l.unit) }, { key: 'warning', type: 'num', render: l => show(l.warning, l.unit) }, { key: 'hard_limit', type: 'num', render: l => `${l.direction === 'MAX' ? '≤' : '≥'} ${show(l.hard_limit, l.unit)}` },
          { key: 'use', render: l => <Meter share={use(l)} tone={({ OK: 'good', WARNING: 'warn', BREACH: 'bad' } as const)[l.status as 'OK']} label={i.t('limitUse')} /> }, 'status',
          { key: 'do', label: '', render: l => <FormButton small label={i.t('changeLimit')} perm="risk.run" method="PUT" path={`/risk/limits/${l.code}`} note={i.t('limitNote')} fields={[F('warning', 'decimal', { value: l.warning }), F('hard_limit', 'decimal', { value: l.hard_limit }), F('reason', 'textarea')]} /> }]} /></Panel>
      </>
    }}</Load>
  )
}

function Credit() {
  const i = useI18n()
  return (
    <Load path="/risk/ecl">{d => (
      <>
        <Kpis><Kpi label="EAD" value={i.compact(d.ead, 'PLN')} /><Kpi label="ECL" value={i.money(d.ecl)} /><Kpi label={i.f('coverage')} value={i.pct(d.ecl / (d.ead || 1))} /><Kpi label={i.v('npl_ratio')} value={i.pct(d.npl_ratio)} /></Kpis>
        <Panel title={i.t('eclBySegment')} actions={<Action small label={i.t('saveRun')} perm="risk.run" path="/risk/runs/ECL" />}><Table sortable={false} rows={d.segments} columns={['segment', { key: 'stage', render: r => i.v(`STAGE_${r.stage}`) }, { key: 'loans', type: 'num' }, 'ead:pln', 'pd', 'lgd', 'ecl:pln', 'coverage']} /></Panel>
        <Panel title={i.t('largestProvisions')}><Table rows={d.largest} link={r => `/loans/${r.id}`} columns={['number', 'customer', 'stage:num', 'pd', 'lgd', { key: 'ead', type: 'money' }, 'currency', 'ecl_pln']} /></Panel>
      </>
    )}</Load>
  )
}

function Concentration() {
  const i = useI18n()
  return (
    <Load path="/risk/concentration">{d => (
      <>
        <Kpis><Kpi label={i.v('largest_exposure')} value={i.pct(d.largest_ratio)} note={i.t('ofOwnFunds')} /><Kpi label={i.t('largestSector')} value={i.pct(d.largest_sector_share)} /><Kpi label={i.t('hhi')} value={i.num(d.hhi * 10000)} /><Kpi label={i.v('own_funds')} value={i.compact(d.own_funds, 'PLN')} /></Kpis>
        <Grid>
          <Panel title={i.v('largest_exposures')}><Table rows={d.largest} link={r => `/customers/${r.customer_id}`} columns="customer sector exposure:pln ratio" /></Panel>
          <Panel title={i.v('sector_concentration')}><Chart type="hbar" data={d.sectors} x="sector" series={['exposure']} /></Panel>
        </Grid>
      </>
    )}</Load>
  )
}

function Market() {
  const i = useI18n()
  const [c, setC] = useState('0.99')
  const [h, setH] = useState('10')
  return (
    <>
      <div className="filters" style={{ paddingInline: 0 }}>
        <label><span>{i.t('confidence')}</span><select value={c} onChange={e => setC(e.target.value)}><option value="0.95">95%</option><option value="0.975">97.5%</option><option value="0.99">99%</option></select></label>
        <label><span>{i.t('horizon')}</span><select value={h} onChange={e => setH(e.target.value)}>{['1', '5', '10', '20'].map(x => <option key={x} value={x}>{x} {i.t('daysShort')}</option>)}</select></label>
      </div>
      <Load path={`/risk/var?confidence=${c}&horizon=${h}`}>{d => (
        <>
          <Kpis><Kpi label={i.t('varDays', { n: d.horizon })} value={i.money(d.var_10d)} note={`${i.pct(d.to_own_funds)} ${i.t('ofOwnFunds')}`} /><Kpi label={i.t('varDays', { n: 1 })} value={i.money(d.var_1d)} /><Kpi label={i.t('expectedShortfall')} value={i.money(d.expected_shortfall_1d)} /><Kpi label={i.t('parametricVar')} value={i.money(d.parametric_1d)} /><Kpi label={i.t('exceptions')} value={i.num(d.exceptions)} note={i.t('inObservations', { n: d.observations })} /></Kpis>
          <Panel title={i.t('historicalPnl')}><Chart type="bar" data={d.series} x="date" series={['pnl']} reference={{ value: -d.var_1d, name: 'VaR 1d' }} /></Panel>
          <Panel title={i.t('byRiskFactor')}><Table sortable={false} rows={d.components} columns="component var_1d:pln" /></Panel>
        </>
      )}</Load>
    </>
  )
}

function Liquidity() {
  const i = useI18n()
  const row = (label: string, amount: number, total = false) => <tr key={label} className={total ? 'total' : undefined}><td>{label}</td><td className="n">{i.amount(amount)}</td></tr>
  return (
    <Load path="/risk/liquidity">{d => (
      <>
        <Kpis><Kpi label="LCR" value={i.pct(d.lcr, 1)} tone={d.lcr >= 1 ? 'good' : 'bad'} note="min. 100%" /><Kpi label="NSFR" value={i.pct(d.nsfr, 1)} tone={d.nsfr >= 1 ? 'good' : 'bad'} note="min. 100%" /><Kpi label={i.v('loan_to_deposit')} value={i.pct(d.loan_to_deposit, 1)} /><Kpi label={i.t('liquidShare')} value={i.pct(d.liquid_assets_ratio, 1)} /></Kpis>
        <Grid>
          <Panel title="LCR"><div className="table-wrap"><table><tbody>
            {row(i.t('hqla'), d.hqla, true)}<tr className="head"><td colSpan={2}>{i.t('outflows30')}</td></tr>{d.outflows.map((o: any) => row(i.v(o.item), o.amount))}<tr className="head"><td colSpan={2}>{i.t('inflows30')}</td></tr>{d.inflows.map((o: any) => row(i.v(o.item), o.amount))}{row(i.t('netOutflow'), d.net_outflow, true)}
          </tbody></table></div></Panel>
          <Panel title="NSFR"><div className="table-wrap"><table><tbody>{row(i.t('asf'), d.asf)}{row(i.t('rsf'), d.rsf)}</tbody></table></div></Panel>
        </Grid>
      </>
    )}</Load>
  )
}

function Capital() {
  const i = useI18n()
  return (
    <Load path="/risk/capital">{d => (
      <>
        <Kpis><Kpi label={i.v('capital_ratio')} value={i.pct(d.total_capital_ratio)} tone={d.surplus > 0 ? 'good' : 'bad'} note={`${i.t('required')} ${i.pct(d.requirement + d.combined_buffer, 1)}`} /><Kpi label={i.v('own_funds')} value={i.compact(d.own_funds, 'PLN')} /><Kpi label={i.t('rwa')} value={i.compact(d.rwa_total, 'PLN')} /><Kpi label={i.t('surplus')} value={i.compact(d.surplus, 'PLN')} /><Kpi label={i.t('leverage')} value={i.pct(d.leverage_ratio)} tone={d.leverage_ratio >= 0.03 ? 'good' : 'bad'} note="min. 3%" /></Kpis>
        <Grid>
          <Panel title={i.v('rwa_by_class')}><Chart type="hbar" data={d.by_class} x="class" series={['rwa']} /></Panel>
          <Panel title={i.t('rwaByRisk')}><Table sortable={false} rows={[['CREDIT', d.rwa_credit], ['MARKET', d.rwa_market], ['OPERATIONAL', d.rwa_operational]].map(([category, rwa]) => ({ category, rwa }))} columns="category rwa" /></Panel>
        </Grid>
        <p><small>{i.t('capitalLegal')}</small></p>
      </>
    )}</Load>
  )
}

function Stress() {
  const i = useI18n()
  const [r, setR] = useState<any>(null)
  return (
    <>
      <Load path="/risk/scenarios">{d => <Panel title={i.t('standardScenarios')}><Table sortable={false} rows={d} columns={['name:loc', ...['rate_bp', 'fx_pct', 'pd_multiplier', 'property_pct', 'deposit_runoff_pct', 'equity_pct'].map(k => ({ key: k, type: 'num' as const, render: (x: any) => i.num(x.shocks[k], k === 'pd_multiplier' ? 1 : 0) })), { key: 'total_effect', type: 'num', render: x => i.amount(x.result.total) }, { key: 'capital_ratio_after', type: 'num', render: x => i.pct(x.result.capital_ratio_after) }, { key: 'lcr_after', type: 'num', render: x => i.pct(x.result.lcr_after, 0) }, { key: 'result', render: x => <Status tone={(x.result.passes ? 'good' : 'bad') as Tone}>{i.t(x.result.passes ? 'passed' : 'failed')}</Status> }]} /></Panel>}</Load>
      <Panel title={i.t('ownScenario')}><Form submitLabel={i.t('calculate')} onDone={setR} submit={b => request('/risk/stress', 'POST', Object.fromEntries(Object.entries(b).map(([k, x]) => [k, Number(x)])))}
        fields={[F('rate_bp', 'int', { value: '200' }), F('fx_pct', 'decimal', { value: '15' }), F('pd_multiplier', 'decimal', { value: '2' }), F('property_pct', 'decimal', { value: '-20' }), F('deposit_runoff_pct', 'decimal', { value: '10' }), F('equity_pct', 'decimal', { value: '-30' })]} /></Panel>
      {r && <ScenarioResult r={r} />}
      <Panel title={i.t('savedRuns')}><Load path="/risk/runs">{d => <Table rows={d} columns={['run_date', { key: 'kind', render: x => i.v(`RUN_${x.kind}`) }, 'author', 'created_at']} />}</Load></Panel>
    </>
  )
}

function Events() {
  const i = useI18n()
  return <Panel title={i.t('operationalRisk')}><Load path="/risk/events">{d => <Table rows={d} columns={['occurred_on', 'category', 'title', 'gross_loss:pln', 'recovered:pln', 'reporter', 'status', { key: 'do', label: '', render: r => r.status !== 'CLOSED' && <Action small perm="risk.run" label={i.v(r.status === 'OPEN' ? 'MITIGATED' : 'CLOSED')} path={`/risk/events/${r.id}/${r.status === 'OPEN' ? 'MITIGATED' : 'CLOSED'}`} /> }]} />}</Load></Panel>
}
