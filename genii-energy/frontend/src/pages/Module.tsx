import { useQuery } from '@tanstack/react-query'
import { FolderOpen, Play, Plus } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { api, useRun, useRuns, useStudies } from '../lib/api'
import { KINDS, layerOf, size, type Layer } from '../lib/assets'
import { ago, quantity } from '../lib/format'
import { fromResult, useSimulation } from '../lib/readings'
import { chosen as picked, defaults, problems } from '../lib/schema'
import type { Component, Run, Study, Values } from '../lib/types'
import type { Section } from '../nav'
import { Form } from '../parts/Form'
import { AddDialog, Inspector } from '../parts/Inspector'
import { ModelDialog } from '../parts/ModelMenu'
import { ResultOf, StateBadge } from '../parts/Result'
import { Badge, Button, DataTable, Empty, Loading, Note, Panel, Tabs } from '../parts/ui'
import { Workspace } from '../parts/Workspace'
import { useDesk, useMay, useStart } from '../state'
import { useTalk } from '../talk'

type Tab = 'studies' | 'diagram' | 'map' | 'assets' | 'history'

/** An engineering section: its studies, the part of the model it is about, and what was calculated before. */
export function ModulePage({ section }: { section: Section }) {
  const [params, setParams] = useSearchParams()
  const studies = useStudies()
  const list = useMemo(() => (studies.data ?? []).filter((s) => s.module === section.module || section.more?.includes(s.id)), [studies.data, section])
  const tab = (params.get('tab') as Tab | null) ?? 'studies'
  const go = (o: Record<string, string | null>) => setParams((p) => {
    for (const [k, v] of Object.entries(o)) if (v === null) p.delete(k); else p.set(k, v)
    return p
  }, { replace: true })
  const network = section.view !== undefined
  const options: { value: Tab; label: string }[] = [{ value: 'studies', label: 'Studies' }, ...(network ? [{ value: 'diagram' as const, label: 'Single-line diagram' }, { value: 'map' as const, label: 'Map' }] : []), ...(section.kinds ? [{ value: 'assets' as const, label: 'Assets' }] : []), { value: 'history', label: 'History' }]
  return (
    <>
      <header className="page-head"><div><h1>{section.title}</h1><p>{section.about}</p></div><Tabs label="Views" value={tab} onChange={(t) => go({ tab: t === 'studies' ? null : t })} options={options} /></header>
      {studies.isLoading ? <Loading what="Reading the studies" /> : tab === 'studies' ? <Bench list={list} study={params.get('study')} run={params.get('run')} params={params} go={go} />
        : tab === 'history' ? <History list={list} onOpen={(r) => go({ tab: null, study: r.study, run: r.id })} />
        : tab === 'assets' ? <Assets kinds={section.kinds!} /> : <Drawing view={tab} section={section} run={params.get('run')} />}
    </>
  )
}

function Bench({ list, study, run, params, go }: { list: Study[]; study: string | null; run: string | null; params: URLSearchParams; go: (o: Record<string, string | null>) => void }) {
  const shown = useRun(run)
  const id = study ?? shown.data?.study ?? list[0]?.id
  const s = list.find((x) => x.id === id) ?? list[0]
  if (!s) return <Empty title="No studies here" />
  // A link may choose between the options of a field, as in ?study=demand.forecast&scope=model.
  const asked = Object.fromEntries([...params].filter(([k, v]) => s.input_schema.properties?.[k]?.enum?.includes(v)))
  return (
    <div className="bench">
      <nav className="studies" aria-label="Studies">
        {list.map((x) => <button key={x.id} type="button" className={x.id === s.id ? 'on' : ''} aria-current={x.id === s.id || undefined} onClick={() => go({ study: x.id, run: null })}><b>{x.title}</b><span>{x.description}</span></button>)}
      </nav>
      <div className="bench-main">
        <StudyForm key={`${s.id}${shown.data?.study === s.id ? run : ''}`} study={s} from={shown.data?.study === s.id ? shown.data.inputs : asked} onRun={(r) => go({ study: r.study, run: r.id })} />
        {run ? <ResultOf id={run} /> : <Earlier study={s} onOpen={(r) => go({ study: r.study, run: r.id })} />}
      </div>
    </div>
  )
}

