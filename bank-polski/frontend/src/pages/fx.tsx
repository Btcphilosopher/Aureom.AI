import { useEffect, useState } from 'react'
import { useI18n } from '../i18n'
import { request, useApi, useSend } from '../lib/api'
import { useCan } from '../lib/session'
import { Action, ErrorNote, Grid, Kpi, Kpis, Load, Page, Panel, Tabs, useToast } from '../ui/basics'
import { Chart } from '../ui/chart'
import { CURRENCIES, F, Form, FormButton, O, type Field } from '../ui/form'
import { List, Table } from '../ui/table'

const pairs = CURRENCIES.map(c => [c, c] as [string, string])

export default function Fx() {
  const i = useI18n()
  const can = useCan()
  return (
    <Page title={i.t('nav_fx')} sub={i.t('fxSub')} actions={<>
      <FormButton label={i.t('forward')} perm="fx.deal" path="/fx/forwards" fields={[F('sell_account_id', 'account', { wide: true }), F('buy_account_id', 'account', { wide: true }), F('sell_amount', 'money'), F('value_date', 'date')]} />
      <FormButton label={i.t('interbankDeal')} perm="treasury.deal" path="/fx/interbank" fields={[F('sell_currency', 'select', { options: pairs, value: 'PLN' }), F('buy_currency', 'select', { options: pairs, value: 'EUR' }), F('buy_amount', 'money')]} />
      <Action label={i.t('loadRates')} perm="fx.manage" path="/fx/rates/load" />
    </>}>
      <Tabs tabs={[
        { key: 'rates', label: i.t('rates'), body: () => <Rates /> },
        { key: 'exchange', label: i.t('exchange'), show: can('fx.deal'), body: () => <Panel title={i.t('exchange')}><Exchange sell={F('sell_account_id', 'account', { wide: true, filter: { status: 'ACTIVE' } })} buy={F('buy_account_id', 'account', { wide: true, filter: { status: 'ACTIVE' } })} /></Panel> },
        { key: 'positions', label: i.t('exposure'), show: can('treasury.view', 'risk.view'), body: () => <Load path="/fx/positions">{d => <Grid><Panel title={i.t('openPositions')}><Table rows={d} columns={['currency', 'spot:money', 'forward:money', 'net:money', 'mid:rate', 'net_pln']} /></Panel><Panel title={i.t('exposurePln')}><Chart type="bar" data={d.filter((p: any) => Number(p.net))} x="currency" series={['net_pln']} /></Panel></Grid>}</Load> },
        { key: 'deals', label: i.t('deals'), show: can('fx.deal', 'treasury.view', 'fx.manage'), body: () => <List path="/fx/deals" columns={['reference', 'kind', 'customer', { key: 'sell_amount', type: 'money', cur: 'sell_currency' }, 'sell_currency', { key: 'buy_amount', type: 'money', cur: 'buy_currency' }, 'buy_currency', { key: 'rate', type: 'rate' }, 'margin_pln', 'trade_date', 'value_date', 'status']} filters={[{ key: 'kind', options: ['SPOT', 'FORWARD'] }, { key: 'status', options: ['OPEN', 'SETTLED', 'FAILED', 'CANCELLED'] }]} /> },
      ]} />
    </Page>
  )
}

