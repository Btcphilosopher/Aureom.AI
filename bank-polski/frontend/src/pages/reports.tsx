import { useState } from 'react'
import { useI18n } from '../i18n'
import { download } from '../lib/api'
import { Grid, Kpi, Kpis, Load, Modal, Page, Panel } from '../ui/basics'
import { F, FormButton } from '../ui/form'
import { List, Table } from '../ui/table'
import { BalanceSheet, CashFlowTable, IncomeStatement } from './accounting'

export default function Reports() {
  const i = useI18n()
  const [id, setId] = useState<number | null>(null)
  return (
    <Page title={i.t('nav_reports')} sub={i.t('reportsSub')} actions={<FormButton primary label={i.t('newReport')} perm="reporting.executive" path="/reporting/reports" onDone={r => setId(r.id)} fields={[F('period_from', 'date'), F('period_to', 'date')]} />}>
      <List path="/reporting/reports" onRow={r => setId(r.id)} filters={[{ key: 'frequency', options: ['DAILY', 'MONTHLY', 'QUARTERLY', 'ANNUAL', 'AD_HOC'] }]} columns="code:val frequency period_from period_to created_at" />
      {id && <Modal wide title={i.t('report')} onClose={() => setId(null)}><Load path={`/reporting/reports/${id}`}>{r => <Report r={r} />}</Load></Modal>}
    </Page>
  )
}

function Report({ r }: { r: any }) {
  const i = useI18n()
  const c = r.content
  const k = c.risk
  return (
    <>
      <div className="actions" style={{ justifyContent: 'space-between' }}><h3>{i.v(r.frequency)} · {i.date(r.period_from)} – {i.date(r.period_to)}</h3><button type="button" onClick={() => void download(`/reporting/reports/${r.id}?format=csv`, `bank-polski-${r.frequency.toLowerCase()}-${r.period_to}.csv`)}>CSV</button></div>
      {k && <div style={{ marginTop: 12 }}><Kpis><Kpi label={i.v('capital_ratio')} value={i.pct(k.total_capital_ratio)} /><Kpi label="LCR" value={i.pct(k.lcr, 0)} /><Kpi label="NSFR" value={i.pct(k.nsfr, 0)} /><Kpi label={i.v('npl_ratio')} value={i.pct(k.npl_ratio)} /><Kpi label={i.v('loan_to_deposit')} value={i.pct(k.loan_to_deposit, 0)} /></Kpis></div>}
      <Grid>
        <Panel title={i.t('balanceSheet')}><BalanceSheet b={c.balance_sheet} /></Panel>
        <div><Panel title={i.t('incomeStatement')}><IncomeStatement c={c.income_statement} /></Panel>{c.cash_flow && <Panel title={i.t('cashFlow')}><CashFlowTable d={c.cash_flow} /></Panel>}<Panel title={i.t('nav_payments')}><Table rows={c.payments} columns="rail payments:num volume_pln" /></Panel></div>
      </Grid>
    </>
  )
}
