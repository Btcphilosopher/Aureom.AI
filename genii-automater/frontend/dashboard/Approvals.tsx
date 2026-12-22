import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { api, useApi } from '../components/api'
import { sentence, when } from '../components/format'
import type { Approval, Dict, Question } from '../components/types'
import { Button, Empty, Facts, Field, LevelMark, Loaded, Note, Page, Panel, State, Tabs, TextField, useAction, useCan } from '../components/ui'
import { Value } from '../components/values'

const DECISION = ['/approvals', '/executions', '/overview', '/notifications']
interface Attestation { field: string; wording: string; required: boolean; type: string }

/** One request in full, with the controls to decide it. What is approved is exactly what is shown. */
export function Request({ request, onDone }: { request: Approval; onDone?: () => void }) {
  const can = useCan()
  const allowed = request.kind === 'approval' ? can('approvals:decide') : can('automation:run')
  const pending = request.state === 'pending'
  return (
    <div className="stack">
      {request.kind === 'approval' ? <Preview preview={request.preview} /> : null}
      {!pending ? (
        <Note kind={request.state === 'rejected' ? 'critical' : 'info'}><State value={request.state} /> {when(request.decided_at)}{request.reason && <>: {request.reason}</>}</Note>
      ) : !allowed ? (
        <Note>{request.kind === 'approval' ? 'Your role cannot approve or reject. An approver or administrator has to decide.' : 'Your role cannot answer questions from a run.'}</Note>
      ) : request.kind === 'approval' ? <Decide request={request} onDone={onDone} /> : <Answer request={request} onDone={onDone} />}
    </div>
  )
}

const ORDER = ['message', 'summary', 'why', 'warnings', 'changed_since_approval']
function Preview({ preview }: { preview: Dict }) {
  const { attestations: _, steps, ...rest } = preview
  const names = Object.keys(rest).filter((k) => { const v = rest[k]; return v !== null && v !== '' && v !== undefined && !(Array.isArray(v) && !v.length) && !(typeof v === 'object' && !Array.isArray(v) && !Object.keys(v as object).length) })
  const lead = ORDER.filter((k) => names.includes(k) && typeof rest[k] === 'string')
  const small = names.filter((k) => !lead.includes(k) && typeof rest[k] !== 'object')
  const large = names.filter((k) => !lead.includes(k) && typeof rest[k] === 'object')
  const title: Record<string, string> = { show: 'What was checked', values: 'Values that will be sent', files: 'Files' }
  return (
    <div className="stack">
      {lead.map((k) => (k === 'summary' || k === 'message' ? <p key={k} style={{ fontSize: 15 }}>{String(rest[k])}</p> : <Note key={k} kind="warning">{String(rest[k])}</Note>))}
      {Array.isArray(steps) && steps.map((s, i) => {
        const { title: name, level, step: _step, connector, values, ...content } = s as Dict
        const many = Array.isArray(values)
        if (connector !== content.application) content.connector = connector
        if (!many) content.values = values
        return (
          <div key={i} className="paper stack s">
            <div className="row between"><h3>{String(name)}</h3><LevelMark level={Number(level)} /></div>
            <Value value={content} />
            {many && <><h3>{values.length} items</h3><div className="panel"><Value value={values} /></div></>}
          </div>
        )
      })}
      {small.length > 0 && <Facts rows={small.map((k) => [sentence(k), <Value key={k} value={rest[k]} />])} />}
      {large.map((k) => <div key={k} className="stack s"><h3>{title[k] ?? sentence(k)}</h3>{k === 'show' || k === 'values' || Array.isArray(rest[k]) ? <div className={Array.isArray(rest[k]) && typeof (rest[k] as unknown[])[0] === 'object' ? 'panel' : ''}><Value value={rest[k]} /></div> : <div className="paper"><Value value={rest[k]} /></div>}</div>)}
    </div>
  )
}