function Rates() {
  const i = useI18n()
  const [currency, set] = useState('EUR')
  const history = useApi(`/fx/history?currency=${currency}&days=180`)
  const points = useApi(`/fx/forward-points?sell=PLN&buy=${currency}`)
  return (
    <Load path="/fx/rates">{d => (
      <>
        <Panel title={i.t('rateTable')}><Table rows={d} selected={r => r.currency === currency} onRow={r => set(r.currency)} columns={['currency', 'name:loc', 'mid:rate', { key: 'change', type: 'num', render: r => { const c = Number(r.mid) / Number(r.previous) - 1; return `${c > 0 ? '▲' : c < 0 ? '▼' : ''} ${i.pct(Math.abs(c))}` } }, { key: 'customer_buy', type: 'rate' }, { key: 'customer_sell', type: 'rate' }, { key: 'treasury_bid', type: 'rate' }, { key: 'treasury_ask', type: 'rate' }, 'customer_spread:pct', 'interest_rate:pct', 'rate_date',
          { key: 'do', label: '', render: r => <FormButton small label={i.t('margins')} perm="fx.manage" method="PUT" path={`/fx/margins/${r.currency}`} fields={[F('customer_spread', 'percent', { value: i.num(Number(r.customer_spread) * 100, 2) }), F('treasury_spread', 'percent', { value: i.num(Number(r.treasury_spread) * 100, 3) })]} /> }]} /></Panel>
        <Grid>
          <Panel title={`${i.t('historyOf')} ${currency}/PLN`}><Load of={history}>{h => <Chart type="line" unit="RATE" data={h} x="date" series={['mid']} />}</Load></Panel>
          <Panel title={`${i.t('forwardRates')} ${currency}/PLN`}><Load of={points}>{p => <Table sortable={false} rows={p.points} columns={['days:num', { key: 'rate', type: 'rate', render: r => i.rate(1 / Number(r.rate)) }, { key: 'points', label: i.f('forward_points'), type: 'num', render: r => i.num((1 / Number(r.rate) - 1 / Number(p.spot)) * 10000, 1) }]} />}</Load></Panel>
        </Grid>
        <p><small>{i.t('simulatedRates')}</small></p>
      </>
    )}</Load>
  )
}

/** Quote first, then deal at the quoted rate before it expires. */
export function Exchange({ sell, buy }: { sell: Field; buy: Field }) {
  const i = useI18n()
  const [q, setQ] = useState<any>(null)
  const [left, setLeft] = useState(0)
  const { run, busy } = useSend()
  const [error, setError] = useState<unknown>(null)
  const toast = useToast()
  useEffect(() => {
    if (!q) return
    const tick = () => setLeft(Math.max(0, Math.round((new Date(q.expires_at).getTime() - Date.now()) / 1000)))
    tick()
    const h = setInterval(tick, 500)
    return () => clearInterval(h)
  }, [q])
  const deal = async () => {
    setError(null)
    try { const d = await run('/fx/deals', { quote_id: q.id ?? q.quote_id, sell_account_id: q.sell, buy_account_id: q.buy }); toast(`${i.t('exchanged')} ${i.money(d.buy_amount, d.buy_currency)}`); setQ(null) } catch (e) { setError(e) }
  }
  return (
    <>
      <Form submitLabel={i.t('getQuote')} onDone={setQ} fields={[F('sell_currency', 'select', { options: pairs, value: 'PLN' }), F('buy_currency', 'select', { options: pairs, value: 'EUR' }), O('sell_amount', 'money'), O('buy_amount', 'money', { hint: i.t('oneAmount') }), sell, buy]}
        submit={async ({ sell_account_id, buy_account_id, ...b }) => ({ ...(await request('/fx/quotes', 'POST', b)), sell: sell_account_id, buy: buy_account_id })} />
      {q && <><hr className="rule" /><Kpis><Kpi label={i.t('youPay')} value={i.money(q.sell_amount, q.sell_currency)} /><Kpi label={i.t('youGet')} value={i.money(q.buy_amount, q.buy_currency)} /><Kpi label={i.f('rate')} value={Number(q.rate) < 1 ? `${i.rate(1 / Number(q.rate))} ${q.sell_currency}/${q.buy_currency}` : `${i.rate(q.rate)} ${q.buy_currency}/${q.sell_currency}`} /><Kpi label={i.t('validFor')} value={`${left} s`} /></Kpis>
        <ErrorNote error={error} /><div className="actions"><button type="button" className="primary" disabled={busy || left === 0} onClick={deal}>{i.t('acceptQuote')}</button><button type="button" onClick={() => setQ(null)}>{i.t('cancel')}</button></div></>}
    </>
  )
}
