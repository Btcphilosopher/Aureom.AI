import { Fragment, useState } from 'react'
import { useI18n } from '../i18n'
import { parseDate } from '../lib/format'
import { useMe } from '../lib/session'
import { Action, Grid, Kpi, Kpis, Load, Modal, Page, Panel, Status, Tabs } from '../ui/basics'
import { CURRENCIES, F, FormButton, O } from '../ui/form'
import { DateInput } from '../ui/date'
import { Facts, List, Table, cols } from '../ui/table'
import { Integrity } from './accounts'

const pairs = CURRENCIES.map(c => [c, c] as [string, string])

export default function Accounting() {
  const i = useI18n()
  return (
    <Page title={i.t('nav_accounting')}>
      <Tabs tabs={[
        { key: 'balance', label: i.t('balanceSheet'), body: () => <Balance /> },
        { key: 'income', label: i.t('incomeStatement'), body: () => <Income /> },
        { key: 'cash', label: i.t('cashFlow'), body: () => <CashFlow /> },
        { key: 'trial', label: i.t('trialBalance'), body: () => <Trial /> },
        { key: 'journals', label: i.t('generalLedger'), body: () => <Journals /> },
        { key: 'adjustments', label: i.t('adjustments'), body: () => <Adjustments /> },
        { key: 'invoices', label: i.t('invoices'), body: () => <Invoices /> },
        { key: 'reconciliation', label: i.t('bankReconciliation'), body: () => <Reconciliation /> },
        { key: 'periods', label: i.t('financialClose'), body: () => <Periods /> },
        { key: 'chart', label: i.t('chartOfAccounts'), body: () => <Load path="/accounting/chart">{d => <Panel><Table rows={d} columns={['code', 'name:loc', glType(i), 'normal_side:val', 'line:val', 'cash_flow:val', 'active:bool']} /></Panel>}</Load> },
        { key: 'integrity', label: i.t('integrityChecks'), body: () => <Integrity /> },
      ]} />
    </Page>
  )
}

const glType = (i: ReturnType<typeof useI18n>) => ({ key: 'type', render: (r: any) => i.v(`GL_${r.type}`) })
const lastDay = (d: string) => { const x = new Date(+d.slice(0, 4), +d.slice(5, 7) - 1, 0); return `${x.getFullYear()}-${String(x.getMonth() + 1).padStart(2, '0')}-${String(x.getDate()).padStart(2, '0')}` }
const DateBox = ({ label, value, set }: { label: string; value: string; set: (v: string) => void }) => <label><span>{label}</span><DateInput value={value} onChange={v => parseDate(v) && set(v)} /></label>

export function BalanceSheet({ b, p }: { b: any; p?: any }) {
  const i = useI18n()
  const [open, setOpen] = useState<string | null>(null)
  const before = (s: string, line: string) => p?.[s].find((x: any) => x.line === line)?.amount ?? 0
  const section = (s: 'assets' | 'liabilities' | 'equity', total: string) => (
    <Fragment key={s}>
      <tr className="head"><td colSpan={p ? 3 : 2}>{i.v({ assets: 'GL_ASSET', liabilities: 'GL_LIABILITY', equity: 'GL_EQUITY' }[s])}</td></tr>
      {b[s].map((x: any) => <Fragment key={x.line}>
        <tr className="click" onClick={() => setOpen(open === x.line ? null : x.line)}><td><button type="button" className="link" aria-expanded={open === x.line}>{i.v(x.line)}</button></td><td className="n">{i.amount(x.amount)}</td>{p && <td className="n">{i.amount(before(s, x.line))}</td>}</tr>
        {open === x.line && x.accounts.map((a: any) => <tr key={a.code}><td className="indent"><span className="mono">{a.code}</span> {i.loc(a)}</td><td className="n">{i.amount(a.amount)}</td>{p && <td />}</tr>)}
      </Fragment>)}
      <tr className="total"><td>{i.v(total)}</td><td className="n">{i.amount(b[total])}</td>{p && <td className="n">{i.amount(p[total])}</td>}</tr>
    </Fragment>
  )
  return (
    <div className="table-wrap"><table><thead><tr><th>PLN</th><th className="n">{i.date(b.on)}</th>{p && <th className="n">{i.date(p.on)}</th>}</tr></thead><tbody>
      {section('assets', 'total_assets')}{section('liabilities', 'total_liabilities')}{section('equity', 'total_equity')}
      {b.off_balance?.length > 0 && <><tr className="head"><td colSpan={p ? 3 : 2}>{i.v('OFF_BALANCE')}</td></tr>{b.off_balance.map((x: any) => <tr key={x.code + x.currency}><td>{i.loc(x)} ({x.currency})</td><td className="n">{i.amount(x.amount, x.currency)}</td>{p && <td />}</tr>)}</>}
    </tbody></table></div>
  )
}

