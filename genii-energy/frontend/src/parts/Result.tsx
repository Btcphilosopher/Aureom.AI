import { useMutation } from '@tanstack/react-query'
import { ArrowRight, CircleAlert, CircleCheck, Download, FileText, Info, LineChart, TriangleAlert } from 'lucide-react'
import { Link } from 'react-router-dom'
import { api, client, ended, useRun, useStudies } from '../lib/api'
import { ago, quantity } from '../lib/format'
import type { Check, FullRun, NextStep, Run } from '../lib/types'
import { pathOf } from '../nav'
import { useDesk, useMay } from '../state'
import { Chart } from './Chart'
import { useTalk } from '../talk'
import { Badge, Button, DataTable, Failed, Fold, Loading, Note, Panel, Tile, useComplain, useSay, type Tone } from './ui'

const VERDICTS: Record<string, [Tone, string]> = { pass: ['good', 'Checks passed'], warning: ['warning', 'Passed with warnings'], fail: ['critical', 'Checks failed'], info: ['info', 'For information'] }
export function StateBadge({ run }: { run: Run }) {
  if (run.state === 'queued') return <Badge>Waiting</Badge>
  if (run.state === 'running') return <Badge tone="info">Calculating</Badge>
  if (run.state === 'cancelled') return <Badge>Cancelled</Badge>
  if (run.state === 'failed') return <Badge tone="critical">Not calculated</Badge>
  if (run.status !== 'ok') return <Badge tone="critical">{run.status === 'infeasible' ? 'No feasible solution' : 'No valid result'}</Badge>
  const [tone, text] = VERDICTS[run.verdict] ?? ['neutral', run.verdict]
  return <Badge tone={tone}>{text}</Badge>
}

const MARK: Record<Check['status'], typeof Info> = { pass: CircleCheck, warning: TriangleAlert, fail: CircleAlert, info: Info }
const SPOKEN = { pass: 'Passed', warning: 'Warning', fail: 'Failed', info: 'Information' }
export function Checks({ list }: { list: Check[] }) {
  const order = ['fail', 'warning', 'info', 'pass']
  return (
    <ul className="checks">
      {[...list].sort((a, b) => order.indexOf(a.status) - order.indexOf(b.status)).map((c) => { const Icon = MARK[c.status]; return <li key={c.key} className={c.status}><Icon size={15} aria-label={SPOKEN[c.status]} /><div><b>{c.label}</b>{c.detail && <span>{c.detail}</span>}</div></li> })}
    </ul>
  )
}

/** A run by its identifier, whatever state it is in. */
export function ResultOf({ id, compact = false }: { id: string; compact?: boolean }) {
  const run = useRun(id)
  if (run.error) return <Failed error={run.error} />
  if (!run.data) return <Loading what="Opening the result" />
  return <Result run={run.data} compact={compact} />
}

