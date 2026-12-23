import { Route, Routes, useParams } from 'react-router-dom'
import { useI18n } from '../i18n'
import { useCan } from '../lib/session'
import { Action, Grid, Kpi, Kpis, Load, Page, Panel, Status, Tabs, useToast } from '../ui/basics'
import { Chart } from '../ui/chart'
import { F, FormButton, O, currency } from '../ui/form'
import { Facts, List, Table } from '../ui/table'

export const RAILS = ['ELIXIR', 'EXPRESS_ELIXIR', 'BLIK', 'SORBNET', 'SEPA', 'SWIFT', 'TARGET'] as const
export const PAYMENT_STATUS = ['PENDING_APPROVAL', 'HELD', 'SCHEDULED', 'ACCEPTED', 'SENT', 'SETTLED', 'REJECTED', 'FAILED', 'RETURNED', 'CANCELLED'] as const
const KINDS = ['TRANSFER', 'TAX', 'SOCIAL_INSURANCE', 'SALARY', 'STANDING_ORDER', 'DIRECT_DEBIT', 'BLIK_P2P', 'BLIK_CODE'] as const
export default () => <Routes><Route index element={<Overview />} /><Route path=":id" element={<Payment />} /></Routes>

function Overview() {
  const i = useI18n()
  return (
    <Page title={i.t('nav_payments')}>
      <Tabs tabs={[
        { key: 'monitor', label: i.t('monitoring'), body: () => <Monitor /> },
        { key: 'list', label: i.t('register'), body: () => <List path="/payments" dates search={i.t('findPayment')} link={r => `/payments/${r.id}`} columns="reference execute_on debtor_name creditor_name amount currency rail kind status"
          filters={[{ key: 'status', options: PAYMENT_STATUS }, { key: 'rail', options: ['INTERNAL', ...RAILS] }, { key: 'kind', options: KINDS }, { key: 'direction', options: ['OUT', 'IN', 'INTERNAL'] }]} /> },
        { key: 'rails', label: i.t('rails'), body: () => <Rails /> },
        { key: 'standing', label: i.t('standingOrders'), body: () => <List path="/payments/standing-orders" filters={[{ key: 'status', options: ['ACTIVE', 'PAUSED', 'ENDED'] }]}
          columns={['customer', 'account', 'creditor_name', 'title', 'amount', 'currency', 'frequency', 'next_run', 'runs:num', 'status', { key: 'do', label: '', render: r => r.status !== 'ENDED' && <div className="actions"><Action small perm="payments.create" label={i.t(r.status === 'PAUSED' ? 'resume' : 'pause')} path={`/payments/standing-orders/${r.id}/${r.status === 'PAUSED' ? 'ACTIVE' : 'PAUSED'}`} /><Action small danger perm="payments.create" label={i.t('end')} path={`/payments/standing-orders/${r.id}/ENDED`} confirm={i.t('endOrderAsk')} /></div> }]} /> },
        { key: 'mandates', label: i.t('directDebits'), body: () => <List path="/payments/mandates" columns={['reference', 'customer', 'account', 'creditor_name', 'creditor_nip:mono', 'max_amount:pln', 'signed_on', 'status', { key: 'do', label: '', render: r => r.status === 'ACTIVE' && <div className="actions">
          <FormButton small label={i.t('collect')} perm="payments.operate" path="/payments/direct-debits/collect" transform={b => ({ ...b, reference: r.reference })} fields={[F('amount', 'money'), F('title', 'text', { wide: true })]} />
          <Action small danger perm="payments.create" label={i.t('revoke')} path={`/payments/mandates/${r.id}/revoke`} confirm={i.t('revokeAsk')} /></div> }]} /> },
        { key: 'batches', label: i.t('batches'), body: () => <List path="/payments/batches" columns="reference kind customer account item_count:num total_amount currency status created_at" /> },
      ]} />
    </Page>
  )
}

function Monitor() {
  const i = useI18n()
  return (
    <Load path="/payments/monitor?days=30" options={{ refetchInterval: 15_000 }}>{d => (
      <>
        <Kpis>
          <Kpi label={i.v('payments_processed')} value={i.num(d.today.processed)} /><Kpi label={i.v('payments_pending')} value={i.num(d.today.pending)} /><Kpi label={i.v('payments_failed')} value={i.num(d.today.failed)} tone={d.today.failed ? 'bad' : 'good'} note={i.t('today')} />
          <Kpi label={i.v('payments_rejected')} value={i.num(d.today.rejected)} /><Kpi label={i.v('avg_processing_time')} value={i.duration(d.today.avg_seconds)} /><Kpi label={i.v('daily_volume')} value={i.compact(d.today.volume_pln, 'PLN')} />
        </Kpis>
        <Grid>
          <Panel title={i.v('daily_volumes')}><Chart type="bar" data={d.daily} x="date" series={['volume_pln']} /></Panel>
          <Panel title={i.t('unsuccessfulPerDay')}><Chart type="stacked" unit="COUNT" data={d.daily} x="date" series={['rejected', 'failed']} /></Panel>
        </Grid>
        <Panel title={i.t('byRail')}><Table rows={d.rails} columns={['rail', 'payments:num', 'settled:num', 'in_clearing:num', 'unsuccessful:num', 'volume_pln', { key: 'avg_seconds', type: 'num', render: r => i.duration(r.avg_seconds) }]} /></Panel>
        <Panel title={i.t('failureReasons')}><Table rows={d.failures} columns={['failure_code:val', { key: 'n', type: 'num' }]} /></Panel>
      </>
    )}</Load>
  )
}

