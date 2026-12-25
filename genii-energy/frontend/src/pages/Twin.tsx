import { lazy, Suspense, useMemo, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { useRun, useRuns } from '../lib/api'
import { ago, modelTime } from '../lib/format'
import { about, fromResult } from '../lib/readings'
import { Clock, ModeLine, MODES, useFrame, type Mode } from '../parts/Clock'
import { Inspector } from '../parts/Inspector'
import { Empty, Loading, Note, Segments, Tabs } from '../parts/ui'
import { Workspace } from '../parts/Workspace'
import { useDesk } from '../state'
import { useQuery } from '@tanstack/react-query'
import { api } from '../lib/api'
import type { Measured } from '../lib/types'
import { Link } from 'react-router-dom'

const Scene = lazy(() => import('../parts/Scene'))
const SHOWS = ['grid.power_flow', 'generation.dispatch', 'balance.scenario', 'system.integrated']
type View = 'map' | 'diagram' | 'site'

/** One model, three drawings of it, one set of results. What moves on the screen moved in the calculation. */
export function TwinPage() {
  const { opened, modelId, chosen, loading } = useDesk()
  const [params, setParams] = useSearchParams()
  const view = (params.get('view') as View | null) ?? 'site'
  const [mode, setMode] = useState<Mode>('simulation')
  const runs = useRuns({ model_id: modelId, limit: 100 })
  const usable = (runs.data ?? []).filter((r) => SHOWS.includes(r.study) && r.state === 'done' && r.status === 'ok' && !r.scenario_id)
  const id = params.get('run') ?? (usable.find((r) => r.study === 'generation.dispatch') ?? usable.find((r) => r.study !== 'grid.power_flow') ?? usable[0])?.id ?? null
  const run = useRun(mode === 'simulation' ? id : null)
  const all = opened?.version.document.components
  const data = run.data?.result?.data
  const index = useMemo(() => (Array.isArray(data?.index) ? (data.index as string[]) : []), [data])
  const frame = useFrame(index.length)
  const reading = useMemo(() => (mode === 'simulation' && data && all ? fromResult(data, all, frame.i) : null), [mode, data, all, frame.i])
  const set = (k: string, v: string) => setParams((p) => { p.set(k, v); return p }, { replace: true })
  const height = Math.max(520, window.innerHeight - (index.length ? 330 : 280))
  const stale = run.data && opened && run.data.version !== opened.version.number
  return (
    <>
      <header className="page-head"><div><h1>Digital Twin</h1><p>Map, diagram and site show the same model and the same result.</p></div><Segments label="Kind of values" value={mode} onChange={setMode} options={MODES} /></header>
      {loading ? <Loading /> : !opened ? <Empty title="No model open">Open or create a model from the name at the top left.</Empty> : <>
        <div className="twin-bar">
          <Tabs label="Drawing" value={view} onChange={(v) => set('view', v)} options={[{ value: 'site', label: 'Site view' }, { value: 'map', label: 'Map' }, { value: 'diagram', label: 'Single-line diagram' }]} />
          <span className="grow" />
          {mode === 'simulation' && <label className="inline-field">Result<select value={id ?? ''} onChange={(e) => set('run', e.target.value)}>{!id && <option value="">None yet</option>}{usable.map((r) => <option key={r.id} value={r.id}>{r.title}, version {r.version}, {ago(r.created_at)}</option>)}</select></label>}
        </div>
        {mode === 'simulation' ? <ModeLine mode={mode}>{reading ? <>{run.data!.title} by {run.data!.engine}{index.length > 0 && <>, {modelTime(index[frame.i])}</>}. {view === 'site' && 'Rotors, steam, light and beads follow the calculated power; assets are drawn larger than life.'}</> : <>No result yet, so nothing moves. <Link to="/generation?study=generation.dispatch">Run a dispatch</Link> or <Link to="/grid?study=grid.power_flow">a power flow</Link>.</>}</ModeLine> : <Measurements mode={mode} />}
        {mode === 'simulation' && stale && <Note tone="warning">This result belongs to version {run.data!.version}. The drawing shows version {opened.version.number}.</Note>}
        {view === 'site' ? <div className={chosen && all?.[chosen] ? 'workspace-body with-side' : 'workspace-body'} style={{ height }}><Suspense fallback={<Loading what="Loading the site view" />}><Scene reading={reading} height={height} /></Suspense>{chosen && all?.[chosen] && <Inspector key={chosen} readings={about(chosen, reading)} />}</div>
          : <Workspace view={view} reading={reading} height={height} />}
        {index.length > 0 && mode === 'simulation' && <Clock index={index} frame={frame} />}
      </>}
    </>
  )
}

function Measurements({ mode }: { mode: 'live' | 'historical' }) {
  const q = useQuery({ queryKey: ['measured', mode, 'twin'], queryFn: () => api<Measured>(`/control-centre/measured?mode=${mode}&hours=24`) })
  const n = q.data?.series.length ?? 0
  return <ModeLine mode={mode}>{n === 0 ? <>There is none for this period, so the drawing shows the model without values. <Link to="/data">Set up a data source</Link></> : <>{n} national series are stored. They belong to no single asset of this model, so the drawing stays without values. <Link to="/">See them in the Control Centre</Link></>}</ModeLine>
}