function Balance() {
  const i = useI18n()
  const me = useMe()
  const [on, setOn] = useState(me.business_date)
  const [compare, setCompare] = useState(lastDay(me.business_date))
  return (
    <>
      <div className="filters" style={{ paddingInline: 0 }}><DateBox label={i.t('asOf')} value={on} set={setOn} /><DateBox label={i.t('comparedTo')} value={compare} set={setCompare} /></div>
      <Load path={`/accounting/balance-sheet?on=${on}&compare=${compare}`}>{d => <>
        <Kpis><Kpi label={i.v('total_assets')} value={i.money(d.current.total_assets)} previous={d.previous?.total_assets} now={Number(d.current.total_assets)} /><Kpi label={i.v('total_equity')} value={i.money(d.current.total_equity)} previous={d.previous?.total_equity} now={Number(d.current.total_equity)} /><Kpi label={i.t('difference')} value={i.money(d.current.difference)} tone={Number(d.current.difference) === 0 ? 'good' : 'bad'} note={i.t(Number(d.current.difference) === 0 ? 'balanced' : 'differences')} /></Kpis>
        <Panel><BalanceSheet b={d.current} p={d.previous} /></Panel>
      </>}</Load>
    </>
  )
}

const INCOME: [string, boolean?][] = [['interest_income'], ['interest_expense'], ['net_interest_income', true], ['fee_income'], ['fee_expense'], ['net_fee_income', true], ['trading_result'], ['other_income'], ['operating_income', true], ['staff_costs'], ['admin_costs'], ['depreciation'], ['levies'], ['other_expenses'], ['operating_expenses', true], ['impairment'], ['profit_before_tax', true], ['income_tax'], ['net_profit', true]]
export function IncomeStatement({ c, p }: { c: any; p?: any }) {
  const i = useI18n()
  return <div className="table-wrap"><table><thead><tr><th>PLN</th><th className="n">{i.date(c.from)} – {i.date(c.to)}</th>{p && <th className="n">{i.date(p.from)} – {i.date(p.to)}</th>}</tr></thead><tbody>{INCOME.filter(([k]) => k in c).map(([k, total]) => <tr key={k} className={total ? 'total' : undefined}><td>{i.v(k)}</td><td className={Number(c[k]) < 0 ? 'n neg' : 'n'}>{i.amount(c[k])}</td>{p && <td className="n">{i.amount(p[k])}</td>}</tr>)}</tbody></table></div>
}

function Income() {
  const i = useI18n()
  const me = useMe()
  const [from, setFrom] = useState(`${me.business_date.slice(0, 4)}-01-01`)
  const [to, setTo] = useState(me.business_date)
  return (
    <>
      <div className="filters" style={{ paddingInline: 0 }}><DateBox label={i.f('date_from')} value={from} set={setFrom} /><DateBox label={i.f('date_to')} value={to} set={setTo} /></div>
      <Load path={`/accounting/income-statement?date_from=${from}&date_to=${to}`}>{d => <>
        <Panel title={i.t('incomeStatement')}><IncomeStatement c={d.current} p={d.previous} /></Panel>
        <Panel title={i.t('byAccount')}><Table rows={d.current.accounts} columns={['code', 'name:loc', glType(i), 'line:val', 'amount:pln']} /></Panel>
      </>}</Load>
    </>
  )
}