export function StudyForm({ study, from, onRun }: { study: Study; from?: Values; onRun: (r: Run) => void }) {
  const { opened } = useDesk()
  const { send, busy } = useTalk()
  const may = useMay('run_study')
  const talk = useMay('converse')
  const [values, setValues] = useState<Values>(() => ({ ...defaults(study.input_schema), ...from }))
  const [models, setModels] = useState(false)
  const errors = useMemo(() => problems(study.input_schema, values), [study, values])
  const start = useStart(onRun)
  const empty = !opened || Object.keys(opened.version.document.components).length === 0
  const missing = study.needs_model && empty
  return (
    <Panel title={study.title} side={study.needs_model ? <Badge tone={missing ? 'warning' : 'neutral'}>{missing ? 'Needs a model' : `Uses ${opened?.model.name}`}</Badge> : <Badge title="Runs from the inputs below. Some studies also take values from the open model">Runs on its own</Badge>}>
      <p className="muted">{study.description}</p>
      {missing && <Note tone="warning" action={<Button icon={<FolderOpen size={15} />} onClick={() => setModels(true)}>Open a model</Button>}>This study calculates a network. Open a model with components first.</Note>}
      <form onSubmit={(e) => { e.preventDefault(); start.mutate({ study: study.id, inputs: picked(study.input_schema, values) }) }}>
        <Form schema={study.input_schema} values={values} onChange={setValues} components={opened?.version.document.components} study={study.id} errors={errors} />
        <div className="run-row">
          {may ? <Button kind="primary" type="submit" icon={<Play size={15} />} busy={start.isPending} disabled={missing || Object.keys(errors).length > 0}>Run the study</Button> : <span className="muted">Your role can read results but not run studies.</span>}
          {study.long && <span className="muted">Takes up to a minute</span>}
        </div>
      </form>
      {talk && study.examples.length > 0 && <div className="suggestions small"><span className="muted">Or say</span>{study.examples.slice(0, 3).map((t) => <button key={t} type="button" disabled={busy} onClick={() => send(t)}>{t}</button>)}</div>}
      {models && <ModelDialog onClose={() => setModels(false)} />}
    </Panel>
  )
}

function Earlier({ study, onOpen }: { study: Study; onOpen: (r: Run) => void }) {
  const { modelId } = useDesk()
  const runs = useRuns({ study: study.id, limit: 6, model_id: study.needs_model ? modelId : undefined })
  if (!runs.data?.length) return <Empty title="No result yet">Run the study to see its values, charts and checks here.</Empty>
  return <Panel title="Earlier results" flush><RunList runs={runs.data} onOpen={onOpen} /></Panel>
}

export function RunList({ runs, onOpen, marks, onMark }: { runs: Run[]; onOpen: (r: Run) => void; marks?: string[]; onMark?: (id: string) => void }) {
  return (
    <ul className="runs">{runs.map((r) => (
      <li key={r.id}>
        {onMark && <input type="checkbox" aria-label={`Compare ${r.title}`} checked={marks?.includes(r.id)} disabled={r.state !== 'done' || (!marks?.includes(r.id) && (marks?.length ?? 0) >= 4)} onChange={() => onMark(r.id)} />}
        <button type="button" onClick={() => onOpen(r)}><span className="run-title"><b>{r.title}</b><StateBadge run={r} /></span><span className="run-text">{r.summary || r.error || 'No result yet'}</span><small>{ago(r.created_at)}{r.version && `, model version ${r.version}`}{r.scenario_id && ', scenario'}</small></button>
      </li>
    ))}</ul>
  )
}

function History({ list, onOpen }: { list: Study[]; onOpen: (r: Run) => void }) {
  const runs = useRuns({ limit: 200 })
  const mine = (runs.data ?? []).filter((r) => list.some((s) => s.id === r.study))
  const [marks, setMarks] = useState<string[]>([])
  if (runs.isLoading) return <Loading />
  if (!mine.length) return <Empty title="Nothing calculated yet">Every run of these studies is kept here with its inputs, version and checks.</Empty>
  return <>{marks.length > 1 && <Compare ids={marks} />}<Panel title="Runs" side={<span className="muted">{marks.length < 2 ? 'Tick two to four runs to compare them' : `${marks.length} compared`}</span>} flush><RunList runs={mine} onOpen={onOpen} marks={marks} onMark={(id) => setMarks(marks.includes(id) ? marks.filter((x) => x !== id) : [...marks, id])} /></Panel></>
}

interface Comparison { runs: Run[]; rows: { label: string; unit: string; values: Record<string, number | string | null> }[]; inputs: { input: string; values: Record<string, unknown> }[] }
export function Compare({ ids }: { ids: string[] }) {
  const studies = useStudies().data
  const c = useQuery({ queryKey: ['compare', ids], queryFn: () => api<Comparison>(`/runs/compare?ids=${ids.join(',')}`) })
  if (!c.data) return <Loading what="Comparing" />
  const { runs, rows, inputs } = c.data
  const title = (r: Run) => <><b>{r.scenario ?? r.title}</b><small>{r.scenario && `${r.title}, `}{r.version !== null && `version ${r.version}, `}{ago(r.created_at)}</small></>
  const change = (values: Record<string, unknown>, id: string) => {
    const [a, b] = [values[runs[0].id], values[id]]
    return typeof a === 'number' && typeof b === 'number' && a !== 0 && a !== b ? <small className="delta">{b > a ? '+' : '−'}{Math.abs(((b - a) / Math.abs(a)) * 100).toPrecision(3)} %</small> : null
  }
  const unitOf = (k: string) => studies?.find((s) => s.id === runs[0].study)?.input_schema.properties?.[k]
  return (
    <Panel title="Comparison" flush>
      <div className="scroll"><table className="grid compare">
        <thead><tr><th>Quantity</th>{runs.map((r) => <th key={r.id} className="n">{title(r)}</th>)}</tr></thead>
        <tbody>
          {inputs.map((i) => <tr key={i.input} className="input"><td>{unitOf(i.input)?.title ?? i.input} <small>input</small></td>{runs.map((r) => <td key={r.id} className="n">{quantity(i.values[r.id], unitOf(i.input)?.unit)}</td>)}</tr>)}
          {rows.map((row) => <tr key={row.label + row.unit}><td>{row.label}</td>{runs.map((r, n) => <td key={r.id} className="n">{quantity(row.values[r.id], row.unit)}{n > 0 && change(row.values, r.id)}</td>)}</tr>)}
        </tbody>
      </table></div>
    </Panel>
  )
}

