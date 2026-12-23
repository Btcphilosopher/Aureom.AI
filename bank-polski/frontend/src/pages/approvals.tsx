import { useState } from 'react'
import { useI18n } from '../i18n'
import { useSend } from '../lib/api'
import { useMe } from '../lib/session'
import { ErrorNote, Load, Modal, Page, Panel, Status, Tabs, useToast } from '../ui/basics'
import { Table } from '../ui/table'

/** The maker-checker inbox. Also used by companies for their own payments. */
export default function Approvals() {
  const i = useI18n()
  const [open, setOpen] = useState<any>(null)
  const list = (query: string) => <Panel><Load path={`/identity/approvals?${query}`}>{d => <Table rows={d} onRow={setOpen} empty={i.t('noApprovals')} columns={[{ key: 'operation', render: r => i.v(r.operation.replace('.', '_')) }, 'title', 'amount_pln', 'requested_by_name', 'requested_at', { key: 'votes', type: 'num', render: r => `${r.approvals} / ${r.required}` }, 'status']} />}</Load></Panel>
  return (
    <Page title={i.t('nav_approvals')} sub={i.t('fourEyes')}>
      <Tabs tabs={[{ key: 'waiting', label: i.t('waitingForDecision'), body: () => list('status=PENDING') }, { key: 'mine', label: i.t('myRequests'), body: () => list('status=&mine=true') }, { key: 'past', label: i.t('decided'), body: () => list('status=') }]} />
      {open && <Request r={open} close={() => setOpen(null)} />}
    </Page>
  )
}

function Request({ r, close }: { r: any; close: () => void }) {
  const i = useI18n()
  const me = useMe()
  const toast = useToast()
  const { run, busy } = useSend()
  const [comment, setComment] = useState('')
  const [error, setError] = useState<unknown>(null)
  const vote = async (decision: 'APPROVE' | 'REJECT') => {
    setError(null)
    try { const x = await run(`/identity/approvals/${r.id}/vote`, { decision, comment: comment || null }); toast(i.v(x.status ?? 'DONE')); close() } catch (e) { setError(e) }
  }
  const voted = r.votes.some((v: any) => v.user === me.display_name)
  return (
    <Modal title={i.v(r.operation.replace('.', '_'))} onClose={close}>
      <h3 style={{ marginBottom: 8 }}>{r.title}</h3>
      <dl className="facts c1">
        {r.amount_pln !== null && <div><dt>{i.f('amount_pln')}</dt><dd>{i.money(r.amount_pln)}</dd></div>}
        <div><dt>{i.f('requested_by_name')}</dt><dd>{r.requested_by_name}</dd></div><div><dt>{i.f('requested_at')}</dt><dd>{i.time(r.requested_at)}</dd></div><div><dt>{i.f('approvals')}</dt><dd>{r.approvals} / {r.required}</dd></div><div><dt>{i.f('status')}</dt><dd><Status code={r.status} /></dd></div>
        {Object.entries(r.payload ?? {}).filter(([, x]) => typeof x !== 'object').map(([k, x]) => <div key={k}><dt>{i.f(k)}</dt><dd>{String(x)}</dd></div>)}
      </dl>
      {r.votes.length > 0 && <Table sortable={false} rows={r.votes} columns="user decision:status comment at:time" />}
      {r.status === 'PENDING' && (r.own ? <div className="note">{i.t('ownRequest')}</div> : voted ? <div className="note">{i.t('alreadyVoted')}</div> : <>
        <div className="field"><label htmlFor="comment">{i.f('comment')} <small>({i.t('optional')})</small></label><textarea id="comment" rows={2} value={comment} maxLength={500} onChange={e => setComment(e.target.value)} /></div>
        <ErrorNote error={error} />
        <footer><button type="button" className="danger" disabled={busy} onClick={() => vote('REJECT')}>{i.t('reject')}</button><button type="button" className="primary" disabled={busy} onClick={() => vote('APPROVE')}>{i.t('approve')}</button></footer>
      </>)}
    </Modal>
  )
}