export function CashFlowTable({ d }: { d: any }) {
  const i = useI18n()
  return <div className="table-wrap"><table><thead><tr><th>PLN</th><th className="n">{i.date(d.from)} – {i.date(d.to)}</th></tr></thead><tbody>
    <tr className="total"><td>{i.t('cashAtStart')}</td><td className="n">{i.amount(d.opening)}</td></tr>
    {(['OPERATING', 'INVESTING', 'FINANCING'] as const).map(a => <Fragment key={a}><tr className="head"><td colSpan={2}>{i.v(a)}</td></tr>{d.rows.filter((r: any) => r.activity === a).map((r: any) => <tr key={r.line}><td>{i.v(r.line)}</td><td className={Number(r.amount) < 0 ? 'n neg' : 'n'}>{i.amount(r.amount)}</td></tr>)}<tr className="total"><td>{i.t('total')}</td><td className="n">{i.amount(d[a.toLowerCase()])}</td></tr></Fragment>)}
    <tr><td>{i.t('otherChanges')}</td><td className="n">{i.amount(d.other)}</td></tr><tr><td>{i.t('fxEffect')}</td><td className="n">{i.amount(d.fx_effect)}</td></tr><tr className="total"><td>{i.t('cashAtEnd')}</td><td className="n">{i.amount(d.closing)}</td></tr>
  </tbody></table></div>
}
function CashFlow() {
  const i = useI18n()
  const me = useMe()
  const [from, setFrom] = useState(`${me.business_date.slice(0, 4)}-01-01`)
  const [to, setTo] = useState(me.business_date)
  return <><div className="filters" style={{ paddingInline: 0 }}><DateBox label={i.f('date_from')} value={from} set={setFrom} /><DateBox label={i.f('date_to')} value={to} set={setTo} /></div><Load path={`/accounting/cash-flow?date_from=${from}&date_to=${to}`}>{d => <Panel><CashFlowTable d={d} /></Panel>}</Load></>
}

function Trial() {
  const i = useI18n()
  const [on, setOn] = useState(useMe().business_date)
  const [gl, setGl] = useState<any>(null)
  return (
    <>
      <div className="filters" style={{ paddingInline: 0 }}><DateBox label={i.t('asOf')} value={on} set={setOn} /></div>
      <Load path={`/accounting/trial-balance?on=${on}`}>{d => <>
        <Panel title={<>{i.t('trialBalance')} <Status tone={d.balanced ? 'good' : 'bad'}>{i.t(d.balanced ? 'balanced' : 'differences')}</Status></>}><Table rows={d.rows} onRow={setGl} columns={['code', 'name:loc', glType(i), 'currency', { key: 'debit_balance', type: 'money' }, { key: 'credit_balance', type: 'money' }, 'balance_pln']} /></Panel>
        <Panel title={i.t('totalsByCurrency')}><Table sortable={false} rows={d.totals} columns={['currency', { key: 'debit', type: 'money' }, { key: 'credit', type: 'money' }]} /></Panel>
      </>}</Load>
      {gl && <Modal wide title={`${gl.code} · ${i.loc(gl)} · ${gl.currency}`} onClose={() => setGl(null)}><List flat dates path={`/accounting/ledger/${gl.code}`} fixed={{ currency: gl.currency }} columns="booking_date txn_id kind description side:val amount amount_pln" /></Modal>}
    </>
  )
}