function Rails() {
  const i = useI18n()
  const toast = useToast()
  return (
    <>
      <div className="note">{i.t('railsNote')}</div>
      <Panel actions={<>
        <FormButton label={i.t('simulateIncoming')} perm="payments.operate" path="/payments/incoming" fields={[F('creditor_iban', 'iban', { wide: true, label: i.t('ourAccount') }), F('debtor_name'), O('debtor_iban', 'iban'), F('amount', 'money'), currency(), F('rail', 'select', { options: RAILS, value: 'ELIXIR' }), F('title', 'text', { wide: true })]} />
        <FormButton label={i.t('redeemBlik')} perm="payments.operate" path="/payments/blik/redeem" fields={[F('code', 'text', { max: 6, label: i.t('blikCode'), code: true }), F('merchant'), F('merchant_iban', 'iban', { wide: true }), F('amount', 'money')]} />
      </>} title={i.t('rails')}>
        <Load path="/payments/rails">{d => <Table rows={d} columns={['code:val', { key: 'mode', render: r => <Status tone={r.mode === 'live' ? 'good' : 'idle'}>{i.v(r.mode)}</Status> }, 'instant:bool', { key: 'currencies', render: r => (r.currencies.length > 6 ? `${r.currencies.slice(0, 6).join(', ')}…` : r.currencies.join(', ')) }, 'maximum:pln', 'waiting:num', 'waiting_pln',
          { key: 'do', label: '', render: r => <Action small perm="payments.operate" label={i.t('runSession')} path={`/payments/sessions/${r.code}`} onDone={x => toast(i.t('sessionDone', { sent: x.sent ?? 0, settled: x.settled ?? 0, failed: x.failed ?? 0 }))} /> }]} />}</Load>
      </Panel>
    </>
  )
}

function Payment() {
  const { id } = useParams()
  const i = useI18n()
  const can = useCan()
  return (
    <Load path={`/payments/${id}`}>{p => (
      <Page title={`${i.t('payment')} ${p.reference}`} sub={<>{i.v(p.kind)} · {i.v(p.rail)} <Status code={p.status} /></>} actions={<>
        {['PENDING_APPROVAL', 'SCHEDULED', 'HELD', 'ACCEPTED'].includes(p.status) && <Action danger label={i.t('cancelPayment')} perm="payments.create" path={`/payments/${id}/cancel`} confirm={i.t('cancelPaymentAsk')} />}
        {p.status === 'SETTLED' && p.direction === 'OUT' && <FormButton label={i.t('returnPayment')} perm="payments.operate" path={`/payments/${id}/return`} note={i.t('returnNote')} fields={[F('code', 'select', { label: i.f('reason'), options: ['AC04', 'AC01', 'AM05', 'MD07'], value: 'AC04' })]} />}
      </>}>
        <Kpis><Kpi label={i.f('amount')} value={i.money(p.amount, p.currency)} />{p.debit_amount && p.debit_currency !== p.currency && <Kpi label={i.f('debit_amount')} value={i.money(p.debit_amount, p.debit_currency)} note={`1 ${p.currency} = ${i.rate(p.fx_rate)}`} />}<Kpi label={i.f('fee')} value={i.money(p.fee, p.debit_currency)} /><Kpi label={i.f('execute_on')} value={i.date(p.execute_on)} /></Kpis>
        <Grid>
          <Panel title={i.t('payer')}><Facts columns={1} data={p} spec={[{ key: 'debtor_name', link: (r: any) => (r.debtor_account_id && can('accounts.view') ? `/accounts/${r.debtor_account_id}` : null) }, 'debtor_iban:iban']} /></Panel>
          <Panel title={i.t('recipient')}><Facts columns={1} data={p} spec={[{ key: 'creditor_name', link: (r: any) => (r.creditor_account_id && can('accounts.view') ? `/accounts/${r.creditor_account_id}` : null) }, 'creditor_iban:iban', 'creditor_bic:mono', 'creditor_country']} /></Panel>
        </Grid>
        <Panel title={i.t('details')}><Facts data={p} spec="title rail_reference:mono charge_bearer:val failure_code:val created_by_name created_at accepted_at completed_at" /></Panel>
        <Grid>
          <Panel title={i.t('course')}><Table sortable={false} rows={p.events} columns="to_status:status detail:mono user_name at:time" /></Panel>
          <Panel title={i.t('entries')}><Table sortable={false} rows={p.entries ?? []} columns={['txn_id', 'account', 'gl:loc', 'side:val', 'amount', 'currency']} /></Panel>
        </Grid>
        {p.alerts?.length > 0 && <Panel title={i.t('alerts')}><Table rows={p.alerts} columns="rule_code severity status" link={() => '/compliance?tab=alerts'} /></Panel>}
        {p.messages?.length > 0 && <Panel title={i.t('railMessages')}>{p.messages.map((m: any, n: number) => <div key={n} style={{ marginBottom: 12 }}><small>{i.v(m.direction)} · {m.format} · {i.time(m.at)}</small><pre>{m.body}</pre></div>)}</Panel>}
      </Page>
    )}</Load>
  )
}
