import { useSearchParams } from 'react-router-dom'
import { useI18n } from '../i18n'
import { useApi } from '../lib/api'
import { useCan, useMe } from '../lib/session'
import { Grid, Kpi, Kpis, Load, Page, Panel, Status } from '../ui/basics'
import { Chart, type ChartProps } from '../ui/chart'
import { Table, type Col } from '../ui/table'

const CHART_UNITS: Record<string, ChartProps['unit']> = { PLN: 'PLN', COUNT: 'COUNT', RATIO: 'RATIO' }

/** Draws any management view; the server decides what it holds. */
export function View({ data }: { data: any }) {
  const i = useI18n()
  const value = (v: any, unit: string) => (unit === 'PLN' ? i.compact(v, 'PLN') : unit === 'RATIO' ? i.pct(v, 1) : i.num(v))
  const cell = (r: any, key: string, unit: string) => {
    const x = r[key]
    if (key === 'name' && r.name_en) return i.loc(r)
    switch (unit === 'LIMIT' ? r.unit : unit) {
      case 'PLN': return i.amount(x)
      case 'RATIO': return i.pct(x)
      case 'COUNT': return i.num(x)
      case 'NUMBER': return i.num(x, 2)
      case 'RATE': return i.rate(x)
      case 'DATE': return i.date(x)
      case 'KEY': return i.v(x)
      case 'STATUS': return <Status code={x} />
      default: return x ?? '–'
    }
  }
  const columns = (t: any): Col[] => t.columns.map((c: any) => ({ key: c.key, type: ['PLN', 'RATIO', 'COUNT', 'NUMBER', 'RATE', 'LIMIT'].includes(c.unit) ? 'num' : 'text', render: (r: any) => cell(r, c.key, c.unit) }))
  return (
    <>
      <Kpis>{data.kpis.map((k: any) => <Kpi key={k.key} label={i.v(k.key)} value={value(k.value, k.unit)} previous={k.previous} now={Number(k.value)} good={k.good} />)}</Kpis>
      <Grid cols={2}>{data.charts.map((c: any) => <Panel key={c.key} title={i.v(c.key)}><Chart type={c.type} data={c.data} x={c.x} series={c.series} unit={CHART_UNITS[c.unit] ?? 'PLN'} label={i.v(c.key)} /></Panel>)}</Grid>
      {data.tables.map((t: any) => <Panel key={t.key} title={i.v(t.key)}><Table columns={columns(t)} rows={t.rows} sortable={false} /></Panel>)}
    </>
  )
}

export default function Dashboard() {
  const i = useI18n()
  const can = useCan()
  const me = useMe()
  const [params, set] = useSearchParams()
  const views = useApi(can('reporting.executive') || me.roles.some(r => r.startsWith('HEAD_')) ? '/reporting/views' : null)
  const names: string[] = views.data?.views ?? []
  const whole = can('reporting.executive') && ['CEO', 'CFO', 'CRO', 'AUDITOR'].some(r => me.roles.includes(r))
  const active = params.get('view') ?? views.data?.own ?? (whole ? 'BANK' : names[0])
  const report = useApi(active ? (active === 'BANK' ? '/reporting/executive' : `/reporting/views/${active}`) : null)
  if (!can('reporting.executive') && !names.length) return <Work />
  return (
    <Page title={i.t('nav_dashboard')} sub={report.data && <>{i.t('asOf')} {i.date(report.data.business_date)}{report.data.compared_to && <> · {i.t('comparedTo')} {i.date(report.data.compared_to)}</>}</>}>
      <nav className="tabs" role="tablist">
        {[...(whole ? ['BANK'] : []), ...names].map(n => <button key={n} role="tab" aria-selected={n === active} onClick={() => set({ view: n }, { replace: true })}>{i.v(`view_${n}`)}</button>)}
      </nav>
      <Load of={active ? report : views}>{d => (d.kpis ? <View data={d} /> : null)}</Load>
    </Page>
  )
}

/** The first page of employees who have no management view. */
function Work() {
  const i = useI18n()
  const can = useCan()
  const me = useMe()
  const approvals = useApi('/identity/approvals?status=PENDING&limit=8')
  const monitor = useApi(can('payments.view') ? '/payments/monitor' : null)
  const apps = useApi(can('lending.view') ? '/lending/applications?limit=8' : null)
  const tasks = useApi(can('org.view') ? '/organisation/tasks?limit=8' : null)
  const kyc = useApi(can('compliance.view') ? '/compliance/dashboard' : null)
  const m = monitor.data?.today
  return (
    <Page title={i.t('nav_dashboard')} sub={`${me.display_name} · ${i.date(me.business_date)}`}>
      <Kpis>
        <Kpi label={i.t('nav_approvals')} value={i.num(me.pending_approvals)} />
        {m && <><Kpi label={i.v('daily_volume')} value={i.compact(m.volume_pln, 'PLN')} /><Kpi label={i.v('payments_processed')} value={i.num(m.processed)} /><Kpi label={i.v('payments_pending')} value={i.num(m.pending)} /></>}
        {kyc.data && <><Kpi label={i.v('alerts_open')} value={i.num(kyc.data.open_alerts)} /><Kpi label={i.v('screenings_open')} value={i.num(kyc.data.open_screenings)} /></>}
      </Kpis>
      <Grid cols={2}>
        <Panel title={i.t('waitingForDecision')}><Load of={approvals}>{d => <Table columns="operation title amount_pln requested_at" rows={d} link={() => '/approvals'} />}</Load></Panel>
        {tasks.data && <Panel title={i.t('tasks')}><Table columns="title priority:val due_on status" rows={tasks.data.items} link={() => '/administration?tab=tasks'} /></Panel>}
        {apps.data && <Panel title={i.t('applications')}><Table columns="reference customer amount status" rows={apps.data.items} link={r => `/loans/applications/${r.id}`} /></Panel>}
        {monitor.data && <Panel title={i.v('daily_volumes')}><Chart type="bar" data={monitor.data.daily} x="date" series={['volume_pln']} /></Panel>}
      </Grid>
    </Page>
  )
}