function Journals() {
  const i = useI18n()
  const [id, setId] = useState<number | null>(null)
  const KINDS = ['ACCRUAL', 'CARD', 'CASH_DEPOSIT', 'CASH_WITHDRAWAL', 'DEPOSIT_OPENING', 'DEPRECIATION', 'FEE', 'FX_REVALUATION', 'FX_SPOT', 'INTEREST', 'INVOICE', 'LOAN_DISBURSEMENT', 'LOAN_REPAYMENT', 'PAYMENT', 'PAYMENT_IN', 'PAYMENT_RETURN', 'PAYROLL', 'PROVISION', 'REVALUATION', 'REVERSAL', 'SECURITIES', 'SETTLEMENT', 'TRADE_FINANCE', 'TREASURY'] as const
  return (
    <>
      <List path="/core/journals" dates search={i.t('findTransaction')} onRow={r => setId(r.id)} filters={[{ key: 'kind', options: KINDS }]} columns={[...cols('txn_id booking_date kind description reference author amount_pln'), { key: 'reversed', render: r => (r.reversed ? <Status tone="warn">{i.t('reversed')}</Status> : r.reversal_of ? <Status tone="idle">{i.v('REVERSAL')}</Status> : '–') }]} />
      {id && <Journal id={id} close={() => setId(null)} />}
    </>
  )
}
function Journal({ id, close }: { id: number; close: () => void }) {
  const i = useI18n()
  return (
    <Modal wide title={i.t('ledgerTransaction')} onClose={close}><Load path={`/core/journals/${id}`}>{j => <>
      <Facts data={j} spec="txn_id kind booking_date value_date created_at author source_service reference audit_ref:mono idempotency_key:mono" />
      <p style={{ marginTop: 10 }}>{j.description}</p>
      <Table sortable={false} rows={j.entries} columns={['line_no:num', 'gl_code:mono', 'gl:loc', 'account', { key: 'debit', type: 'num', render: e => (e.side === 'D' ? i.amount(e.amount, e.currency) : '') }, { key: 'credit', type: 'num', render: e => (e.side === 'C' ? i.amount(e.amount, e.currency) : '') }, 'currency', 'amount_pln']} />
      <p style={{ marginTop: 10 }}><small>{i.t('contentHash')}</small><br /><span className="mono" style={{ whiteSpace: 'normal', overflowWrap: 'anywhere' }}>{j.content_hash}</span></p>
      {!j.reversal_of && !j.reversed_by && <div className="actions"><FormButton danger label={i.t('reverse')} perm="accounting.post" path={`/core/journals/${id}/reverse`} note={i.t('reverseNote')} fields={[F('reason', 'textarea')]} /></div>}
    </>}</Load></Modal>
  )
}

function Adjustments() {
  const i = useI18n()
  const gl = { from: '/accounting/chart', as: (r: any) => [r.code, `${r.code} ${i.loc(r)}`] as [string, string] }
  return (
    <Panel title={i.t('adjustments')} actions={<FormButton primary label={i.t('newAdjustment')} perm="accounting.post" path="/accounting/adjustments" note={i.t('adjustmentNote')} transform={b => ({ reason: b.reason, entries: [{ gl_code: b.debit_account, side: 'D', amount: b.amount, currency: b.currency }, { gl_code: b.credit_account, side: 'C', amount: b.amount, currency: b.currency }] })}
      fields={[F('debit_account', 'select', { ...gl, wide: true }), F('credit_account', 'select', { ...gl, wide: true }), F('amount', 'money'), F('currency', 'select', { options: pairs, value: 'PLN' }), F('reason', 'textarea', { hint: i.t('atLeast10') })]} />}>
      <Load path="/accounting/adjustments">{d => <Table rows={d} columns={['reason', { key: 'entries', render: r => r.entries.map((e: any, n: number) => <div key={n} className="mono">{i.v(e.side)} {e.gl_code} {i.money(e.amount, e.currency)}</div>) }, { key: 'reverses_txn', type: 'mono' }, 'prepared_by', 'created_at', 'txn_id', 'status']} />}</Load>
    </Panel>
  )
}

