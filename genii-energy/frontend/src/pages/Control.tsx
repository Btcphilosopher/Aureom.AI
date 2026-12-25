import { useQuery } from '@tanstack/react-query'
import { Play } from 'lucide-react'
import { useMemo, useState, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { api, query, useRuns } from '../lib/api'
import { ago, localTime, minutes, modelTime, num, unit, words } from '../lib/format'
import { about, atFrame, fromResult, useSimulation } from '../lib/readings'
import type { ChartData, Component, Frames, Measured, Simulation, Values } from '../lib/types'
import { Chart, Spark } from '../parts/Chart'
import { Clock, ModeLine, MODES, useFrame, type Mode } from '../parts/Clock'
import { Inspector } from '../parts/Inspector'
import { NewModel } from '../parts/ModelMenu'
import { SystemMap } from '../parts/SystemMap'
import { Badge, Button, Empty, Loading, Note, Panel, Segments, Tabs } from '../parts/ui'
import { useDesk, useMay, useStart } from '../state'

export function ControlPage() {
  const { opened, loading } = useDesk()
  const [mode, setMode] = useState<Mode>('simulation')
  const may = useMay('edit_model')
  if (loading) return <Loading what="Opening the model" />
  if (!opened) return <><Head mode={mode} setMode={setMode} />{may ? <Panel title="Open an energy system to begin"><NewModel /></Panel> : <Empty title="No model yet">An engineer of your organisation has to create one.</Empty>}</>
  return <><Head mode={mode} setMode={setMode} />{mode === 'simulation' ? <Simulated key={opened.model.id} /> : <MeasuredView mode={mode} />}</>
}
const Head = ({ mode, setMode }: { mode: Mode; setMode: (m: Mode) => void }) => <header className="page-head"><div><h1>Energy Control Centre</h1><p>Observation only. GENII Energy has no connection to any control system.</p></div><Segments label="Kind of values" value={mode} onChange={setMode} options={MODES} /></header>

function Gauge({ label, value, unit: u, values, i, note, tone, to }: { label: string; value: number | string | null | undefined; unit?: string; values?: (number | null)[]; i?: number; note?: ReactNode; tone?: 'warning' | 'critical'; to?: string }) {
  const body = <><span className="tile-label">{label}</span><span className="value big">{num(value, u === 'Hz' ? 5 : 3)}{u && value !== null && value !== undefined && <small>{unit(u)}</small>}</span>{note && <span className="tile-note">{note}</span>}{values && <Spark values={values} cursor={i} label={`${label} over the period`} />}</>
  return to ? <Link className={`tile gauge ${tone ?? ''}`} to={to}>{body}</Link> : <div className={`tile gauge ${tone ?? ''}`}>{body}</div>
}

const short = (t: string) => { const s = t.split('. ')[0]; return s.length > 90 ? `${s.slice(0, 88)}…` : s }
const SETUP: { study: string; title: string; gives: string; inputs?: Values }[] = [
  { study: 'generation.dispatch', title: 'Dispatch of a day', gives: 'generation, storage, prices, carbon, flows' }, { study: 'grid.power_flow', title: 'Power flow', gives: 'voltages and loading' },
  { study: 'balance.frequency_response', title: 'Frequency response', gives: 'frequency after the largest loss' }, { study: 'demand.forecast', title: 'Demand forecast', gives: 'the next 48 hours', inputs: { scope: 'model' } },
]

function Simulated() {
  const { opened, chosen, modelId } = useDesk()
  const [pick, setPick] = useState('')
  const sim = useSimulation(pick)
  const others = (useRuns({ model_id: modelId, limit: 100 }).data ?? []).filter((r) => ['generation.dispatch', 'balance.scenario'].includes(r.study) && r.state === 'done' && r.status === 'ok')
  const s = sim.data
  const f = s?.frames ?? null
  const frame = useFrame(f?.index.length ?? 0)
  const [curve, setCurve] = useState<Curve>('supply')
  const start = useStart()
  const may = useMay('run_study')
  const all = opened!.version.document.components
  const reading = useMemo(() => (f ? atFrame(f, frame.i, all) : s?.network ? fromResult({ buses: s.network.buses, branches: s.network.branches }, all) : null), [f, frame.i, s?.network, all])
  if (!s) return <Loading what="Reading the last results" />
  const missing = [!f, !s.network, !s.frequency, !s.forecast]
  const run = (which: typeof SETUP) => which.forEach((x) => start.mutate({ study: x.study, inputs: x.inputs }))
  const need = SETUP.filter((_, k) => missing[k])
  const i = frame.i
  return (
    <>
      <div className="mode-row">{f ? <ModeLine mode="simulation">{s.source}, {modelTime(f.index[i])}. {s.synthetic && 'The system is synthetic and represents no real network. '}</ModeLine> : <ModeLine mode="simulation">Nothing has been calculated for this model yet.</ModeLine>}{others.length > 1 && <label className="inline-field">Result<select value={pick} onChange={(e) => setPick(e.target.value)}><option value="">Newest dispatch</option>{others.map((r) => <option key={r.id} value={r.id}>{r.title}: {short(r.summary)}, {ago(r.created_at)}</option>)}</select></label>}</div>
      {s.stale && <Note tone="warning" action={may && <Button busy={start.isPending} onClick={() => run(SETUP.slice(0, 2))}>Calculate again</Button>}>The dispatch belongs to version {s.run?.version} of the model, which is now at version {opened!.version.number}.</Note>}
      {need.length > 0 && <Note action={may && <Button kind={f ? 'plain' : 'primary'} icon={<Play size={15} />} busy={start.isPending} disabled={!Object.keys(all).length} onClick={() => run(need)}>{need.length === 1 ? `Run the ${need[0].title.toLowerCase()}` : `Run ${need.length} studies`}</Button>}>{f ? 'Not calculated yet: ' : 'The Control Centre shows results of studies. To fill it, run: '}{need.map((n) => `${n.title.toLowerCase()} (${n.gives})`).join('; ')}.</Note>}
      <Gauges s={s} f={f} i={i} />
      <div className="control-room">
        <div className="control-map"><SystemMap overlay={reading ?? undefined} height={500} />{f && <Clock index={f.index} frame={frame} />}</div>
        {chosen ? <Inspector key={chosen} readings={about(chosen, reading)} /> : <Side s={s} f={f} i={i} />}
      </div>
      {f && <Panel className="curves" title={<Tabs label="Curve" value={curve} onChange={setCurve} options={CURVES} />} side={<span className="muted">Click a chart to move to that hour</span>}><Chart title={false} key={curve} data={curveOf(curve, f, s, all)} cursor={curve === 'forecast' ? undefined : i} onPick={curve === 'forecast' ? undefined : (n) => { frame.setPlay(false); frame.set(n) }} height={280} /></Panel>}
      {!f && s.forecast?.chart && <Panel><Chart data={s.forecast.chart} /></Panel>}
    </>
  )
}

function Gauges({ s, f, i }: { s: Simulation; f: Frames | null; i: number }) {
  const kpi = (r: { kpis: { key: string; value: unknown }[] } | null | undefined, k: string) => r?.kpis.find((x) => x.key === k)?.value as number | undefined
  const at = (v: (number | null)[] | undefined) => v?.[i]
  const low = kpi(s.network, 'v_min_pu')
  const high = kpi(s.network, 'v_max_pu')
  const nadir = kpi(s.frequency?.run, 'nadir_hz')
  const busy = f ? Math.max(0, ...Object.values(f.loading).map((v) => v[i])) : kpi(s.network, 'max_loading_percent')
  const net = f ? f.imports[i] - f.exports[i] : undefined
  const short = f?.unserved[i] ?? 0
  const row = (key: keyof Frames) => f?.[key] as (number | null)[] | undefined
  const peak = s.forecast?.chart ? Math.max(...(s.forecast.chart.traces.find((t) => t.style === 'line')?.values ?? []).filter((v): v is number => v !== null)) : undefined
  return (
    <div className="tiles gauges">
      <Gauge label="Demand" value={at(row('demand'))} unit="MW" values={row('demand')} i={i} note={short > 0.01 ? `${num(short)} MW not served` : undefined} tone={short > 0.01 ? 'critical' : undefined} />
      <Gauge label="Generation" value={at(row('generation'))} unit="MW" values={row('generation')} i={i} />
      <Gauge label="Renewables" value={at(row('renewables'))} unit="MW" values={row('renewables')} i={i} note={f && f.generation[i] > 0 ? `${Math.round((100 * f.renewables[i]) / f.generation[i])} % of generation` : undefined} />
      <Gauge label="Nuclear" value={at(row('nuclear'))} unit="MW" values={row('nuclear')} i={i} />
      <Gauge label="Gas" value={at(row('gas'))} unit="MW" values={row('gas')} i={i} />
      <Gauge label={net !== undefined && net < 0 ? 'Net export' : 'Net import'} value={net === undefined ? undefined : Math.abs(net)} unit="MW" values={f?.imports.map((x, k) => x - f.exports[k])} i={i} />
      <Gauge label="Batteries" value={at(row('battery'))} unit="MW" values={row('battery')} i={i} note={f ? (f.battery[i] < 0 ? 'Charging' : f.battery[i] > 0 ? 'Discharging' : 'Idle') : undefined} />
      <Gauge label="Pumped hydro" value={at(row('pumped'))} unit="MW" values={row('pumped')} i={i} note={f ? (f.pumped[i] < 0 ? 'Pumping' : f.pumped[i] > 0 ? 'Generating' : 'Idle') : undefined} />
      <Gauge label="Energy stored" value={at(row('stored_mwh'))} unit="MWh" values={row('stored_mwh')} i={i} note={f && f.storage_capacity_mwh ? `of ${num(f.storage_capacity_mwh)} MWh` : undefined} />
      <Gauge label="Hydrogen production" value={at(row('hydrogen_kg_h'))} unit="kg/h" values={row('hydrogen_kg_h')} i={i} note={f ? `from ${num(f.electrolysis[i], 3)} MW` : undefined} />
      <Gauge label="Electricity price" value={at(row('price'))} unit="GBP/MWh" values={row('price')} i={i} note={f ? 'Marginal cost of the model' : undefined} />
      <Gauge label="Carbon intensity" value={at(row('carbon_g_kwh'))} unit="gCO2e/kWh" values={row('carbon_g_kwh')} i={i} />
      <Gauge label="Lowest frequency" value={nadir} unit="Hz" note={nadir !== undefined ? 'after the largest loss' : 'Not calculated'} tone={nadir !== undefined && nadir < 49.2 ? 'critical' : nadir !== undefined && nadir < 49.5 ? 'warning' : undefined} to={s.frequency ? `/balance?run=${s.frequency.run.id}` : '/balance?study=balance.frequency_response'} />
      <Gauge label="Voltage" value={low !== undefined ? `${low.toFixed(3)} to ${high?.toFixed(3)}` : undefined} unit="pu" note={low !== undefined ? 'power flow at one moment' : 'Not calculated'} to={s.network ? `/grid?run=${s.network.run.id}` : '/grid?study=grid.power_flow'} />
      <Gauge label="Busiest circuit" value={busy} unit="%" tone={busy !== undefined && busy > 100 ? 'critical' : busy !== undefined && busy >= 90 ? 'warning' : undefined} note={f ? (f.congested[i] ? `${f.congested[i]} at the limit` : 'No constraint active') : undefined} />
      <Gauge label="Forecast peak" value={peak} unit="MW" note={peak !== undefined ? 'of the forecast hours' : 'Not calculated'} to={s.forecast ? `/demand?run=${s.forecast.run.id}` : '/demand?study=demand.forecast&scope=model'} />
    </div>
  )
}

function Side({ s, f, i }: { s: Simulation; f: Frames | null; i: number }) {
  const { opened, choose } = useDesk()
  const all = opened!.version.document.components
  const busy = f ? Object.entries(f.loading).map(([k, v]) => [k, v[i]] as const).sort((a, b) => b[1] - a[1]).slice(0, 5) : []
  return (
    <div className="side">
      {f && <Panel title="Supply now">{Object.entries(f.groups).map(([g, v]) => { const top = Math.max(...Object.values(f.groups).map((x) => Math.abs(x[i])), 1); return <div key={g} className="meter"><span>{g}</span><i><b style={{ width: `${(100 * Math.abs(v[i])) / top}%` }} className={v[i] < 0 ? 'minus' : ''} /></i><strong>{num(v[i], 3)} MW</strong></div> })}</Panel>}
      {busy.length > 0 && <Panel title="Busiest circuits">{busy.map(([k, v]) => <button key={k} type="button" className="meter pick" onClick={() => choose(k)}><span>{all[k]?.name ?? k}</span><i><b className={v > 100 ? 'critical' : v >= 90 ? 'warning' : ''} style={{ width: `${Math.min(100, v)}%` }} /></i><strong>{num(v, 2)} %</strong></button>)}</Panel>}
      <Panel title="Events">
        {s.events.length === 0 ? <p className="muted">No study of this model has raised a warning.</p> : <ul className="events">{s.events.slice(0, 7).map((e) => <li key={e.id} className={e.level}><Badge tone={e.level === 'critical' ? 'critical' : 'warning'}>{e.level === 'critical' ? 'Failed check' : 'Warning'}</Badge><span>{e.text}</span><small>{localTime(e.at)}</small></li>)}</ul>}
      </Panel>
    </div>
  )
}

type Curve = 'supply' | 'price' | 'storage' | 'carbon' | 'hydrogen' | 'forecast'
const CURVES: { value: Curve; label: string }[] = [{ value: 'supply', label: 'Supply and demand' }, { value: 'price', label: 'Price' }, { value: 'storage', label: 'State of charge' }, { value: 'carbon', label: 'Carbon intensity' }, { value: 'hydrogen', label: 'Hydrogen' }, { value: 'forecast', label: 'Demand forecast' }]
function curveOf(c: Curve, f: Frames, s: Simulation, all: Record<string, Component>): ChartData {
  const base = { key: c, x_label: 'Hour', x_unit: '', x: f.index, limits: [], note: '' }
  const one = (key: string, label: string, values: (number | null)[], style: 'line' | 'area' = 'area') => ({ key, label, values, style, stack: false })
  if (c === 'supply') return { ...base, title: 'Supply and demand', y_label: 'Power', y_unit: 'MW', traces: [...Object.entries(f.groups).map(([g, v]) => ({ key: g, label: g, values: v, style: 'area' as const, stack: true })), { key: 'demand', label: 'Demand', values: f.demand, style: 'limit', stack: false }], note: 'Dashed: demand. Below zero, storage charges or power is exported. The rest of the supply feeds electrolysers and covers losses.' }
  if (c === 'price') return { ...base, title: 'Electricity price', y_label: 'Marginal cost', y_unit: 'GBP/MWh', traces: [one('price', 'Price', f.price)] }
  if (c === 'storage') return { ...base, title: 'Energy in storage', y_label: 'Energy', y_unit: 'MWh', traces: Object.entries(f.soc).map(([k, v]) => one(k, all[k]?.name ?? k, v, 'line')) }
  if (c === 'carbon') return { ...base, title: 'Carbon intensity', y_label: 'Carbon intensity', y_unit: 'gCO2e/kWh', traces: [one('c', 'Carbon intensity', f.carbon_g_kwh)] }
  if (c === 'hydrogen') return { ...base, title: 'Hydrogen production', y_label: 'Production', y_unit: 'kg/h', traces: [one('h', 'Hydrogen', f.hydrogen_kg_h)] }
  return s.forecast?.chart ?? { ...base, title: 'Demand forecast', x: [], y_label: 'Demand', y_unit: 'MW', traces: [], note: 'Run a demand forecast to see it here.' }
}

const NAMES: Record<string, string> = { demand: 'Demand', generation: 'Generation', frequency: 'Frequency', carbon_intensity: 'Carbon intensity', price: 'Prices', interconnector_flow: 'Interconnectors', generation_share: 'Share of generation', imbalance: 'Imbalance', wind_speed: 'Wind', irradiance: 'Sunshine', temperature: 'Temperature' }

/** Series of one unit and the same times share a chart. Others get their own, so that no value is filled in between. */
function together(quantity: string, rows: Measured['series']): ChartData[] {
  const sets = Object.groupBy(rows.filter((r) => r.points.length > 1), (r) => `${r.unit} ${r.points.length} ${r.points[0][0]} ${r.points.at(-1)![0]}`)
  return Object.entries(sets).map(([k, list]) => ({
    key: `${quantity} ${k}`, title: NAMES[quantity] ?? words(quantity), x_label: 'Time', x_unit: '', x: list![0].points.map((p) => new Date(p[0]).toISOString()), y_label: NAMES[quantity] ?? words(quantity), y_unit: list![0].unit, limits: [], note: '',
    traces: list!.map((r) => ({ key: r.id, label: r.name, values: r.points.map((p) => p[1]), style: 'line' as const, stack: false })),
  }))
}

/** Measurements as they were stored, by source. Results of simulations never appear here. */
function MeasuredView({ mode }: { mode: 'live' | 'historical' }) {
  const [at, setAt] = useState('')
  const [hours, setHours] = useState(24)
  const q = useQuery({ queryKey: ['measured', mode, at, hours], queryFn: () => api<Measured>(`/control-centre/measured${query({ mode, at: mode === 'historical' && at ? new Date(at).toISOString() : null, hours })}`), refetchInterval: mode === 'live' ? 60_000 : false })
  const list = q.data?.series ?? []
  const groups = Object.entries(Object.groupBy(list, (x) => x.quantity))
  const index = useMemo(() => [...new Set(list.flatMap((x) => x.points.map((p) => new Date(p[0]).toISOString())))].sort(), [list])
  const frame = useFrame(index.length)
  const moment = index[frame.i]
  return (
    <>
      <ModeLine mode={mode}>{mode === 'live' ? 'Only values that a source published recently. Each shows its age.' : 'Stored measurements of a past period, not the state of the network now.'}</ModeLine>
      {mode === 'historical' && <div className="filters"><label>Period ends<input type="datetime-local" value={at} onChange={(e) => setAt(e.target.value)} /></label><label>Length<select value={hours} onChange={(e) => setHours(Number(e.target.value))}>{[6, 24, 72, 168, 336].map((h) => <option key={h} value={h}>{h < 48 ? `${h} hours` : `${h / 24} days`}</option>)}</select></label></div>}
      {q.isLoading ? <Loading what="Reading measurements" /> : list.length === 0 ? (
        <Empty title={mode === 'live' ? 'No live data' : 'No measurements in this period'} action={<div className="actions"><Link className="btn primary" to="/data">Set up a data source</Link>{mode !== 'live' && <Link className="btn" to="/data?tab=series">Upload measurements</Link>}</div>}>{mode === 'live' ? (q.data?.connected.length ? 'The connected sources have not delivered a recent value. Import one of their feeds.' : 'No source is connected. Nothing is shown here until one delivers measurements, and simulated values are never used in their place.') : 'Choose another period, import a feed of a source, or upload measurements as a file.'}</Empty>
      ) : (
        <>
          {mode === 'historical' && index.length > 1 && <Clock index={index} frame={frame} />}
          {groups.map(([quantity, rows]) => (
            <Panel key={quantity} title={NAMES[quantity] ?? words(quantity)}>
              <div className="tiles">{rows!.map((x) => { const past = mode === 'historical' && moment ? x.points.filter((p) => new Date(p[0]).toISOString() <= moment).at(-1) : null; const k = past ? x.points.indexOf(past) : x.points.length - 1; return <Gauge key={x.id} label={x.name} value={past ? past[1] : x.value} unit={x.unit} values={x.points.map((p) => p[1])} i={k} note={`${x.source}, ${mode === 'live' ? `${minutes(x.age_minutes)} old` : localTime(past ? past[0] : x.at)}`} /> })}</div>
              {together(quantity, rows!).map((c) => <Chart key={c.key} data={c} height={210} title={false} cursor={mode === 'historical' && moment ? c.x.findLastIndex((x) => String(x) <= moment) : undefined} />)}
            </Panel>
          ))}
        </>
      )}
    </>
  )
}
