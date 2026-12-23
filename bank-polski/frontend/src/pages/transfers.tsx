import { useNavigate } from 'react-router-dom'
import { useI18n } from '../i18n'
import { useApi } from '../lib/api'
import { Load, Page, Panel, Tabs, useToast } from '../ui/basics'
import { F, Form, O, currency, type Field } from '../ui/form'
import { Table } from '../ui/table'

/** The same transfer forms serve employees (any account) and customers (their own accounts). */
export function transferFields(i: ReturnType<typeof useI18n>, account: Field) {
  const common = [F('title', 'text', { wide: true, max: 140 }), O('execute_on', 'date', { hint: i.t('executeHint') })]
  return {
    domestic: [account, F('creditor_name', 'text', { max: 140 }), F('creditor_iban', 'iban', { hint: i.t('ibanHint') }), F('amount', 'money', { hint: 'PLN' }), ...common, O('instant', 'bool', { hint: i.t('instantHint') })],
    sepa: [account, F('creditor_name', 'text', { max: 140 }), F('creditor_iban', 'iban'), F('amount', 'money', { hint: 'EUR' }), ...common],
    swift: [account, F('creditor_name', 'text', { max: 140 }), F('creditor_iban', 'iban', { label: i.t('accountOrIban') }), F('creditor_bic', 'text', { max: 11 }), F('creditor_country', 'text', { max: 2, hint: i.t('countryHint') }), F('amount', 'money'), currency({ value: 'USD' }), F('charge_bearer', 'select', { options: ['SHA', 'OUR', 'BEN'], value: 'SHA' }), ...common],
    tax: [account, F('identifier', 'text', { max: 11, hint: i.t('identifierHint') }), F('form', 'select', { options: ['PIT-37', 'PIT-4R', 'PIT-5', 'VAT-7', 'VAT-7K', 'CIT-8', 'PCC-3'].map(x => [x, x] as [string, string]) }), F('period', 'text', { hint: i.t('periodHint') }), F('amount', 'money', { hint: 'PLN' }), O('execute_on', 'date')],
    standing: [{ ...account, name: 'account_id' }, F('creditor_name', 'text', { max: 140 }), F('creditor_iban', 'iban'), F('amount', 'money', { hint: 'PLN' }), F('frequency', 'select', { options: ['WEEKLY', 'MONTHLY', 'QUARTERLY', 'YEARLY'], value: 'MONTHLY' }), F('start_on', 'date'), O('end_on', 'date'), F('title', 'text', { wide: true, max: 140 })],
    batch: [{ ...account, name: 'account_id' }, F('kind', 'select', { options: ['SALARY', 'BULK'], value: 'SALARY' }), F('content', 'file', { wide: true, label: i.t('paymentFile'), hint: i.t('fileHint') })],
  } satisfies Record<string, Field[]>
}

export default function Transfers() {
  const i = useI18n()
  const nav = useNavigate()
  const toast = useToast()
  const account = F('debtor_account_id', 'account', { wide: true, filter: { status: 'ACTIVE' } })
  const fields = transferFields(i, account)
  const recent = useApi('/payments?limit=12&direction=OUT')
  const sent = (r: any) => { toast(i.v(r.status)); nav(`/payments/${r.id}`) }
  const form = (list: Field[], transform?: (b: any) => any) => <Panel><Form fields={list} path="/payments" transform={transform} submitLabel={i.t('sendPayment')} onDone={sent} /></Panel>
  return (
    <Page title={i.t('nav_transfers')} sub={i.t('transfersSub')}>
      <Tabs tabs={[
        { key: 'domestic', label: i.t('domestic'), body: () => form(fields.domestic, b => ({ ...b, currency: 'PLN' })) },
        { key: 'sepa', label: 'SEPA', body: () => form(fields.sepa, b => ({ ...b, currency: 'EUR', rail: 'SEPA' })) },
        { key: 'swift', label: 'SWIFT', body: () => form(fields.swift) },
        { key: 'tax', label: i.t('taxPayment'), body: () => <Panel><Form fields={fields.tax} path="/payments/tax" submitLabel={i.t('sendPayment')} onDone={sent} /></Panel> },
        { key: 'standing', label: i.t('standingOrder'), body: () => <Panel><Form fields={fields.standing} path="/payments/standing-orders" resetAfter /></Panel> },
        { key: 'mandate', label: i.t('directDebit'), body: () => <Panel><Form resetAfter path="/payments/mandates" fields={[F('account_id', 'account', { wide: true }), F('reference', 'text', { max: 35 }), F('creditor_name'), F('creditor_nip', 'text', { max: 13 }), F('creditor_iban', 'iban'), O('max_amount', 'money')]} /></Panel> },
        { key: 'batch', label: i.t('batchFile'), body: () => <BatchForm fields={fields.batch} path="/payments/batches" /> },
      ]} />
      <Panel title={i.t('recentTransfers')}><Load of={recent}>{d => <Table rows={d.items} columns="reference debtor_name creditor_name title amount currency rail status" link={r => `/payments/${r.id}`} />}</Load></Panel>
    </Page>
  )
}

export function BatchForm({ fields, path }: { fields: Field[]; path: string }) {
  const i = useI18n()
  return <Panel><Form fields={fields} path={path} resetAfter submitLabel={i.t('submitFile')}>{values => values.content && <pre>{String(values.content).split('\n').slice(0, 6).join('\n')}</pre>}</Form></Panel>
}
