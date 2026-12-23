import { useI18n } from '../i18n'
import { Grid, Kpi, Kpis, Load, Page, Panel } from '../ui/basics'
import { Chart } from '../ui/chart'
import { List, Table } from '../ui/table'
import { OpenAccount } from './accounts'

export default function Deposits() {
  const i = useI18n()
  return (
    <Page title={i.t('nav_deposits')} actions={<OpenAccount family="TERM_DEPOSIT" label={i.t('openDeposit')} />}>
      <Load path="/accounts/deposits/summary">{d => {
        const sum = (families: string[]) => d.by_product.filter((p: any) => families.includes(p.family)).reduce((a: number, p: any) => a + Number(p.balance_pln), 0)
        const byFamily = ['CURRENT', 'SAVINGS', 'TERM_DEPOSIT', 'BUSINESS'].map(f => ({ family: f, balance: sum([f]) }))
        return <>
          <Kpis><Kpi label={i.v('customer_deposits')} value={i.compact(sum(['CURRENT', 'SAVINGS', 'TERM_DEPOSIT', 'BUSINESS']), 'PLN')} />{byFamily.map(f => <Kpi key={f.family} label={i.v(f.family)} value={i.compact(f.balance, 'PLN')} />)}</Kpis>
          <Grid>
            <Panel title={i.t('byProduct')}><Table rows={d.by_product} columns="name:loc currency accounts:num balance balance_pln avg_rate:pct" /></Panel>
            <Panel title={i.t('structure')}><Chart type="hbar" data={byFamily} x="family" series={['balance']} /></Panel>
          </Grid>
          <Panel title={i.t('maturingDeposits')}><Table rows={d.maturing} link={r => `/accounts/${r.id}`} columns="number:iban customer balance currency interest_rate:pct matures_on:date maturity_action:val" /></Panel>
        </>
      }}</Load>
      <List path="/accounts" fixed={{ family: 'TERM_DEPOSIT' }} search={i.t('findAccount')} link={r => `/accounts/${r.id}`} columns="number:iban customer product:loc balance currency interest_rate:pct opened_on matures_on:date status" size={25} />
    </Page>
  )
}
