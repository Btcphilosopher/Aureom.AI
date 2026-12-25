import { useMutation, useQuery } from '@tanstack/react-query'
import { Check, CircleDashed, FileText, History as Past, LoaderCircle, Play, X } from 'lucide-react'
import { useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { api, client, useRuns, useStudies } from '../lib/api'
import { count, ago, localTime, num, words } from '../lib/format'
import { chosen as picked, defaults, problems } from '../lib/schema'
import type { Operation, Run, Values, Version } from '../lib/types'
import { pathOf } from '../nav'
import { Form } from '../parts/Form'
import { Badge, Button, Dialog, Empty, Failed, Field, Loading, Note, Panel, Tabs, useComplain, useSay } from '../parts/ui'
import { MATURITY_TONE } from '../Shell'
import { useCatalogue, useDesk, useMay } from '../state'
import { Compare, RunList } from './Module'

type Tab = 'reports' | 'demonstration' | 'scenarios' | 'runs' | 'versions'
export function ReportsPage() {
  const [params, set] = useSearchParams()
  const tab = (params.get('tab') as Tab | null) ?? 'reports'
  return (
    <>
      <header className="page-head"><div><h1>Reports</h1><p>What was calculated, from which version, under which assumptions</p></div><Tabs label="Records" value={tab} onChange={(t) => set({ tab: t }, { replace: true })} options={[{ value: 'reports', label: 'Reports' }, { value: 'demonstration', label: 'Demonstration' }, { value: 'scenarios', label: 'Scenarios' }, { value: 'runs', label: 'Simulation history' }, { value: 'versions', label: 'Model versions' }]} /></header>
      {{ reports: <ReportList />, demonstration: <Demonstration />, scenarios: <Scenarios />, runs: <Runs />, versions: <Versions /> }[tab]}
    </>
  )
}

interface Report { id: string; title: string; state: string; error: string; version: number | null; author: string; created_at: string; parts: unknown[]; has_html: boolean; has_pdf: boolean }
function ReportList() {
  const q = useQuery({ queryKey: ['reports'], queryFn: () => api<Report[]>('/reports'), refetchInterval: (x) => (x.state.data?.some((r) => r.state === 'queued' || r.state === 'running') ? 3000 : false) })
  const [writing, setWriting] = useState(false)
  const may = useMay('run_study')
  if (!q.data) return <Loading />
  return (
    <Panel title="Engineering reports" side={may && <Button kind="primary" icon={<FileText size={15} />} onClick={() => setWriting(true)}>Write a report</Button>} flush>
      {q.data.length === 0 ? <Empty title="No reports yet">A report brings together results with their inputs, checks, assumptions, map and diagram.</Empty> : (
        <ul className="runs">{q.data.map((r) => <li key={r.id}><div><span className="run-title"><b>{r.title}</b>{r.state !== 'done' && <Badge tone={r.state === 'failed' ? 'critical' : 'info'}>{r.state === 'failed' ? 'Failed' : 'Being written'}</Badge>}</span>{r.error && <span className="run-text">{r.error}</span>}<small>{r.parts.length} {r.parts.length === 1 ? 'result' : 'results'}{r.version && `, model version ${r.version}`}, {r.author}, {localTime(r.created_at)}</small></div>{r.has_html && <a className="btn plain" href={`/api/reports/${r.id}/html`} target="_blank" rel="noreferrer">Open</a>}{r.has_pdf && <a className="btn plain" href={`/api/reports/${r.id}/pdf`} target="_blank" rel="noreferrer">PDF</a>}</li>)}</ul>
      )}
      {writing && <WriteReport onClose={() => setWriting(false)} />}
    </Panel>
  )
}

function WriteReport({ onClose }: { onClose: () => void }) {
  const { modelId } = useDesk()
  const runs = useRuns({ limit: 100 })
  const [f, set] = useState({ title: '', introduction: '' })
  const [ids, setIds] = useState<string[]>([])
  const usable = (runs.data ?? []).filter((r) => r.state === 'done' && r.status === 'ok').sort((a, b) => Number(b.model_id === modelId) - Number(a.model_id === modelId))
  const go = useMutation({ mutationFn: () => api('/reports', { body: { ...f, run_ids: ids } }), onSuccess: () => { void client.invalidateQueries({ queryKey: ['reports'] }); onClose() } })
  return (
    <Dialog wide title="Write a report" onClose={onClose} foot={<><span className="muted">{count(ids.length, 'result')}, in the order you tick them</span><span className="grow" /><Button onClick={onClose}>Cancel</Button><Button kind="primary" disabled={!f.title.trim() || !ids.length} busy={go.isPending} onClick={() => go.mutate()}>Write it</Button></>}>
      <Field label="Title"><input value={f.title} maxLength={200} onChange={(e) => set({ ...f, title: e.target.value })} /></Field>
      <Field label="Introduction" hint="Your own words. Everything else comes from the records."><textarea rows={3} value={f.introduction} onChange={(e) => set({ ...f, introduction: e.target.value })} /></Field>
      <Failed error={go.error} />
      <h3>Results</h3>
      {usable.length === 0 ? <p className="muted">Run a study first.</p> : <ul className="ticks">{usable.map((r) => <li key={r.id}><label><input type="checkbox" checked={ids.includes(r.id)} onChange={() => setIds(ids.includes(r.id) ? ids.filter((x) => x !== r.id) : [...ids, r.id])} /><span><b>{r.title}</b><small>{r.version ? `Model version ${r.version}, ` : ''}{ago(r.created_at)}</small></span></label></li>)}</ul>}
    </Dialog>
  )
}

interface Demo { id: string; state: string; error: string; model_id: string | null; report_id: string | null; created_at: string; steps: { number: number; title: string; purpose: string; state: string; summary: string; run_ids: string[]; seconds: number | null }[] }
function Demonstration() {
  const { open } = useDesk()
  const complain = useComplain()
  const may = useMay('run_study')
  const go = useNavigate()
  const q = useQuery({ queryKey: ['demonstrations'], queryFn: () => api<Demo[]>('/demonstrations'), refetchInterval: (x) => (x.state.data?.some((d) => d.state === 'queued' || d.state === 'running') ? 2000 : false) })
  const start = useMutation({ mutationFn: () => api('/demonstrations', { method: 'POST' }), onError: complain, onSuccess: () => client.invalidateQueries({ queryKey: ['demonstrations'] }) })
  const d = q.data?.[0]
  const active = d?.state === 'queued' || d?.state === 'running'
  const all = useStudies().data
  const runs = useRuns({ limit: 200 })
  const view = (id: string, path?: string) => { open(d!.model_id); void go(path ?? `${pathOf(runs.data?.find((r) => r.id === id)?.study ?? '')}?run=${id}`) }
  return (
    <>
      <Note>A small synthetic energy system of British character is built and studied in fourteen steps: from the network and its demand through power flow, dispatch, storage and forecast to lost plant, constraints, a report and the drawings. It represents no real network, plant or company.</Note>
      <Panel title={d ? `Demonstration of ${localTime(d.created_at)}` : 'Demonstration'} side={<>{d?.report_id && <a className="btn plain" href={`/api/reports/${d.report_id}/pdf`} target="_blank" rel="noreferrer"><FileText size={15} />Report</a>}{d?.model_id && !active && <><Button onClick={() => view('', '/')}>Control Centre</Button><Button onClick={() => view('', '/twin')}>Digital twin</Button></>}{may && <Button kind={d ? 'plain' : 'primary'} icon={<Play size={15} />} busy={start.isPending || active} onClick={() => start.mutate()}>{d ? 'Run it again' : 'Run the demonstration'}</Button>}</>} flush>
        {!d ? <Empty title="Not run yet">It takes about a minute and a half, and leaves a model, every result and a report behind.</Empty> : <>
          {d.error && <Note tone="critical">{d.error}</Note>}
          <ol className="steps">{d.steps.map((s) => <li key={s.number} className={s.state}>
            <i>{s.state === 'done' ? <Check size={14} /> : s.state === 'failed' ? <X size={14} /> : s.state === 'running' ? <LoaderCircle size={14} className="spin" /> : <CircleDashed size={14} />}</i>
            <div><b>{s.number}. {s.title}</b><p>{s.summary || s.purpose}</p>{s.run_ids.length > 0 && <span className="step-links">{s.run_ids.map((id) => { const r = runs.data?.find((x) => x.id === id); return <button key={id} type="button" className="link" disabled={!all} onClick={() => view(id)}>{r?.title ?? 'Result'}</button> })}</span>}</div>
            <small>{s.seconds !== null && `${num(s.seconds, 2)} s`}</small>
          </li>)}</ol>
        </>}
      </Panel>
    </>
  )
}

interface Scenario { id: string; name: string; description: string; study: string; inputs: Values; operations: Operation[]; model_id: string; created_at: string; runs: Run[] }
function Scenarios() {
  const { modelId, opened } = useDesk()
  const studies = useStudies().data
  const may = useMay('run_study')
  const complain = useComplain()
  const go = useNavigate()
  const q = useQuery({ queryKey: ['scenarios', modelId], queryFn: () => api<Scenario[]>(`/scenarios?model_id=${modelId}`), enabled: Boolean(modelId), refetchInterval: (x) => (x.state.data?.some((s) => s.runs.some((r) => r.state === 'queued' || r.state === 'running')) ? 2500 : false) })
  const [adding, setAdding] = useState(false)
  const [marks, setMarks] = useState<string[]>([])
  const run = useMutation({ mutationFn: (id: string) => api(`/scenarios/${id}/run`, { method: 'POST' }), onError: complain, onSuccess: () => client.invalidateQueries({ queryKey: ['scenarios'] }) })
  if (!opened) return <Empty title="No model open">Scenarios belong to a model. Open one first.</Empty>
  if (!q.data) return <Loading />
  const latest = q.data.flatMap((s) => s.runs.slice(0, 1).filter((r) => r.state === 'done'))
  return (
    <>
      {marks.length > 1 && <Compare ids={marks} />}
      <Panel title={`Scenarios of ${opened.model.name}`} side={<>{latest.length > 1 && <Button onClick={() => setMarks(marks.length ? [] : latest.slice(0, 4).map((r) => r.id))}>{marks.length ? 'Close the comparison' : 'Compare the latest results'}</Button>}{may && <Button kind="primary" onClick={() => setAdding(true)}>New scenario</Button>}</>} flush>
        {q.data.length === 0 ? <Empty title="No scenarios yet">A scenario is a named study with its own inputs and, if wanted, changes to the network that apply only to it.</Empty> : <ul className="runs">{q.data.map((s) => <li key={s.id}><div><span className="run-title"><b>{s.name}</b><Badge>{studies?.find((x) => x.id === s.study)?.title ?? s.study}</Badge></span><span className="run-text">{s.runs[0]?.summary || s.description || 'Not run yet'}</span><small>{s.operations.length > 0 && `${count(s.operations.length, 'change')} to the network, `}{count(s.runs.length, 'run')}, created {ago(s.created_at)}</small></div>{s.runs[0]?.state === 'done' && <Button onClick={() => void go(`${pathOf(s.study)}?run=${s.runs[0].id}`)}>Open</Button>}{may && <Button icon={<Play size={14} />} busy={s.runs[0]?.state === 'queued' || s.runs[0]?.state === 'running'} onClick={() => run.mutate(s.id)}>Run</Button>}</li>)}</ul>}
      </Panel>
      {adding && <NewScenario onClose={() => setAdding(false)} />}
    </>
  )
}

function NewScenario({ onClose }: { onClose: () => void }) {
  const { opened, modelId } = useDesk()
  const studies = (useStudies().data ?? []).filter((s) => s.needs_model)
  const [f, set] = useState({ name: '', description: '', study: 'generation.dispatch' })
  const s = studies.find((x) => x.id === f.study)
  const [values, setValues] = useState<Values>({})
  const [out, setOut] = useState<string[]>([])
  const all = opened!.version.document.components
  const outable = Object.values(all).filter((c) => ['line', 'transformer', 'generator', 'wind_farm', 'solar_farm', 'storage', 'hvdc_link'].includes(c.kind) && c.status === 'in_service')
  const errors = s ? problems(s.input_schema, { ...defaults(s.input_schema), ...values }) : {}
  const go = useMutation({ mutationFn: () => api('/scenarios', { body: { ...f, model_id: modelId, inputs: picked(s!.input_schema, values), operations: out.map((id) => ({ op: 'update', id, values: { status: 'out_of_service' } })) } }), onSuccess: () => { void client.invalidateQueries({ queryKey: ['scenarios'] }); onClose() } })
  return (
    <Dialog wide title="New scenario" onClose={onClose} foot={<><span className="grow" /><Button onClick={onClose}>Cancel</Button><Button kind="primary" busy={go.isPending} disabled={!f.name.trim() || !s || Object.keys(errors).length > 0} onClick={() => go.mutate()}>Save the scenario</Button></>}>
      <div className="form"><Field label="Name"><input value={f.name} onChange={(e) => set({ ...f, name: e.target.value })} /></Field><Field label="Study"><select value={f.study} onChange={(e) => { set({ ...f, study: e.target.value }); setValues({}) }}>{studies.map((x) => <option key={x.id} value={x.id}>{x.title}</option>)}</select></Field></div>
      <Field label="Description"><textarea rows={2} value={f.description} onChange={(e) => set({ ...f, description: e.target.value })} /></Field>
      {s && <><h3>Inputs</h3><Form schema={s.input_schema} values={{ ...defaults(s.input_schema), ...values }} onChange={setValues} components={all} study={s.id} errors={errors} /></>}
      <h3>Out of service in this scenario only</h3>
      <div className="ticks columns">{outable.map((c) => <label key={c.id}><input type="checkbox" checked={out.includes(c.id)} onChange={() => setOut(out.includes(c.id) ? out.filter((x) => x !== c.id) : [...out, c.id])} />{c.name}</label>)}</div>
      <Failed error={go.error} />
    </Dialog>
  )
}

function Runs() {
  const go = useNavigate()
  const { modelId } = useDesk()
  const [only, setOnly] = useState(false)
  const [marks, setMarks] = useState<string[]>([])
  const q = useRuns({ limit: 300, model_id: only ? modelId : undefined })
  if (!q.data) return <Loading />
  return <>{marks.length > 1 && <Compare ids={marks} />}<Panel title={count(q.data.length, 'run')} side={<><label className="check"><input type="checkbox" checked={only} onChange={(e) => setOnly(e.target.checked)} />Only of the open model</label><span className="muted">{marks.length < 2 ? 'Tick two to four to compare' : ''}</span></>} flush>{q.data.length ? <RunList runs={q.data} onOpen={(r) => void go(`${pathOf(r.study)}?run=${r.id}`)} marks={marks} onMark={(id) => setMarks(marks.includes(id) ? marks.filter((x) => x !== id) : [...marks, id])} /> : <Empty title="Nothing calculated yet" />}</Panel></>
}

interface Review { id: string; version: number; level: string; decision: string; comment: string; certificate: string; reviewer: string; created_at: string }
function Versions() {
  const { opened, modelId } = useDesk()
  const edit = useMay('edit_model')
  const review = useMay('review')
  const complain = useComplain()
  const say = useSay()
  const meaning = useCatalogue().data?.maturity
  const q = useQuery({ queryKey: ['versions', modelId], queryFn: () => api<Version[]>(`/models/${modelId}/versions`), enabled: Boolean(modelId) })
  const reviews = useQuery({ queryKey: ['reviews', modelId], queryFn: () => api<Review[]>(`/models/${modelId}/reviews`), enabled: Boolean(modelId) })
  const [look, setLook] = useState<number | null>(null)
  const [judge, setJudge] = useState<number | null>(null)
  const back = useMutation({ mutationFn: (version: number) => api(`/models/${modelId}/restore`, { body: { version } }), onError: complain, onSuccess: () => { for (const k of ['model', 'versions', 'geojson', 'simulation']) void client.invalidateQueries({ queryKey: [k] }); say('Restored as a new version', 'good') } })
  if (!opened) return <Empty title="No model open">Open a model to see its versions.</Empty>
  if (!q.data) return <Loading />
  return (
    <>
      <Panel title="How far a design has come"><ol className="ladder">{meaning?.map((m) => <li key={m.key} className={m.key === opened.version.maturity ? 'on' : ''}><b>{words(m.key)}</b><span>{m.meaning}</span></li>)}</ol><p className="muted">A run can make a version “simulated” at most. Every further step is the decision of a named person, and any change of the model starts again.</p></Panel>
      <Panel title={`Versions of ${opened.model.name}`} side={<>Export {['json', 'matpower', 'csv', 'pandapower', 'geojson'].map((f) => <a key={f} className="link" href={`/api/models/${modelId}/export?format=${f}`}>{f === 'json' ? 'GENII JSON' : f === 'matpower' ? 'MATPOWER' : f === 'csv' ? 'CSV' : f === 'geojson' ? 'GeoJSON' : f}</a>)}</>} flush>
        <ul className="runs">{q.data.map((v) => <li key={v.id}><div><span className="run-title"><b>Version {v.number}</b><Badge tone={MATURITY_TONE[v.maturity]}>{words(v.maturity)}</Badge>{v.number === opened.version.number && <Badge>Current</Badge>}</span><span className="run-text">{v.summary}</span><small>{v.author}, {localTime(v.created_at)}, {v.digest.slice(0, 10)}</small>{reviews.data?.filter((r) => r.version === v.number).map((r) => <small key={r.id} className="review">{words(r.level)} {r.decision} by {r.reviewer}: {r.comment}</small>)}</div>
          {v.number > 1 && <Button onClick={() => setLook(look === v.number ? null : v.number)}>What changed</Button>}{review && <Button onClick={() => setJudge(v.number)}>Review</Button>}{edit && v.number !== opened.version.number && <Button icon={<Past size={14} />} busy={back.isPending} onClick={() => back.mutate(v.number)}>Restore</Button>}</li>)}</ul>
      </Panel>
      {look !== null && <Changes from={look - 1} to={look} onClose={() => setLook(null)} />}
      {judge !== null && <ReviewDialog version={judge} now={q.data.find((v) => v.number === judge)!.maturity} onClose={() => setJudge(null)} />}
    </>
  )
}

interface Change { change: string; id: string; kind: string; name: string; fields?: Record<string, { from: unknown; to: unknown }> }
function Changes({ from, to, onClose }: { from: number; to: number; onClose: () => void }) {
  const { modelId } = useDesk()
  const q = useQuery({ queryKey: ['diff', modelId, from, to], queryFn: () => api<Change[]>(`/models/${modelId}/compare?old=${from}&new=${to}`) })
  const say = (v: unknown) => (v !== null && typeof v === 'object' ? JSON.stringify(v) : num(v))
  return <Dialog wide title={`From version ${from} to version ${to}`} onClose={onClose}>{!q.data ? <Loading /> : q.data.length === 0 ? <p>No difference.</p> : <ul className="plain-list">{q.data.map((c) => <li key={c.id}><b>{c.name}</b> {c.change}{c.fields && <ul>{Object.entries(c.fields).map(([k, f]) => <li key={k}>{words(k)}: {say(f.from)} → {say(f.to)}</li>)}</ul>}</li>)}</ul>}</Dialog>
}

const SIGNED = ['validated', 'independently_reviewed', 'operationally_approved', 'certified']
function ReviewDialog({ version, now, onClose }: { version: number; now: string; onClose: () => void }) {
  const { modelId } = useDesk()
  const next = now === 'simulated' ? SIGNED[0] : SIGNED[SIGNED.indexOf(now) + 1]
  const [f, set] = useState({ level: next ?? '', decision: 'approved', comment: '', certificate: '' })
  const go = useMutation({ mutationFn: () => api(`/models/${modelId}/reviews`, { body: { ...f, version } }), onSuccess: () => { for (const k of ['model', 'models', 'versions', 'reviews']) void client.invalidateQueries({ queryKey: [k] }); onClose() } })
  return (
    <Dialog title={`Review version ${version}`} onClose={onClose}>
      {['conceptual', 'preliminary'].includes(now) ? <Note tone="warning">This version is {words(now).toLowerCase()}. A study of it has to run and pass its checks before anybody can sign for it.</Note> : !next ? <Note>This version is certified. There is no further step.</Note> : <form className="form" onSubmit={(e) => { e.preventDefault(); go.mutate() }}>
        <Note>You sign with your name. Read the results, checks and assumptions of this version first.</Note>
        <p>From {words(now).toLowerCase()} to <b>{words(next).toLowerCase()}</b></p>
        <Field label="Decision"><select value={f.decision} onChange={(e) => set({ ...f, decision: e.target.value })}><option value="approved">Approved</option><option value="rejected">Rejected</option></select></Field>
        {f.level === 'certified' && <Field label="Certificate reference"><input required value={f.certificate} onChange={(e) => set({ ...f, certificate: e.target.value })} /></Field>}
        <Field label="Basis of the decision"><textarea rows={4} required value={f.comment} onChange={(e) => set({ ...f, comment: e.target.value })} /></Field>
        <Failed error={go.error} />
        <Button kind="primary" type="submit" busy={go.isPending}>Record the decision</Button>
      </form>}
    </Dialog>
  )
}
export const Missing = () => <Empty title="There is no such page" action={<Link className="btn plain" to="/">Energy Control Centre</Link>} />