export function Assets({ kinds }: { kinds: string[] }) {
  const { opened, choose, chosen } = useDesk()
  const may = useMay('edit_model')
  const [adding, setAdding] = useState<string | null>(null)
  const [find, setFind] = useState('')
  useEffect(() => () => choose(null), [choose])
  const all = opened?.version.document.components
  if (!all) return <Empty title="No model open">Open or create a model from the name at the top left.</Empty>
  const rows = Object.values(all).filter((c) => kinds.includes(c.kind) && c.name.toLowerCase().includes(find.toLowerCase())).map((c) => {
    const s = size(c)
    const at = all[String(c.bus ?? c.node ?? c.bus_from ?? c.bus_hv ?? c.substation ?? '')]
    const to = all[String(c.bus_to ?? c.bus_lv ?? c.node_to ?? '')]
    return { id: c.id, name: c.name, kind: KINDS[c.kind], size: s?.[0] ?? null, unit: s?.[1] ?? '', at: at ? (to ? `${at.name} – ${to.name}` : at.name) : '', status: c.status.replace(/_/g, ' '), source: c.provenance.source, assumed: Object.keys(c.assumed).length }
  })
  const col = (key: string, label: string, unit = '') => ({ key, label, unit, limit: null })
  return (
    <div className={chosen && all[chosen] ? 'with-side' : ''}>
      <Panel title={`${rows.length} assets`} side={<><input className="find" type="search" placeholder="Find by name" aria-label="Find by name" value={find} onChange={(e) => setFind(e.target.value)} />{may && kinds.map((k) => <Button key={k} icon={<Plus size={14} />} onClick={() => setAdding(k)}>{KINDS[k]}</Button>)}</>} flush>
        <DataTable columns={[col('name', 'Name'), col('kind', 'Kind'), col('size', 'Size'), col('unit', 'Unit'), col('at', 'Connected at'), col('status', 'Status'), col('source', 'Source'), col('assumed', 'Assumed values')]} rows={rows} marked={chosen} onRow={(r) => choose(String(r.id))} />
      </Panel>
      {chosen && all[chosen] && <Inspector key={chosen} />}
      {adding && <AddDialog kind={adding} onClose={() => setAdding(null)} />}
    </div>
  )
}

/** The section's part of the model, with the values of the chosen run or of the last power flow. */
function Drawing({ view, section, run }: { view: 'map' | 'diagram'; section: Section; run: string | null }) {
  const { opened } = useDesk()
  const shown = useRun(run)
  const sim = useSimulation()
  const all = opened?.version.document.components
  const layers = useMemo(() => {
    if (!all || section.path === '/grid' || section.path === '/planning' || section.path === '/balance') return undefined
    const mine = new Set<Layer>(Object.values(all).filter((c: Component) => section.kinds!.includes(c.kind)).map((c) => layerOf(c, all)))
    return mine.size ? ([...mine, 'substation', 'transmission'] as Layer[]) : undefined
  }, [all, section])
  if (!opened || !all) return <Empty title="No model open">Open or create a model from the name at the top left.</Empty>
  const own = shown.data?.result && shown.data.model_id === opened.model.id ? fromResult(shown.data.result.data, all) : null
  const flow = sim.data?.network
  const reading = own ?? (flow ? fromResult({ buses: flow.buses, branches: flow.branches }, all) : null)
  const source = own ? { text: `Values: ${shown.data!.title}, version ${shown.data!.version}`, stale: shown.data!.version !== opened.version.number, to: `${section.path}?run=${run}` } : flow ? { text: `Values: power flow of version ${flow.run.version}`, stale: flow.stale, to: '/grid?study=grid.power_flow' } : { text: 'No calculated values yet. Run a power flow', to: '/grid?study=grid.power_flow' }
  return <Workspace view={view} reading={reading} source={source} layers={layers} height={Math.max(520, window.innerHeight - 210)} />
}