export function Result({ run, compact = false }: { run: FullRun; compact?: boolean }) {
  const { opened, modelId } = useDesk()
  const complain = useComplain()
  const cancel = useMutation({ mutationFn: () => api(`/runs/${run.id}/cancel`, { method: 'POST' }), onError: complain, onSuccess: () => client.invalidateQueries({ queryKey: ['run', run.id] }) })
  const r = run.result
  if (!ended(run.state)) {
    return (
      <Panel title={run.title} side={<Button kind="quiet" busy={cancel.isPending} onClick={() => cancel.mutate()}>Cancel</Button>}>
        <Loading what={run.state === 'queued' ? 'Waiting for a free worker' : 'Calculating'} />
        <p className="muted">No result is shown until the calculation has finished. Started {ago(run.created_at)}.</p>
      </Panel>
    )
  }
  if (run.state !== 'done' || !r) {
    return <Panel title={run.title} side={<StateBadge run={run} />}><Note tone={run.state === 'cancelled' ? 'info' : 'critical'}>{run.state === 'cancelled' ? 'This run was cancelled, so it has no result.' : run.error || 'The study could not be calculated.'}</Note></Panel>
  }
  const old = run.model_id && run.model_id === modelId && opened && run.version !== opened.version.number
  return (
    <article className="result">
      <header className="result-head">
        <div>
          <h2>{r.title}</h2>
          <p className="result-meta">{r.engine.name} {r.engine.version}{r.engine.method && `, ${r.engine.method}`} · {r.seconds < 10 ? r.seconds.toFixed(1) : Math.round(r.seconds)} s · {ago(run.finished_at)}{run.version && ` · model version ${run.version}`}</p>
        </div>
        <span className="grow" />
        <div className="badges"><StateBadge run={run} /><Badge title="Calculated by an engine, not measured">Simulated</Badge>{r.synthetic && <Badge tone="warning" title="The input data was generated and describes no real network">Synthetic data</Badge>}</div>
      </header>
      {old && <Note tone="warning">This result belongs to version {run.version}. The model is now at version {opened.version.number}, so run the study again for current values.</Note>}
      <p className="summary">{r.summary}</p>
      {r.kpis.length > 0 && <div className="tiles">{(compact ? r.kpis.slice(0, 6) : r.kpis).map((k) => <Tile key={k.key} kpi={k} />)}</div>}
      {r.warnings.length > 0 && <Note tone="warning">{r.warnings.length === 1 ? r.warnings[0] : <ul>{r.warnings.map((w) => <li key={w}>{w}</li>)}</ul>}</Note>}
      {r.charts.length > 0 && <div className={r.charts.length > 1 ? 'charts' : 'charts one'}>{(compact ? r.charts.slice(0, 2) : r.charts).map((c) => <Panel key={c.key}><Chart data={c} /></Panel>)}</div>}
      {!compact && r.tables.map((t) => <Panel key={t.key} title={t.title} side={<span className="muted">{t.rows.length} rows</span>} flush><DataTable columns={t.columns} rows={t.rows} max={25} />{t.note && <p className="chart-note pad">{t.note}</p>}</Panel>)}
      <div className="split">
        {r.checks.length > 0 && <Panel title="Checks"><Checks list={r.checks} />{run.verdict_by_validation && run.verdict_by_validation.reasons.length > 0 && <p className="muted">{run.verdict_by_validation.reasons.join(' ')}</p>}</Panel>}
        {!compact && <Panel title="Basis of this result">
          {r.assumptions.length > 0 && <Fold title="Assumptions" count={r.assumptions.length} open={r.assumptions.length < 6}><ul>{r.assumptions.map((a) => <li key={a}>{a}</li>)}</ul></Fold>}
          <Fold title="Limitations" count={r.limitations.length} open={r.limitations.length < 4}><ul>{r.limitations.map((a) => <li key={a}>{a}</li>)}</ul></Fold>
          <Inputs run={run} />
        </Panel>}
      </div>
      {!compact && <Actions run={run} />}
      {run.next_steps && run.next_steps.length > 0 && <NextSteps list={run.next_steps} />}
      {compact && <Link className="more" to={`${pathOf(run.study)}?run=${run.id}`}>Open the full result <ArrowRight size={14} /></Link>}
    </article>
  )
}

function Inputs({ run }: { run: FullRun }) {
  const study = useStudies().data?.find((s) => s.id === run.study)
  const list = Object.entries(run.inputs).filter(([, v]) => v !== null && v !== undefined && (typeof v !== 'object' || (Array.isArray(v) && v.length > 0 && v.length < 13)))
  return <Fold title="Inputs" count={list.length}><dl className="pairs">{list.map(([k, v]) => { const s = study?.input_schema.properties?.[k]; return <div key={k}><dt>{s?.title ?? k}</dt><dd>{Array.isArray(v) ? v.join(', ') : quantity(typeof v === 'string' ? v.replace(/_/g, ' ') : v, s?.unit)}</dd></div> })}</dl></Fold>
}

export function NextSteps({ list }: { list: NextStep[] }) {
  const { send } = useTalk()
  return <div className="next"><h3>What the agents suggest next</h3>{list.map((s) => <button key={s.study + s.receiver} type="button" onClick={() => send(s.instruction)}><b>{s.instruction}</b><span>{s.reason}</span></button>)}</div>
}

function Actions({ run }: { run: FullRun }) {
  const say = useSay()
  const complain = useComplain()
  const may = useMay('run_study')
  const keep = useMutation({ mutationFn: () => api<{ series_ids: string[] }>(`/runs/${run.id}/series`, { method: 'POST' }), onError: complain, onSuccess: (x) => say(`${x.series_ids.length} series stored, marked as simulation`, 'good') })
  const report = useMutation({ mutationFn: () => api('/reports', { body: { title: run.title, run_ids: [run.id], model_id: run.model_id, version: run.version } }), onError: complain, onSuccess: () => { void client.invalidateQueries({ queryKey: ['reports'] }); say('The report is being written. It appears under Reports', 'good') } })
  return (
    <div className="actions">
      <a className="btn plain" href={`/api/runs/${run.id}/export?format=csv`}><Download size={15} />CSV</a>
      <a className="btn plain" href={`/api/runs/${run.id}/export?format=json`}><Download size={15} />JSON</a>
      {may && <Button icon={<FileText size={15} />} busy={report.isPending} onClick={() => report.mutate()}>Write a report</Button>}
      {may && <Button icon={<LineChart size={15} />} busy={keep.isPending} onClick={() => keep.mutate()}>Keep curves as time series</Button>}
      <span className="muted mono">Record {run.id.slice(0, 8)}</span>
    </div>
  )
}
