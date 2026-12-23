import { Route, Routes, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { useI18n } from '../i18n'
import { download, useApi } from '../lib/api'
import { useCan } from '../lib/session'
import { Action, Grid, Kpi, Kpis, Load, Page, Panel, Status, Tabs } from '../ui/basics'
import { Chart } from '../ui/chart'
import { CURRENCIES, F, FormButton, O, currency } from '../ui/form'
import { Facts, List, Table } from '../ui/table'

export default () => <Routes><Route index element={<Overview />} /><Route path=":id" element={<Account />} /><Route path=":id/statement" element={<StatementPage base="/accounts" />} /></Routes>

export function OpenAccount({ family, customer, label }: { family?: 'TERM_DEPOSIT'; customer?: number; label?: string }) {
  const i = useI18n()
  const nav = useNavigate()
  const products = useApi('/accounts/products').data ?? []
  const deposits = products.filter((p: any) => p.family === 'TERM_DEPOSIT').map((p: any) => p.code)
  const isDeposit = (v: any) => deposits.includes(v.product_code)
  return (
    <FormButton label={label ?? i.t('openAccount')} perm="accounts.operate" primary path="/accounts" onDone={r => nav(`/accounts/${r.id}`)} initial={customer ? { customer_id: customer } : undefined}
      transform={({ co_holder, ...b }) => ({ ...b, ...(co_holder ? { co_holders: [co_holder] } : {}) })}
      fields={[
        ...(customer ? [F('customer_id', 'int', { when: () => true, value: customer })].map(f => ({ ...f, type: 'select' as const, options: [[customer, `#${customer}`]] as [number, string][], numeric: true })) : [F('customer_id', 'customer', { wide: true })]),
        F('product_code', 'select', { from: '/accounts/products', as: r => [r.code, `${i.loc(r)} · ${i.pct(r.interest_rate)}`], options: [], ...(family ? { from: undefined, options: products.filter((p: any) => p.family === family).map((p: any) => [p.code, `${i.loc(p)} · ${i.pct(p.interest_rate)}`]) } : {}) }),
        currency(), O('name', 'text', { max: 80 }), O('co_holder', 'customer', { hint: i.t('jointHint'), when: v => !isDeposit(v) }),
        F('funding_account_id', 'account', { wide: true, when: isDeposit }), F('amount', 'money', { when: isDeposit }), F('maturity_action', 'select', { options: ['PAY_OUT', 'ROLL_OVER'], value: 'PAY_OUT', when: isDeposit }),
      ]} />
  )
}

function Overview() {
  const i = useI18n()
  return (
    <Page title={i.t('nav_accounts')} actions={<OpenAccount />}>
      <Tabs tabs={[
        { key: 'list', label: i.t('nav_accounts'), body: () => <List path="/accounts" search={i.t('findAccount')} link={r => `/accounts/${r.id}`} columns="number:iban customer product:loc currency balance available status"
          filters={[{ key: 'family', options: ['CURRENT', 'SAVINGS', 'TERM_DEPOSIT', 'BUSINESS', 'CREDIT_CARD'] }, { key: 'currency', options: CURRENCIES.map(c => [c, c] as [string, string]) }, { key: 'status', options: ['ACTIVE', 'DORMANT', 'CLOSED'] }]} /> },
        { key: 'products', label: i.t('products'), body: () => <Load path="/accounts/products">{d => <Panel><Table rows={d} columns="code name:loc family:val audience:val interest_rate:pct term_months:num monthly_fee:money min_opening:money active:bool" /></Panel>}</Load> },
        { key: 'closed', label: i.t('reconciliation'), body: () => <Integrity /> },
      ]} />
    </Page>
  )
}

export function Integrity() {
  const i = useI18n()
  const can = useCan()
  const r = useApi(can('accounting.view', 'audit.view', 'system.operate') ? '/core/integrity' : null)
  if (!can('accounting.view', 'audit.view', 'system.operate')) return <div className="empty">{i.t('noPermission')}</div>
  return (
    <Load of={r}>{d => <>
      <Kpis>
        <Kpi label={i.t('ledgerState')} value={i.t(d.ok ? 'balanced' : 'differences')} tone={d.ok ? 'good' : 'bad'} note={i.t(d.ok ? 'allChecksPassed' : 'checksFailed')} />
        <Kpi label={i.f('journals')} value={i.num(d.journals)} /><Kpi label={i.f('entries')} value={i.num(d.entries)} /><Kpi label={i.f('unsealed')} value={i.num(d.unsealed)} />
      </Kpis>
      <Panel title={i.t('integrityChecks')}><Table sortable={false} rows={d.checks} columns={['check:val', { key: 'failures', type: 'num' }, { key: 'result', render: x => <Status tone={x.failures ? 'bad' : 'good'}>{i.t(x.failures ? 'failed' : 'passed')}</Status> }]} /></Panel>
      {d.last_seal && <Panel title={i.t('lastSeal')}><Facts data={d.last_seal} spec="business_date journal_count:num sealed_at" columns={3} /><p className="mono" style={{ whiteSpace: 'normal', overflowWrap: 'anywhere', marginTop: 10 }}>{d.last_seal.seal_hash}</p></Panel>}
    </>}</Load>
  )
}

function Account() {
  const { id } = useParams()
  const i = useI18n()
  const can = useCan()
  const r = useApi(`/accounts/${id}`)
  return (
    <Load of={r}>{a => (
      <Page title={i.loc(a, 'product') || a.name} sub={<><span className="mono">{i.iban(a.number)}</span> · {a.customer} <Status code={a.status} />{(a.block_debit || a.block_credit) && <> <Status tone="bad">{i.t('blocked')}</Status></>}</>}
        actions={a.status !== 'CLOSED' && a.kind === 'CUSTOMER' && <>
          <FormButton label={i.t('cash')} perm="accounts.operate" path={`/accounts/${id}/cash`} fields={[F('direction', 'select', { options: ['DEPOSIT', 'WITHDRAWAL'] }), F('amount', 'money', { hint: a.currency }), O('description', 'text', { wide: true, max: 140 })]} />
          <FormButton label={i.t('orderCard')} perm="accounts.operate" path={`/accounts/${id}/cards`} fields={[F('customer_id', 'select', { numeric: true, wide: true, options: a.holders.map((h: any) => [h.customer_id, h.display_name]), value: a.customer_id })]} />
          <FormButton label={i.t('placeHold')} perm="accounts.restrict" path={`/accounts/${id}/holds`} fields={[F('amount', 'money', { hint: a.currency }), O('reference'), F('reason', 'text', { wide: true })]} />
          <FormButton label={i.t('restrictions')} perm="accounts.restrict" path={`/accounts/${id}/restrictions`} note={i.t('restrictionNote')} fields={[O('block_debit', 'bool', { value: a.block_debit }), O('block_credit', 'bool', { value: a.block_credit }), F('reason', 'textarea')]} />
          <FormButton label={i.t('closeAccount')} danger perm="accounts.operate" path={`/accounts/${id}/close`} note={i.t('closeNote')} fields={[O('payout_account_id', 'account', { wide: true, filter: { currency: a.currency } })]} />
        </>}>
        <Kpis>
          <Kpi label={i.f('balance')} value={i.money(a.balance, a.currency)} /><Kpi label={i.f('available')} value={i.money(a.available, a.currency)} /><Kpi label={i.f('held')} value={i.money(a.held, a.currency)} />
          <Kpi label={i.f('accrued_interest')} value={i.money(a.accrued_interest, a.currency)} /><Kpi label={i.f('interest_rate')} value={i.pct(a.effective_rate)} />
        </Kpis>
        <Tabs tabs={[
          { key: 'history', label: i.t('transactions'), body: () => <Transactions base={`/accounts/${id}`} /> },
          { key: 'details', label: i.t('details'), body: () => <>
            <Grid>
              <Panel title={i.t('details')}><Facts columns={1} data={a} spec={['number:iban', { key: 'customer', link: (r: any) => (can('customers.view') ? `/customers/${r.customer_id}` : null) }, 'branch', 'currency', 'opened_on', ...(a.matures_on ? ['matures_on:date', 'maturity_action:val'] : []), 'credit_limit:money', 'gl_code']} /></Panel>
              <Panel title={i.v('balance_history')}><Chart type="line" data={a.history} x="date" series={['balance']} currency={a.currency} /></Panel>
            </Grid>
            <Panel title={i.t('holders')}><Table rows={a.holders} columns="display_name role:val" /></Panel>
            <Panel title={i.t('holds')}><Table rows={a.holds} columns={['reference', 'amount', 'reason', 'status', { key: 'release', label: '', render: h => h.status === 'ACTIVE' && <Action small label={i.t('release')} path={`/accounts/holds/${h.id}/release`} perm="accounts.restrict" confirm={i.t('releaseHoldAsk')} /> }]} /></Panel>
            <Panel title={i.t('cards')}><Table rows={a.cards} columns={[{ key: 'kind', render: c => i.v(`CARD_${c.kind}`) }, { key: 'last4', render: c => `•••• ${c.last4}` }, 'embossed_name', 'expires_on', 'daily_limit:money', 'status', { key: 'do', label: '', render: c => <CardActions card={c} base="/accounts/cards" perm={['accounts.operate', 'accounts.restrict']} /> }]} /></Panel>
          </> },
          { key: 'statements', label: i.t('statements'), body: () => <Statements account={a} base="/accounts" /> },
        ]} />
      </Page>
    )}</Load>
  )
}

export function CardActions({ card, base, perm }: { card: any; base: string; perm?: string[] }) {
  const { t } = useI18n()
  const go = (action: string, label: string, confirm?: string, danger?: boolean) => <Action key={action} small label={label} path={`${base}/${card.id}/${action}`} perm={perm} confirm={confirm} danger={danger} />
  return <div className="actions">
    {card.status === 'ORDERED' && go('activate', t('activate'))}
    {card.status === 'ACTIVE' && go('freeze', t('freeze'))}
    {card.status === 'FROZEN' && go('unfreeze', t('unfreeze'))}
    {['ACTIVE', 'FROZEN', 'ORDERED'].includes(card.status) && go('block', t('blockCard'), t('blockCardAsk'), true)}
  </div>
}

export function Transactions({ base }: { base: string }) {
  const i = useI18n()
  return <List path={`${base}/transactions`} search={i.t('findTransaction')} dates columns={['booking_date', 'value_date', 'txn_id', 'kind', 'description', 'reference', { key: 'amount', type: 'money', render: r => <span className={r.side === 'D' ? 'out' : ''}>{r.side === 'D' ? '−' : '+'}{i.amount(r.amount, r.currency)}</span> }, 'balance_after:money', 'currency', 'status']} />
}

export function Statements({ account, base }: { account: any; base: string }) {
  const i = useI18n()
  const nav = useNavigate()
  const go = (b: any) => nav(`${base}/${account.id}/statement?from=${b.period_from}&to=${b.period_to}`)
  return (
    <Panel title={i.t('statements')} actions={<FormButton primary label={i.t('newStatement')} submitLabel={i.t('show')} submit={async b => b} onDone={(_, b) => go(b)} fields={[F('period_from', 'date'), F('period_to', 'date')]} />}>
      <Table rows={account.statements ?? []} columns={['period_from', 'period_to', 'opening', 'debits', 'credits', 'closing', 'created_at'].map(key => (['opening', 'debits', 'credits', 'closing'].includes(key) ? { key, render: (r: any) => i.amount(r[key], account.currency), type: 'num' as const } : key))} onRow={r => go(r)} />
    </Panel>
  )
}

export function StatementPage({ base }: { base: string }) {
  const { id } = useParams()
  const [q] = useSearchParams()
  const i = useI18n()
  const path = `${base}/${id}/statement?period_from=${q.get('from')}&period_to=${q.get('to')}`
  return (
    <Load path={path}>{s => (
      <Page title={`${i.t('statement')} ${s.number}`} sub={`${i.date(s.period_from)} – ${i.date(s.period_to)}`} actions={<><button type="button" onClick={() => void download(`${path}&format=csv`, `bank-polski-${q.get('to')}.csv`)}>CSV</button><button type="button" className="primary" onClick={() => print()}>{i.t('print')}</button></>}>
        <Grid>
          <Panel><h3>{s.account.holder}</h3><p>{s.account.street}<br />{s.account.postcode} {s.account.city}</p><Facts columns={1} data={s.account} spec="number:iban name customer_number currency" /></Panel>
          <Panel><Facts columns={1} data={{ ...s, currency: s.account.currency }} spec="opening:money credits:money debits:money closing:money" /></Panel>
        </Grid>
        <Panel><Table sortable={false} rows={s.lines} columns={['booking_date', 'txn_id', 'kind', 'description', { key: 'debit', type: 'num', render: r => (r.side === 'D' ? i.amount(r.amount, s.account.currency) : '') }, { key: 'credit', type: 'num', render: r => (r.side === 'C' ? i.amount(r.amount, s.account.currency) : '') }, { key: 'balance_after', type: 'num', render: r => i.amount(r.balance_after, s.account.currency) }]} /></Panel>
        <p><small>{i.t('statementLegal')}</small></p>
      </Page>
    )}</Load>
  )
}
