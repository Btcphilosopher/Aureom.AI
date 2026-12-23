import { useState } from 'react'
import { Route, Routes, useParams } from 'react-router-dom'
import { useI18n } from '../i18n'
import { request } from '../lib/api'
import { Action, Grid, Kpi, Kpis, Load, Modal, Page, Panel, Status, Tabs } from '../ui/basics'
import { Chart } from '../ui/chart'
import { F, Form, FormButton, O, currency } from '../ui/form'
import { Facts, List, Table } from '../ui/table'

export default () => <Routes><Route index element={<Overview />} /><Route path=":id" element={<Portfolio />} /></Routes>
const KINDS = ['GOVERNMENT_BOND', 'TREASURY_BILL', 'CORPORATE_BOND', 'EQUITY'] as const
const RATINGS = ['OVERWEIGHT', 'NEUTRAL', 'UNDERWEIGHT'] as const
const security = { from: '/investments/securities?limit=200', as: (r: any) => [r.id, `${r.ticker} · ${r.name}`] as [number, string], numeric: true }

function Overview() {
  const i = useI18n()
  const [paper, setPaper] = useState<any>(null)
  return (
    <Page title={i.t('nav_investments')} actions={<FormButton primary label={i.t('newTrade')} perm="invest.trade" path="/investments/trades" fields={[F('portfolio_id', 'select', { numeric: true, from: '/investments/portfolios', as: r => [r.id, i.loc(r)] }), F('side', 'select', { options: ['BUY', 'SELL'] }), F('security_id', 'select', { ...security, wide: true }), F('quantity', 'decimal'), O('price', 'decimal', { hint: i.t('priceHint') })]} />}>
      <Tabs tabs={[
        { key: 'portfolios', label: i.t('portfolios'), body: () => <Load path="/investments/portfolios">{d => <><Kpis><Kpi label={i.f('market_value_pln')} value={i.compact(d.reduce((a: number, p: any) => a + Number(p.market_value_pln), 0), 'PLN')} /><Kpi label={i.f('unrealised_pln')} value={i.compact(d.reduce((a: number, p: any) => a + Number(p.unrealised_pln), 0), 'PLN')} /></Kpis><Panel><Table rows={d} link={r => `/investments/${r.id}`} columns={['code', 'name:loc', { key: 'purpose', type: 'val' }, 'positions:num', 'market_value_pln', 'unrealised_pln']} /></Panel></>}</Load> },
        { key: 'market', label: i.t('securitiesMarket'), body: () => <List path="/investments/securities" search={i.t('findSecurity')} onRow={setPaper} filters={[{ key: 'kind', options: KINDS }]} columns="ticker:mono name kind issuer rating currency coupon:pct maturity:date price:dec2 ytm:pct modified:dec2 convexity:dec2" /> },
        { key: 'trades', label: i.t('trades'), body: () => <List path="/investments/trades" filters={[{ key: 'status', options: ['IN_APPROVAL', 'SETTLED', 'REJECTED'] }]} columns="reference trade_date portfolio side ticker:mono name quantity:num price:dec2 gross currency realised_pnl:pln status" /> },
        { key: 'issuances', label: i.t('issuance'), body: () => <Issuances /> },
        { key: 'research', label: i.t('research'), body: () => <Research /> },
        { key: 'calculator', label: i.t('bondCalculator'), body: () => <BondCalculator /> },
      ]} />
      {paper && <Security s={paper} close={() => setPaper(null)} />}
    </Page>
  )
}

function Security({ s, close }: { s: any; close: () => void }) {
  const i = useI18n()
  const bond = s.kind !== 'EQUITY'
  return (
    <Modal wide title={`${s.ticker} · ${s.name}`} onClose={close}>
      <Load path={`/investments/securities/${s.id}/prices?days=250`}>{d => <Chart type="line" unit="PRICE" data={d} x="date" series={['price']} />}</Load>
      <Facts data={s} spec={`isin issuer kind rating sector currency price:dec2 price_date ${bond ? 'coupon:pct maturity:date clean:dec2 accrued:dec2 dirty:dec2 ytm:pct macaulay:dec2 modified:dec2 convexity:dec2 dv01:rate' : 'risk_weight:pct'}`} />
      <p><small>{i.t('simulatedPrices')}</small></p>
    </Modal>
  )
}

function Portfolio() {
  const { id } = useParams()
  const i = useI18n()
  return (
    <Load path={`/investments/portfolios/${id}`}>{d => (
      <Page title={i.loc(d.portfolio)} sub={i.v(d.portfolio.purpose)}>
        <Kpis>
          <Kpi label={i.f('market_value_pln')} value={i.compact(d.market_value_pln, 'PLN')} /><Kpi label={i.f('unrealised_pln')} value={i.compact(d.unrealised_pln, 'PLN')} /><Kpi label={i.f('annual_return')} value={i.pct(d.annual_return)} /><Kpi label={i.f('volatility')} value={i.pct(d.volatility)} />
          <Kpi label={i.f('sharpe')} value={i.num(d.sharpe, 2)} /><Kpi label={i.f('max_drawdown')} value={i.pct(d.max_drawdown)} />{d.duration ? <><Kpi label={i.f('modified')} value={i.num(d.duration, 2)} /><Kpi label={i.f('convexity')} value={i.num(d.convexity, 2)} /><Kpi label={i.f('ytm')} value={i.pct(d.yield)} /><Kpi label={i.f('dv01_pln')} value={i.money(d.dv01_pln)} /></> : null}
        </Kpis>
        <Grid>
          <Panel title={i.t('performanceIndex')}><Chart type="line" unit="PRICE" data={d.series} x="date" series={['index']} /></Panel>
          <Panel title={i.t('allocation')}><Table sortable={false} rows={d.allocation} columns={['kind', 'value_pln', { key: 'weight', type: 'pct' }, { key: 'target', type: 'pct', label: i.f('target_weight') }, { key: 'difference', type: 'num', render: r => `${i.num((Number(r.weight) - Number(r.target ?? 0)) * 100, 1)} ${i.t('pp')}` }]} /></Panel>
        </Grid>
        <Panel title={i.t('positions')}><Table rows={d.positions} columns={['ticker:mono', 'name', 'kind', 'rating', 'currency', 'quantity:num', 'price:dec2', { key: 'market_value', type: 'money' }, 'market_value_pln', { key: 'unrealised', type: 'money' }, 'ytm:pct', 'modified:dec2']} /></Panel>
      </Page>
    )}</Load>
  )
}