function Decide({ request, onDone }: { request: Approval; onDone?: () => void }) {
  const [reason, setReason] = useState('')
  const [rejecting, setRejecting] = useState(false)
  const wanted = (request.preview.attestations as Attestation[] | undefined) ?? []
  const [given, setGiven] = useState<Dict>({})
  const open = wanted.some((a) => a.required && !given[a.field])
  const decide = useAction((approve: boolean) => api.post(`/approvals/${request.id}/${approve ? 'approve' : 'reject'}`, approve ? { reason, attestations: given } : { reason }), { refresh: DECISION, done: 'Recorded', then: onDone })
  return (
    <div className="paper stack">
      {wanted.length > 0 && (
        <div className="stack s">
          <h3>Declarations only you can make</h3>
          {wanted.map((a) => a.type === 'checkbox'
            ? <label key={a.field} className="check"><input type="checkbox" checked={Boolean(given[a.field])} onChange={(e) => setGiven({ ...given, [a.field]: e.target.checked || undefined })} /><span>{a.wording}{!a.required && <span className="muted"> (optional)</span>}</span></label>
            : <TextField key={a.field} label={a.wording} value={String(given[a.field] ?? '')} onChange={(v) => setGiven({ ...given, [a.field]: v || undefined })} />)}
        </div>
      )}
      {rejecting && <TextField label="Why are you rejecting this?" autoFocus value={reason} onChange={setReason} hint="Kept with the run, so that others can see what to change" />}
      <div className="row">
        {rejecting ? (
          <><Button look="danger" busy={decide.isPending} disabled={!reason.trim()} onClick={() => decide.mutate(false)}>Reject</Button><Button onClick={() => setRejecting(false)}>Back</Button></>
        ) : (
          <><Button look="primary" busy={decide.isPending} disabled={open} onClick={() => decide.mutate(true)}>Approve</Button><Button look="danger" onClick={() => setRejecting(true)}>Reject</Button></>
        )}
        <span className="muted small grow">{request.kind === 'approval' && 'Your approval covers exactly this content. If anything changes, you are asked again.'}</span>
      </div>
    </div>
  )
}

function Answer({ request, onDone }: { request: Approval; onDone?: () => void }) {
  const questions = (request.preview.fields as Question[]) ?? []
  const { fields: _, ledger: _ledger, attempt: _attempt, summary, message, ...context } = request.preview
  const [answers, setAnswers] = useState<Dict>(() => Object.fromEntries(questions.filter((q) => q.found !== null && q.found !== undefined && q.found !== '').map((q) => [q.name, q.found])))
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [stopping, setStopping] = useState(false)
  const [reason, setReason] = useState('')
  const send = useAction((ok: boolean) => api.post(`/approvals/${request.id}/${ok ? 'approve' : 'reject'}`, ok ? { answers } : { reason }), { refresh: DECISION, done: 'Recorded', then: onDone })
  const submit = () => send.mutate(true, { onError: (e) => setErrors(((e.detail as Dict)?.fields as Record<string, string>) ?? {}) })
  const set = (name: string, v: unknown) => { setAnswers({ ...answers, [name]: v }); setErrors({ ...errors, [name]: '' }) }
  return (
    <div className="stack">
      {Boolean(summary || message) && <p>{String(summary || message)}</p>}
      {Object.keys(context).length > 0 && <Value value={context} />}
      <div className="form">
        {questions.map((q) => (
          <Field key={q.name} label={<>{q.label}{!q.required && <span className="muted" style={{ fontWeight: 400 }}> (optional)</span>}</>} hint={q.reason || q.help} error={errors[q.name]}>
            {(id) => (
              <>
                {q.options?.length ? (
                  <select id={id} className="input" value={String(answers[q.name] ?? '')} onChange={(e) => set(q.name, e.target.value)}><option value="">Choose</option>{q.options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}</select>
                ) : q.type === 'boolean' || q.type === 'checkbox' ? (
                  <label className="check"><input id={id} type="checkbox" checked={Boolean(answers[q.name])} onChange={(e) => set(q.name, e.target.checked)} /><span>Yes</span></label>
                ) : q.type === 'multiline' || q.type === 'address' ? (
                  <textarea id={id} className="input" rows={3} value={String(answers[q.name] ?? '')} onChange={(e) => set(q.name, e.target.value)} />
                ) : (
                  <input id={id} className={`input ${errors[q.name] ? 'bad' : ''}`} type={q.type === 'date' && !answers[q.name] ? 'date' : 'text'} value={String(answers[q.name] ?? '')} onChange={(e) => set(q.name, e.target.value)} />
                )}
                {(q.alternatives ?? []).length > 0 && <div className="chips">{q.alternatives!.map((a, i) => <button key={i} type="button" className="chip" onClick={() => set(q.name, a.value)}><span>{String(a.value)}</span>{a.source && <span className="muted mono small">{a.source}</span>}</button>)}</div>}
              </>
            )}
          </Field>
        ))}
      </div>
      {stopping && <TextField label="Why should this stop?" value={reason} onChange={setReason} autoFocus />}
      <div className="row">
        {stopping ? <><Button look="danger" busy={send.isPending} disabled={!reason.trim()} onClick={() => send.mutate(false)}>Stop here</Button><Button onClick={() => setStopping(false)}>Back</Button></>
          : <><Button look="primary" busy={send.isPending} onClick={submit}>{questions.length ? 'Send the answers' : 'Done, continue'}</Button><Button look="danger" onClick={() => setStopping(true)}>I cannot provide this</Button></>}
      </div>
    </div>
  )
}

