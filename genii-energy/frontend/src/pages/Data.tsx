import { useMutation, useQuery } from '@tanstack/react-query'
import { Download, Plug, RefreshCw, Upload } from 'lucide-react'
import { useMemo, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { api, client } from '../lib/api'
import { ago, localTime, num, unit, words } from '../lib/format'
import { chosen as picked, defaults } from '../lib/schema'
import type { Schema, Values } from '../lib/types'
import { Chart } from '../parts/Chart'
import { Form } from '../parts/Form'
import { Badge, Button, DataTable, Dialog, Empty, Failed, Field, Loading, Note, Panel, Tabs, useComplain, useSay, type Tone } from '../parts/ui'
import { useDesk, useMay } from '../state'

type Tab = 'sources' | 'series' | 'imports' | 'factors' | 'documents'
export function DataPage() {
  const [params, setParams] = useSearchParams()
  const tab = (params.get('tab') as Tab | null) ?? 'sources'
  const setTab = (t: Tab) => setParams(t === 'sources' ? {} : { tab: t }, { replace: true })
  return (
    <>
      <header className="page-head"><div><h1>Data and Integrations</h1><p>Where numbers come from, how old they are and how good they are</p></div><Tabs label="Data" value={tab} onChange={setTab} options={[{ value: 'sources', label: 'Sources' }, { value: 'series', label: 'Time series' }, { value: 'imports', label: 'Imports' }, { value: 'factors', label: 'Emission factors' }, { value: 'documents', label: 'Documents' }]} /></header>
      {{ sources: <Sources />, series: <SeriesList />, imports: <Imports />, factors: <Factors />, documents: <Documents /> }[tab]}
    </>
  )
}

interface Connector { key: string; title: string; operator: string; home: string; licence: string; summary: string; access: string; auth: string; key_help: string; requests_per_minute: number; options: Record<string, string>; testable: boolean; feeds: { key: string; title: string; updates: string; schema: Schema }[]; enabled: boolean; has_key: boolean; values: Record<string, string>; state: string; message: string; tested_at: string | null }
const STATES: Record<string, [Tone, string]> = { connected: ['good', 'Connected'], failed: ['critical', 'Failed'], untested: ['neutral', 'Not tested'], not_configured: ['warning', 'Not configured'], files: ['info', 'Files to import'] }

function Sources() {
  const q = useQuery({ queryKey: ['connectors'], queryFn: () => api<Connector[]>('/connectors') })
  const [open, setOpen] = useState<string | null>(null)
  if (!q.data) return q.error ? <Failed error={q.error} /> : <Loading what="Reading the sources" />
  const groups: [string, Connector[]][] = [['Read over the network', q.data.filter((c) => c.access !== 'files' && !c.key.startsWith('genii_'))], ['Published as files', q.data.filter((c) => c.access === 'files')], ['Other GENII platforms', q.data.filter((c) => c.key.startsWith('genii_'))]]
  const shown = q.data.find((c) => c.key === open)
  return (
    <>
      <Note>A source counts as connected only after a test against its real service has succeeded. Until then nothing is shown as live.</Note>
      {groups.map(([title, list]) => list.length > 0 && <section key={title} className="cards-section"><h2>{title}</h2><div className="cards">{list.map((c) => { const [tone, text] = STATES[c.state] ?? ['neutral', words(c.state)]; return (
        <button key={c.key} type="button" className="card" onClick={() => setOpen(c.key)}><span className="card-head"><b>{c.title}</b><Badge tone={tone}>{text}</Badge></span><span>{c.summary}</span><small>{c.operator}{c.enabled && ', switched on'}{c.tested_at && `, tested ${ago(c.tested_at)}`}</small></button>
      ) })}</div></section>)}
      {shown && <SourceDialog c={shown} onClose={() => setOpen(null)} />}
    </>
  )
}

function SourceDialog({ c, onClose }: { c: Connector; onClose: () => void }) {
  const may = useMay('manage_connectors')
  const mayImport = useMay('import_data')
  const say = useSay()
  const complain = useComplain()
  const [options, setOptions] = useState<Record<string, string>>(c.values)
  const [key, setKey] = useState('')
  const [feed, setFeed] = useState(c.feeds[0]?.key ?? '')
  const f = c.feeds.find((x) => x.key === feed)
  const [given, setGiven] = useState<Values>({})
  const after = { onError: complain, onSettled: () => void client.invalidateQueries({ queryKey: ['connectors'] }) }
  const save = useMutation({ mutationFn: (enabled: boolean) => api(`/connectors/${c.key}`, { method: 'PATCH', body: { enabled, ...(Object.keys(c.options).length ? { options } : {}), ...(key ? { credential: key } : {}) } }), ...after, onSuccess: () => { setKey(''); say(`${c.title} saved`, 'good') } })
  const test = useMutation({ mutationFn: () => api<Connector>(`/connectors/${c.key}/test`, { method: 'POST' }), ...after, onSuccess: (r) => say(r.message || STATES[r.state][1], r.state === 'connected' ? 'good' : 'critical') })
  const go = useMutation({ mutationFn: () => api(`/connectors/${c.key}/ingest`, { body: { feed, parameters: f ? picked(f.schema, given) : {} } }), ...after, onSuccess: () => { void client.invalidateQueries({ queryKey: ['ingestions'] }); say('Import started. Its outcome appears under Imports', 'good') } })
  return (
    <Dialog wide title={c.title} onClose={onClose}>
      <p>{c.summary}</p>
      <dl className="pairs"><div><dt>Operator</dt><dd>{c.operator}</dd></div><div><dt>Licence</dt><dd>{c.licence}</dd></div><div><dt>Website</dt><dd><a href={c.home} target="_blank" rel="noreferrer">{c.home.replace('https://', '')}</a></dd></div><div><dt>Own limit</dt><dd>{c.requests_per_minute} requests a minute</dd></div><div><dt>State</dt><dd>{STATES[c.state]?.[1] ?? c.state}{c.tested_at && `, ${localTime(c.tested_at)}`}</dd></div></dl>
      {c.message && <Note tone={c.state === 'failed' ? 'critical' : 'info'}>{c.message}</Note>}
      {c.access === 'files' ? <Note>This source publishes files. Download them from its website and import measurements under Time series, or networks from the model menu.</Note> : <>
        {may && <section><h3>Access</h3>
          {Object.entries(c.options).map(([k, help]) => <Field key={k} label={words(k)} hint={help}><input value={options[k] ?? ''} onChange={(e) => setOptions({ ...options, [k]: e.target.value })} /></Field>)}
          {c.auth === 'key' && <Field label="Key" hint={`${c.key_help} ${c.has_key ? 'A key is stored, encrypted. It is never shown again.' : ''}`}><input type="password" autoComplete="off" value={key} placeholder={c.has_key ? 'Leave empty to keep the stored key' : ''} onChange={(e) => setKey(e.target.value)} /></Field>}
          <div className="actions"><Button kind={c.enabled ? 'plain' : 'primary'} busy={save.isPending} onClick={() => save.mutate(true)}>{c.enabled ? 'Save' : 'Switch on'}</Button>{c.enabled && <Button busy={save.isPending} onClick={() => save.mutate(false)}>Switch off</Button>}{c.testable && <Button icon={<Plug size={15} />} busy={test.isPending} onClick={() => test.mutate()}>Test the connection</Button>}</div>
        </section>}
        {c.feeds.length > 0 && mayImport && <section><h3>Import</h3>
          <Field label="Feed" hint={f?.updates}><select value={feed} onChange={(e) => { setFeed(e.target.value); setGiven({}) }}>{c.feeds.map((x) => <option key={x.key} value={x.key}>{x.title}</option>)}</select></Field>
          {f && <Form schema={dated(f.schema)} values={{ ...defaults(f.schema), ...given }} onChange={setGiven} />}
          <div className="actions"><Button kind="primary" icon={<Download size={15} />} busy={go.isPending} disabled={!c.enabled} onClick={() => go.mutate()}>Import this feed</Button>{!c.enabled && <span className="muted">Switch the source on first</span>}</div>
        </section>}
      </>}
    </Dialog>
  )
}
const dated = (s: Schema): Schema => ({ ...s, properties: Object.fromEntries(Object.entries(s.properties ?? {}).map(([k, p]) => [k, JSON.stringify(p).includes('date-time') ? { ...p, pattern: '^\\d{4}-\\d{2}-\\d{2}' } : p])) })

interface SeriesRow { id: string; name: string; quantity: string; unit: string; mode: string; source: string; synthetic: boolean; connector: string | null; fetched_at: string | null; interval_minutes: number | null; created_at: string; details: Record<string, unknown> }
const MODE: Record<string, [Tone, string]> = { live: ['good', 'Measured, live source'], historical: ['info', 'Measured'], simulation: ['neutral', 'Simulated'], forecast: ['neutral', 'Forecast'] }
function SeriesList() {
  const q = useQuery({ queryKey: ['series'], queryFn: () => api<SeriesRow[]>('/series') })
  const [open, setOpen] = useState<SeriesRow | null>(null)
  const [adding, setAdding] = useState(false)
  const may = useMay('import_data')
  if (!q.data) return <Loading />
  return (
    <>
      {open && <SeriesChart s={open} />}
      <Panel title={`${q.data.length} series`} side={may && <Button icon={<Upload size={15} />} onClick={() => setAdding(true)}>Import a CSV file</Button>} flush>
        {q.data.length === 0 ? <Empty title="No time series yet">Import a file of measurements, a feed of a source, or keep the curves of a result.</Empty> : (
          <ul className="runs">{q.data.map((s) => { const [tone, text] = MODE[s.mode] ?? ['neutral', s.mode]; return <li key={s.id} className={open?.id === s.id ? 'on' : ''}><button type="button" onClick={() => setOpen(s)}><span className="run-title"><b>{s.name}</b><Badge tone={tone}>{text}</Badge>{s.synthetic && <Badge tone="warning">Synthetic or calculated</Badge>}</span><span className="run-text">{words(s.quantity)}, {unit(s.unit)}, from {s.source}</span><small>Stored {ago(s.fetched_at ?? s.created_at)}{s.interval_minutes && `, every ${s.interval_minutes} min`}</small></button></li> })}</ul>
        )}
      </Panel>
      {adding && <ImportDialog onClose={() => setAdding(false)} />}
    </>
  )
}
function SeriesChart({ s }: { s: SeriesRow }) {
  const q = useQuery({ queryKey: ['values', s.id], queryFn: () => api<{ at: string[]; values: (number | null)[]; quality: string[] }>(`/series/${s.id}/values`) })
  const bad = q.data?.quality.filter((v) => v !== 'good').length ?? 0
  const data = useMemo(() => q.data && { key: s.id, title: s.name, x_label: 'Time (UTC)', x_unit: '', x: q.data.at, y_label: words(s.quantity), y_unit: s.unit, traces: [{ key: 'v', label: s.name, values: q.data.values, style: 'line' as const, stack: false }], limits: [], note: `${s.source}. ${num(q.data.at.length)} values${bad ? `, ${bad} missing or doubtful` : ''}.` }, [q.data, s, bad])
  return <Panel>{data ? <Chart data={data} /> : <Loading />}</Panel>
}

function ImportDialog({ onClose }: { onClose: () => void }) {
  const [f, set] = useState({ time: 'time', value: 'value', name: '', quantity: 'demand', unit: 'MW', source: '', mode: 'historical' })
  const [file, setFile] = useState<File | null>(null)
  const say = useSay()
  const go = useMutation({
    mutationFn: () => { const form = new FormData(); form.set('file', file!); for (const [k, v] of Object.entries(f)) form.set(k, v); return api('/series/import', { form }) },
    onSuccess: () => { void client.invalidateQueries({ queryKey: ['series'] }); void client.invalidateQueries({ queryKey: ['measured'] }); say('Series imported', 'good'); onClose() },
  })
  const text = (k: keyof typeof f, label: string, hint?: string) => <Field label={label} hint={hint}><input required value={f[k]} onChange={(e) => set({ ...f, [k]: e.target.value })} /></Field>
  return (
    <Dialog title="Import measurements" onClose={onClose}>
      <form className="form" onSubmit={(e) => { e.preventDefault(); go.mutate() }}>
        <Field label="CSV file" hint="One row for each time, with a header line. Times without a zone are read as UTC."><input type="file" accept=".csv,text/csv" required onChange={(e) => setFile(e.target.files?.[0] ?? null)} /></Field>
        {text('time', 'Column with the time')}{text('value', 'Column with the value')}{text('name', 'Name of the series')}
        <Field label="Quantity"><select value={f.quantity} onChange={(e) => set({ ...f, quantity: e.target.value })}>{['demand', 'generation', 'frequency', 'carbon_intensity', 'price', 'interconnector_flow', 'wind_speed', 'irradiance', 'temperature'].map((x) => <option key={x} value={x}>{words(x)}</option>)}</select></Field>
        {text('unit', 'Unit')}{text('source', 'Source', 'Who measured or published these values')}
        <Field label="What are they?"><select value={f.mode} onChange={(e) => set({ ...f, mode: e.target.value })}><option value="historical">Measurements</option><option value="simulation">Results of a simulation</option></select></Field>
        <Failed error={go.error} />
        <Button kind="primary" type="submit" busy={go.isPending}>Import</Button>
      </form>
    </Dialog>
  )
}

interface Ingestion { id: string; connector: string; feed: string; state: string; rows: number; quality: Record<string, unknown>; error: string; url: string; source_time: string | null; created_at: string }
function Imports() {
  const q = useQuery({ queryKey: ['ingestions'], queryFn: () => api<Ingestion[]>('/ingestions') })
  if (!q.data) return <Loading />
  if (!q.data.length) return <Empty title="Nothing imported yet">Every import from a source is recorded here with its address, time, row count and quality.</Empty>
  return <Panel title="Imports" side={<Button kind="quiet" icon={<RefreshCw size={14} />} onClick={() => void q.refetch()}>Refresh</Button>} flush><ul className="runs">{q.data.map((x) => <li key={x.id}><div><span className="run-title"><b>{words(x.connector)}, {x.feed.replace(/_/g, ' ')}</b><Badge tone={x.state === 'done' ? 'good' : x.state === 'failed' ? 'critical' : 'info'}>{words(x.state)}</Badge></span><span className="run-text">{x.error || `${num(x.rows)} rows${Object.keys(x.quality).length ? `, ${Object.entries(x.quality).filter(([, v]) => typeof v !== 'object').map(([k, v]) => `${k.replace(/_/g, ' ')} ${num(v)}`).join(', ')}` : ''}`}</span><small>{ago(x.created_at)}{x.source_time && `, newest value ${localTime(x.source_time)}`}{x.url && `, ${x.url}`}</small></div></li>)}</ul></Panel>
}

interface Factor { key: string; name: string; scope: number; value: number; unit: string; year: number | null; source: string }
function Factors() {
  const q = useQuery({ queryKey: ['factors'], queryFn: () => api<Factor[]>('/emission-factors') })
  const col = (key: string, label: string) => ({ key, label, unit: '', limit: null })
  if (!q.data) return <Loading />
  return <Panel title="Emission factors" flush><DataTable columns={[col('name', 'Name'), col('scope', 'Scope'), col('value', 'Value'), col('unit', 'Unit'), col('source', 'Source')]} rows={q.data.map((x) => ({ ...x, name: x.year ? `${x.name}, ${x.year}` : x.name, unit: unit(x.unit) }))} /></Panel>
}

interface Doc { id: string; name: string; media_type: string; size: number; author: string; created_at: string }
function Documents() {
  const q = useQuery({ queryKey: ['documents'], queryFn: () => api<Doc[]>('/documents') })
  const { modelId } = useDesk()
  const may = useMay('write_records')
  const complain = useComplain()
  const up = useMutation({ mutationFn: (file: File) => { const form = new FormData(); form.set('file', file); if (modelId) form.set('model_id', modelId); return api('/documents', { form }) }, onError: complain, onSuccess: () => client.invalidateQueries({ queryKey: ['documents'] }) })
  if (!q.data) return <Loading />
  return (
    <Panel title="Documents" side={may && <label className="btn plain"><Upload size={15} />Add a file<input type="file" hidden onChange={(e) => { const f = e.target.files?.[0]; if (f) up.mutate(f); e.target.value = '' }} /></label>} flush>
      {q.data.length === 0 ? <Empty title="No documents yet">Keep data sheets, certificates and imported files with the model.</Empty> : <ul className="runs">{q.data.map((d) => <li key={d.id}><a href={`/api/documents/${d.id}/content`}><span className="run-title"><b>{d.name}</b></span><small>{num(d.size / 1024, 3)} kB, {d.author}, {ago(d.created_at)}</small></a></li>)}</ul>}
    </Panel>
  )
}