function Issuances() {
  const i = useI18n()
  return (
    <>
      <div className="actions" style={{ marginBottom: 12 }}><FormButton label={i.t('newIssuance')} perm="invest.trade" path="/investments/issuances" fields={[F('issuer_id', 'customer', { wide: true, filter: { kind: 'COMPANY' } }), F('name', 'text', { wide: true }), F('target', 'money'), currency(), F('coupon', 'percent'), F('term_years', 'int')]} /></div>
      <Load path="/investments/issuances">{d => d.map((x: any) => (
        <Panel key={x.id} title={<>{x.name} <Status code={x.status} /></>} actions={x.status === 'BOOKBUILDING' && <>
          <FormButton label={i.t('addOrder')} perm="invest.trade" path={`/investments/issuances/${x.id}/orders`} fields={[F('account_id', 'account', { wide: true, filter: { currency: x.currency } }), F('amount', 'money'), O('limit_coupon', 'percent')]} />
          <Action primary label={i.t('allocate')} perm="invest.trade" path={`/investments/issuances/${x.id}/allocate`} confirm={i.t('allocateAsk')} />
        </>}>
          <Facts data={x} columns={3} spec="reference issuer isin target:money demand:money coupon:pct term_years:num fee_pct:pct currency" />
          <Table rows={x.orders} columns={['investor', { key: 'amount', type: 'num', render: r => i.amount(r.amount, x.currency) }, { key: 'limit_coupon', type: 'pct' }, { key: 'allocated', type: 'num', render: r => i.amount(r.allocated, x.currency) }]} />
        </Panel>
      ))}</Load>
    </>
  )
}

function Research() {
  const i = useI18n()
  return (
    <>
      <div className="actions" style={{ marginBottom: 12 }}><FormButton label={i.t('publishResearch')} perm="invest.research" path="/investments/research" fields={[O('security_id', 'select', { ...security, wide: true }), F('title', 'text', { wide: true }), F('rating', 'select', { options: RATINGS }), O('target_price', 'decimal'), F('body', 'textarea')]} /></div>
      <Load path="/investments/research">{d => d.map((x: any) => <Panel key={x.id} title={x.title} actions={<Status tone={x.rating === 'OVERWEIGHT' ? 'good' : x.rating === 'UNDERWEIGHT' ? 'bad' : 'idle'}>{i.v(x.rating)}</Status>}><p>{x.body}</p><small>{[x.security, x.target_price && `${i.f('target_price')}: ${i.num(x.target_price, 2)}`, x.author, i.date(x.published_on)].filter(Boolean).join(' · ')}</small></Panel>)}</Load>
    </>
  )
}

function BondCalculator() {
  const i = useI18n()
  const [r, setR] = useState<any>(null)
  return (
    <>
      <Panel title={i.t('bondCalculator')}><Form submitLabel={i.t('calculate')} onDone={setR} fields={[F('maturity', 'date', { value: '2031-04-25' }), F('coupon', 'percent', { value: i.lang === 'pl' ? '5,00' : '5.00' }), F('frequency', 'select', { numeric: true, value: '1', options: [['0', i.t('zeroCoupon')], ['1', i.v('ANNUAL')], ['2', i.v('SEMI_ANNUAL')], ['4', i.v('QUARTERLY')]] }), O('ytm', 'percent', { value: i.lang === 'pl' ? '4,75' : '4.75' }), O('clean', 'decimal', { hint: i.t('ytmOrPrice') })]}
        submit={b => request('/investments/bond-calculator', 'POST', { ...b, coupon: Number(b.coupon), ...(b.ytm ? { ytm: Number(b.ytm) } : {}), ...(b.clean ? { clean: Number(b.clean) } : {}) })} /></Panel>
      {r && <>
        <Kpis><Kpi label={i.f('clean')} value={i.num(r.clean, 4)} /><Kpi label={i.f('dirty')} value={i.num(r.dirty, 4)} /><Kpi label={i.f('accrued')} value={i.num(r.accrued, 4)} /><Kpi label={i.f('ytm')} value={i.pct(r.ytm, 3)} /><Kpi label={i.f('macaulay')} value={i.num(r.macaulay, 3)} /><Kpi label={i.f('modified')} value={i.num(r.modified, 3)} /><Kpi label={i.f('convexity')} value={i.num(r.convexity, 3)} /><Kpi label="DV01" value={i.num(r.dv01, 4)} /></Kpis>
        <Grid>
          <Panel title={i.t('priceYield')}><Chart type="line" unit="PRICE" data={r.curve.map((c: any) => ({ ytm: i.pct(c.ytm, 2), clean: c.clean }))} x="ytm" series={['clean']} /></Panel>
          <Panel title={i.t('cashFlows')}><Table dense sortable={false} rows={r.flows} columns={['period:dec2', { key: 'amount', type: 'num', render: x => i.num(x.amount, 2) }, { key: 'pv', type: 'num', render: x => i.num(x.pv, 4) }]} /></Panel>
        </Grid>
      </>}
    </>
  )
}