export function Approvals() {
  const { id } = useParams()
  const [tab, setTab] = useState<'pending' | 'decided'>('pending')
  const go = useNavigate()
  const waiting = useApi<Approval[]>('/approvals')
  const all = useApi<Approval[]>('/approvals?state=', { enabled: tab === 'decided' })
  const one = useApi<Approval>(`/approvals/${id}`, { enabled: Boolean(id) })
  const list = tab === 'pending' ? waiting : { ...all, data: all.data?.filter((a) => a.state !== 'pending') }
  const current = one.data && id ? one.data : tab === 'pending' && !id ? waiting.data?.[0] : undefined
  return (
    <Page title="Approval Queue" about="Consequential steps stop here until a person decides. Requests for missing information wait here too.">
      <Tabs value={tab} onChange={(t) => { setTab(t); go('/approvals') }} options={[['pending', `Waiting (${waiting.data?.length ?? 0})`], ['decided', 'Decided']]} />
      <div className={list.data?.length || id ? 'columns queue' : ''}>
        <Panel flush>
          <Loaded query={list}>
            {(rows) => rows.length === 0 ? <Empty>{tab === 'pending' ? 'Nothing is waiting for a decision.' : 'No decisions yet.'}</Empty> : (
              <div className="list">
                {rows.map((a) => (
                  <Link key={a.id} to={`/approvals/${a.id}`} className={a.id === current?.id ? 'on' : ''}>
                    <span className="grow"><strong style={{ fontWeight: 580 }}>{a.title}</strong><br /><span className="small muted">{a.automation}, {when(a.decided_at ?? a.created_at)}</span></span>
                    {tab === 'decided' ? <State value={a.state} bare /> : a.kind === 'approval' ? <LevelMark level={a.level} bare /> : <State value="waiting_input" bare />}
                  </Link>
                ))}
              </div>
            )}
          </Loaded>
        </Panel>
        {current ? (
          <Panel key={current.id} title={current.title} actions={<div className="row">{current.kind === 'approval' && <LevelMark level={current.level} />}<Link to={`/runs/${current.execution_id}`}>Open the run</Link></div>}>
            <Request request={current} onDone={() => go('/approvals')} />
          </Panel>
        ) : one.error ? <Note kind="critical">{one.error.message}</Note> : <p className="muted" style={{ padding: 16 }}>{list.data?.length ? 'Choose a request to see it in full.' : ''}</p>}
      </div>
    </Page>
  )
}