function Invoices() {
  const i = useI18n()
  return <List path="/accounting/invoices" filters={[{ key: 'kind', options: ['PAYABLE', 'RECEIVABLE'] }, { key: 'status', options: ['IN_APPROVAL', 'POSTED', 'PAID', 'REJECTED'] }]}
    actions={<FormButton primary label={i.t('newInvoice')} perm="accounting.post" path="/accounting/invoices" fields={[F('kind', 'select', { options: ['PAYABLE', 'RECEIVABLE'], value: 'PAYABLE' }), F('number'), F('party'), F('party_nip', 'text', { max: 13 }), F('gl_code', 'select', { wide: true, from: '/accounting/chart', as: r => [r.code, `${r.code} ${i.loc(r)}`] }), F('net', 'money'), O('vat', 'money'), F('issued_on', 'date'), F('due_on', 'date'), F('description', 'text', { wide: true })]} />}
    columns={['kind', 'number', 'party', 'party_nip:mono', 'gl_code:mono', 'net', 'vat', 'gross', 'issued_on', 'due_on', { key: 'overdue', render: r => (r.overdue ? <Status tone="bad">{i.t('late')}</Status> : '–') }, 'status', { key: 'do', label: '', render: r => r.status === 'POSTED' && <Action small label={i.t('settle')} perm="accounting.approve" path={`/accounting/invoices/${r.id}/settle`} confirm={i.t('settleAsk', { amount: i.money(r.gross) })} /> }]} />
}

function Reconciliation() {
  const i = useI18n()
  const me = useMe()
  const [id, setId] = useState<number | null>(null)
  return (
    <Load path="/accounting/reconciliations">{d => <>
      <Grid>
        <Panel title={i.t('ownAccounts')}><Table rows={d.accounts} columns="number:mono currency balance" /></Panel>
        <Panel title={i.t('externalStatements')} actions={<FormButton label={i.t('sandboxStatement')} perm="accounting.post" path={b => `/accounting/reconciliations/sandbox/${b.account_id}/${b.statement_date}`} onDone={r => setId(r.id)} fields={[F('account_id', 'select', { numeric: true, options: d.accounts.map((a: any) => [a.id, a.number]) }), F('statement_date', 'date', { value: lastDay(me.business_date) })]} />}><Table rows={d.statements} onRow={r => setId(r.id)} columns="account:mono statement_date closing lines:num unmatched:num" /></Panel>
      </Grid>
      {id && <Modal wide title={i.t('bankReconciliation')} onClose={() => setId(null)}><Load path={`/accounting/reconciliations/${id}`}>{s => <>
        <Kpis><Kpi label={i.t('statementBalance')} value={i.money(s.closing, s.currency)} /><Kpi label={i.t('ledgerBalance')} value={i.money(s.ledger_balance, s.currency)} /><Kpi label={i.t('difference')} value={i.money(s.difference, s.currency)} tone={Number(s.unmatched) ? 'warn' : 'good'} note={i.t('unmatchedLines', { n: s.unmatched })} /></Kpis>
        <Table rows={s.lines} columns={['reference', 'description', { key: 'amount', type: 'num', render: l => i.amount(l.amount, s.currency) }, 'status', 'note', { key: 'do', label: '', render: l => l.status === 'UNMATCHED' && <FormButton small label={i.t('explain')} perm="accounting.post" path={`/accounting/reconciliations/lines/${l.id}/explain`} fields={[F('note', 'textarea')]} /> }]} />
      </>}</Load></Modal>}
    </>}</Load>
  )
}

function Periods() {
  const i = useI18n()
  const [p, setP] = useState<any>(null)
  return (
    <Panel title={i.t('financialClose')}>
      <Load path="/accounting/periods">{d => <Table rows={d} onRow={setP} columns={['code', 'starts_on', 'ends_on', 'status:val', 'closed_by_name', 'closed_at']} />}</Load>
      {p && <Modal title={`${i.t('period')} ${p.code}`} onClose={() => setP(null)}><Load path={`/accounting/periods/${p.id}/checks`}>{c => <>
        <Table sortable={false} rows={c} columns={['check:val', { key: 'result', render: x => <Status tone={x.passed ? 'good' : p.status === 'CLOSED' ? 'idle' : 'bad'}>{i.t(x.passed ? 'passed' : 'failed')}</Status> }]} />
        {p.status === 'OPEN' && <footer><Action primary label={i.t('closePeriod')} perm="accounting.close" path={`/accounting/periods/${p.id}/close`} disabled={c.some((x: any) => !x.passed)} confirm={i.t('closePeriodAsk')} /></footer>}
      </>}</Load></Modal>}
    </Panel>
  )
}
