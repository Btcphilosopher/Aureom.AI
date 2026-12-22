import { ChevronRight, CircleCheck, CircleX, Download, FlaskConical, History, LayoutTemplate, ListOrdered, LoaderCircle, Network, Play, Plus, Redo2, Save, Undo2, Upload } from 'lucide-react'
import { useQuery } from '@tanstack/react-query'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useBlocker, useLocation, useNavigate, useParams } from 'react-router-dom'
import { api, useApi } from '../components/api'
import { count, duration, sentence, when } from '../components/format'
import type { Automation, Definition, Dict, ExecutionDetail, NodeType, Report, Template, Version } from '../components/types'
import { Button, Dialog, Empty, Facts, LevelMark, Loaded, Loading, Note, useAction, useCan } from '../components/ui'
import { InputFields, ready } from '../dashboard/inputs'
import { Canvas } from './Canvas'
import { FlowPanel } from './FlowPanel'
import { arrange, complete, EMPTY, freeId, inOrder, inside, placed, references, rename, replaceInside } from './graph'
import { StepPanel } from './StepPanel'

type Open = 'versions' | 'preview' | 'templates' | 'run' | 'test' | 'problems' | null
const PLACED_ALONE = new Set(['trigger', 'schedule', 'complete'])

export default function Builder() {
  const { id } = useParams()
  const at = useLocation() as { state?: { definition?: Definition; inputs?: Dict; instruction?: string } | null }
  const saved = useApi<Automation>(`/automations/${id}`, { enabled: Boolean(id), staleTime: Infinity, refetchOnMount: 'always' })
  if (id && saved.error) return <div className="content"><Note kind="critical">{saved.error.message}</Note></div>
  if (id && (!saved.data?.definition || saved.isFetching)) return <Loading />
  return <Editor key={id ?? 'new'} automation={id ? saved.data! : null} start={id ? saved.data!.definition! : at.state?.definition ?? EMPTY} inputs={id ? saved.data!.default_inputs : at.state?.inputs ?? {}} instruction={at.state?.instruction} fresh={!id && !at.state?.definition} />
}

function Editor({ automation, start, inputs, instruction, fresh }: { automation: Automation | null; start: Definition; inputs: Dict; instruction?: string; fresh: boolean }) {
  const go = useNavigate()
  const can = useCan()
  const editable = can('automation:edit')
  const kinds = useApi<NodeType[]>('/workflows/nodes', { staleTime: Infinity })
  const byType = useMemo(() => new Map((kinds.data ?? []).map((k) => [k.type, k])), [kinds.data])

  // --- the document, with undo ---
  const [track, setTrack] = useState(() => ({ past: [] as Definition[], now: placed(start), next: [] as Definition[] }))
  const [base, setBase] = useState(track.now)
  const [version, setVersion] = useState(automation?.version ?? null)
  const d = track.now
  const lastEdit = useRef(0)
  const edit = useCallback((change: Definition | ((d: Definition) => Definition)) => setTrack((t) => {
    const now = typeof change === 'function' ? change(t.now) : change
    const joined = Date.now() - lastEdit.current < 700 && t.past.length > 0 // typing counts as one change
    lastEdit.current = Date.now()
    return { past: joined ? t.past : [...t.past.slice(-99), t.now], now, next: [] }
  }), [])
  const undo = useCallback(() => setTrack((t) => (t.past.length ? { past: t.past.slice(0, -1), now: t.past.at(-1)!, next: [t.now, ...t.next] } : t)), [])
  const redo = useCallback(() => setTrack((t) => (t.next.length ? { past: [...t.past, t.now], now: t.next[0]!, next: t.next.slice(1) } : t)), [])
  const dirty = d !== base

  const [path, setPath] = useState<string[]>([])
  const [selected, setSelected] = useState<string | null>(null)
  const [open, setOpen] = useState<Open>(fresh ? 'templates' : null)
  const [find, setFind] = useState('')
  const graph = inside(d, path)
  const step = graph.nodes.find((n) => n.id === selected) ?? null
  const enter = (p: string[]) => { setPath(p); setSelected(null) }

  // --- checking, always up to date ---
  const [settled, setSettled] = useState(d)
  useEffect(() => { const t = setTimeout(() => setSettled(d), 350); return () => clearTimeout(t) }, [d])
  const report = useQuery({ queryKey: ['/workflows/validate', settled], queryFn: () => api.post<Report>('/workflows/validate', { definition: settled }), enabled: settled.nodes.length > 0, placeholderData: (old) => old, retry: false })
  const errors = report.data?.problems.filter((p) => p.severity === 'error') ?? []
  const problems = useMemo(() => new Map((report.data?.problems ?? []).filter((p) => p.node).map((p) => [p.node!, p.message])), [report.data])

  // --- changes to the graph ---
  const change = (f: Parameters<typeof replaceInside>[2]) => edit((x) => replaceInside(x, path, f))
  const add = (type: string, spot?: { x: number; y: number }) => {
    const kind = byType.get(type)
    if (!kind) return
    const id = freeId(d, type)
    const from = step ?? (graph.nodes.length ? [...graph.nodes].sort((a, b) => (b.position?.y ?? 0) - (a.position?.y ?? 0))[0]! : null)
    const port = from && byType.get(from.type)?.ports.find((p) => !graph.edges.some((e) => e.source === from.id && e.port === p))
    // Added with a click, a step follows the chosen one. Dropped somewhere, it waits to be connected.
    const position = spot ?? { x: (from?.position?.x ?? 0) + (port === 'false' || port === 'rejected' ? 264 : 0), y: from ? (from.position?.y ?? 0) + 128 : 0 }
    change((g) => ({
      nodes: [...g.nodes, { id, type, name: kind.title, params: {}, retry: { attempts: 3, delay: 2, backoff: 2 }, timeout: null, on_error: 'fail', position, body: type === 'loop' ? { nodes: [], edges: [] } : null }],
      edges: !spot && from && port && !PLACED_ALONE.has(type) || (!spot && from && port && type === 'complete') ? [...g.edges, { source: from.id, target: id, port }] : g.edges,
    }))
    setSelected(id)
  }

  // --- saving and running ---
  const refresh = ['/automations', '/overview', '/executions']
  const save = useAction(async () => {
    if (!automation) return api.post<Automation>('/automations', { definition: d, default_inputs: inputs, ...(instruction ? { instruction } : {}) })
    return api.patch<Automation>(`/automations/${automation.id}`, { definition: d, base_version: version, note: 'changed in the workflow builder' })
  }, { refresh, done: (a) => `Saved as version ${a.version}` })
  const keep = async (): Promise<Automation> => {
    if (automation && !dirty) return automation
    const a = await save.mutateAsync()
    setBase(d); setVersion(a.version)
    return a
  }
  const leaving = useRef(false)
  const saveNow = async () => { const a = await keep().catch(() => null); if (a && !automation) { leaving.current = true; go(`/builder/${a.id}`, { replace: true }) } }

  useEffect(() => {
    const keys = (e: KeyboardEvent) => {
      if (!(e.metaKey || e.ctrlKey)) return
      const typing = e.target instanceof HTMLInputElement || e.target instanceof HTMLTextAreaElement
      if (e.key === 's') { e.preventDefault(); if (editable && dirty) void saveNow() }
      else if (e.key === 'z' && !typing) { e.preventDefault(); if (e.shiftKey) redo(); else undo() }
    }
    const warn = (e: BeforeUnloadEvent) => { if (dirty) e.preventDefault() }
    window.addEventListener('keydown', keys); window.addEventListener('beforeunload', warn)
    return () => { window.removeEventListener('keydown', keys); window.removeEventListener('beforeunload', warn) }
  })
  const leave = useBlocker(({ currentLocation: a, nextLocation: b }) => dirty && !leaving.current && a.pathname !== b.pathname)

  if (kinds.isPending) return <Loading />
  const categories = [...new Set((kinds.data ?? []).map((k) => k.category))]
  const order = ['Start', 'Files', 'Documents', 'Forms', 'Spreadsheets', 'Office', 'Email', 'Browser', 'Desktop', 'Applications', 'Data', 'Logic', 'People']
  categories.sort((a, b) => order.indexOf(a) - order.indexOf(b))
  const shown = (k: NodeType) => `${k.title} ${k.description} ${k.type}`.toLowerCase().includes(find.toLowerCase())

  return (
    <div className="builder">
      <div className="bar">
        <label className="sr" htmlFor="flow-name">Name</label>
        <input id="flow-name" className="title" value={d.name} disabled={!editable} onChange={(e) => edit({ ...d, name: e.target.value })} />
        {automation && <span className="small muted num">Version {version}{dirty && ', changed'}</span>}
        <button className="btn quiet small" onClick={() => setOpen('problems')} aria-live="polite">
          {!d.nodes.length ? <span className="muted">Empty</span> : report.isFetching && !report.data ? <LoaderCircle size={15} className="spin" /> : errors.length ? <><CircleX size={15} color="var(--critical)" /> {count(errors.length, 'thing')} to settle</> : <><CircleCheck size={15} color="var(--good)" /> Ready to run</>}
        </button>
        <span className="grow" />
        <Button look="quiet" small icon={<Undo2 size={15} />} aria-label="Undo" title="Undo" disabled={!track.past.length} onClick={undo} />
        <Button look="quiet" small icon={<Redo2 size={15} />} aria-label="Redo" title="Redo" disabled={!track.next.length} onClick={redo} />
        {editable && <Button look="quiet" small icon={<Network size={15} />} aria-label="Arrange the steps" title="Arrange the steps" onClick={() => change((g) => arrange(g))} />}
        {editable && !automation && <Button small icon={<LayoutTemplate size={14} />} onClick={() => setOpen('templates')}>Templates</Button>}
        {automation && <Button small icon={<History size={14} />} onClick={() => setOpen('versions')}>Versions</Button>}
        <Button look="quiet" small icon={<Download size={15} />} aria-label="Save as a file" title="Save as a file" disabled={!d.nodes.length} onClick={() => download(d)} />
        <Button small icon={<ListOrdered size={14} />} disabled={!d.nodes.length} onClick={() => setOpen('preview')}>Preview</Button>
        {can('automation:run') && <><Button small icon={<FlaskConical size={14} />} disabled={!d.nodes.length || errors.length > 0} onClick={() => setOpen('test')}>Test</Button><Button small icon={<Play size={14} />} disabled={!d.nodes.length || errors.length > 0} onClick={() => setOpen('run')}>Run</Button></>}
        {editable && <Button small look="primary" icon={<Save size={14} />} busy={save.isPending} disabled={!d.nodes.length || (Boolean(automation) && !dirty)} onClick={() => void saveNow()}>Save</Button>}
      </div>

      <aside className="library" aria-label="Blocks">
        <input className="input" type="search" placeholder="Find a block" aria-label="Find a block" value={find} onChange={(e) => setFind(e.target.value)} />
        {categories.map((c) => {
          const blocks = kinds.data!.filter((k) => k.category === c && shown(k))
          return blocks.length > 0 && (
            <div key={c}><h3>{c}</h3>{blocks.map((k) => (
              <button key={k.type} className="block" title={k.description} draggable={editable} disabled={!editable} onDragStart={(e) => { e.dataTransfer.setData('application/genii-block', k.type); e.dataTransfer.effectAllowed = 'copy' }} onClick={() => add(k.type)}><span>{k.title}</span><LevelMark level={k.level} bare /></button>
            ))}</div>
          )
        })}
      </aside>

      <div className="canvas">
        {path.length > 0 && <nav className="crumbs" aria-label="Open loops"><button className="link" onClick={() => enter([])}>{d.name}</button>{path.map((p, i) => <span key={p} className="row tight"><ChevronRight size={14} /><button className="link" onClick={() => enter(path.slice(0, i + 1))}>{inside(d, path.slice(0, i)).nodes.find((n) => n.id === p)?.name || p}</button></span>)}</nav>}
        <Canvas graph={graph} kinds={byType} problems={problems} selected={selected} editable={editable} view={`${path.join('/')}|${version}`}
          onSelect={setSelected} onOpen={(loop) => enter([...path, loop])} onChange={(g) => change(() => g)} onDrop={add} />
        {!graph.nodes.length && <div className="hint-empty"><p>{path.length ? 'Nothing happens for each item yet.' : 'This workflow has no steps yet.'}</p><p className="muted">Click a block, or drag it here.</p></div>}
      </div>

      <aside className="config" aria-label="Settings">
        {step ? (
          <StepPanel key={`${path.join('/')}/${step.id}`} step={step} kind={byType.get(step.type)} definition={d} kinds={byType} references={references(d, path, step.id, byType)} problems={(report.data?.problems ?? []).filter((p) => p.node === step.id && p.severity === 'error')} editable={editable}
            onChange={(n) => change((g) => ({ ...g, nodes: g.nodes.map((x) => (x.id === step.id ? n : x)) }))}
            onRename={(to) => { edit((x) => rename(x, step.id, to)); setSelected(to) }}
            onRemove={() => { change((g) => ({ nodes: g.nodes.filter((n) => n.id !== step.id), edges: g.edges.filter((e) => e.source !== step.id && e.target !== step.id) })); setSelected(null) }}
            onOpen={() => enter([...path, step.id])} />
        ) : <FlowPanel d={d} onChange={edit} references={references(d, [], null, byType)} editable={editable} />}
      </aside>

      {open === 'templates' && <Templates onClose={() => setOpen(null)} onChoose={(x) => { edit(placed(x)); enter([]); setOpen(null) }} />}
      {open === 'versions' && automation && <Versions id={automation.id} current={version!} onClose={() => setOpen(null)} onChoose={(v) => { edit(placed(v.definition)); enter([]); setOpen(null) }} />}
      {open === 'problems' && (
        <Dialog title={errors.length ? 'Before this can run' : 'Ready to run'} onClose={() => setOpen(null)}>
          {(report.data?.problems ?? []).map((p, i) => <Note key={i} kind={p.severity === 'error' ? 'critical' : 'warning'}>{p.node && <button className="link" onClick={() => { const loop = d.nodes.find((n) => n.body?.nodes.some((x) => x.id === p.node)); setPath(loop ? [loop.id] : []); setSelected(p.node); setOpen(null) }}>{[...inOrder(d)].find((x) => x.node.id === p.node)?.node.name || p.node}</button>}{p.node && ': '}{sentence(p.message)}</Note>)}
          {!report.data?.problems.length && <p>{d.nodes.length ? 'Every step has what it needs.' : 'Add the first step.'}</p>}
        </Dialog>
      )}
      {open === 'preview' && (
        <Dialog wide title="What will happen" onClose={() => setOpen(null)}>
          <div className="panel scroll"><table><thead><tr><th>Step</th><th>Application</th><th>Level</th><th>Asks a person</th></tr></thead><tbody>{inOrder(d).map(({ node: n, depth }) => {
            const k = byType.get(n.type)
            return <tr key={n.id}><td style={{ paddingLeft: 14 + depth * 20 }}>{n.name || n.id}{depth > 0 && <span className="small muted"> for each item</span>}</td><td>{k?.application}</td><td>{k && <LevelMark level={k.level} />}</td><td>{report.data?.approvals.some((a) => a.node === n.id) ? 'Yes' : <span className="muted">No</span>}</td></tr>
          })}</tbody></table></div>
          {report.data && <Facts rows={[['Applications', report.data.applications.join(', ')], ['Highest level', <LevelMark key="l" level={report.data.level} />], ['Estimated time', `${duration(report.data.estimated_seconds)}, without waiting for people`], ['Is complete when', d.completion.map((c) => c.description).join('; ')]]} />}
          {errors.length > 0 && <Note kind="critical">{count(errors.length, 'thing')} still {errors.length === 1 ? 'has' : 'have'} to be settled before it can run.</Note>}
        </Dialog>
      )}
      {(open === 'run' || open === 'test') && <Start test={open === 'test'} d={d} initial={inputs} changed={dirty || !automation} keep={keep} onClose={() => setOpen(null)} onStarted={(run) => { leaving.current = true; go(`/runs/${run}`) }} approved={automation ? automation.plan_approved : !instruction} />}
      {leave.state === 'blocked' && (
        <Dialog title="Leave without saving?" onClose={() => leave.reset()}>
          <p>The changes to {d.name} have not been saved.</p>
          <footer><Button look="danger" onClick={() => leave.proceed()}>Discard the changes</Button><Button look="primary" onClick={() => leave.reset()}>Stay here</Button></footer>
        </Dialog>
      )}
    </div>
  )
}

function Start({ test, d, initial, changed, approved, keep, onClose, onStarted }: { test: boolean; d: Definition; initial: Dict; changed: boolean; approved: boolean; keep: () => Promise<Automation>; onClose: () => void; onStarted: (id: string) => void }) {
  const [values, setValues] = useState(initial)
  const run = useAction(async () => {
    const a = await keep()
    if (!a.plan_approved) await api.post(`/automations/${a.id}/plan/approve`)
    return api.post<ExecutionDetail>(`/automations/${a.id}/run`, { inputs: values, test_mode: test })
  }, { refresh: ['/executions', '/automations', '/overview'], then: (r) => onStarted(r.id) })
  return (
    <Dialog title={test ? 'Test run' : 'Run'} onClose={onClose}>
      <p className="muted">{test ? 'Reading and preparing happen for real. Steps that would change or send something are only recorded.' : 'Consequential steps wait for approval.'}{changed && ' Your changes are saved first.'}{!approved && ' Starting it approves the plan as it is shown in the preview.'}</p>
      <InputFields specs={d.inputs} value={values} onChange={setValues} />
      <footer><Button onClick={onClose}>Cancel</Button><Button look="primary" busy={run.isPending} disabled={!ready(d.inputs, values)} onClick={() => run.mutate()}>{test ? 'Test' : 'Run'}</Button></footer>
    </Dialog>
  )
}

function download(d: Definition) {
  const link = document.createElement('a')
  link.href = URL.createObjectURL(new Blob([JSON.stringify(d, null, 2) + '\n'], { type: 'application/json' }))
  link.download = `${d.name.replace(/[^\p{L}\p{N} _-]/gu, '').trim() || 'workflow'}.json`
  link.click()
  URL.revokeObjectURL(link.href)
}

function OpenFile({ onChoose }: { onChoose: (d: Definition) => void }) {
  const input = useRef<HTMLInputElement>(null)
  const [wrong, setWrong] = useState('')
  const read = async (file?: File) => {
    try {
      onChoose(complete(JSON.parse(await file!.text()) as Partial<Definition>))
    } catch { setWrong('This file does not hold a workflow') }
  }
  return (
    <li><span className="grow"><strong style={{ fontWeight: 580 }}>A workflow file</strong>{wrong && <><br /><span style={{ color: 'var(--critical-ink)' }} role="alert">{wrong}</span></>}</span>
      <input ref={input} type="file" accept=".json,application/json" hidden onChange={(e) => { void read(e.target.files?.[0]); e.target.value = '' }} />
      <Button small icon={<Upload size={14} />} onClick={() => input.current?.click()}>Open a file</Button></li>
  )
}

function Templates({ onClose, onChoose }: { onClose: () => void; onChoose: (d: Definition) => void }) {
  const query = useApi<Template[]>('/workflows/templates', { staleTime: Infinity })
  return (
    <Dialog wide title="Start from" onClose={onClose}>
      <div className="panel"><div className="list">
        <li><span className="grow"><strong style={{ fontWeight: 580 }}>An empty workflow</strong></span><Button small icon={<Plus size={14} />} onClick={onClose}>Start empty</Button></li>
        <OpenFile onChoose={onChoose} />
        <Loaded query={query}>{(all) => all.map((t) => <li key={t.id}><span className="grow"><strong style={{ fontWeight: 580 }}>{t.name}</strong><br /><span className="muted">{t.description}</span></span><Button small onClick={() => onChoose(t.definition)}>Use</Button></li>)}</Loaded>
      </div></div>
    </Dialog>
  )
}

function Versions({ id, current, onClose, onChoose }: { id: string; current: number; onClose: () => void; onChoose: (v: Version) => void }) {
  const query = useApi<Version[]>(`/automations/${id}/versions`)
  return (
    <Dialog title="Versions" onClose={onClose}>
      <p className="muted">Opening an earlier version puts it on the canvas. Saving makes it the newest one; nothing is lost.</p>
      <div className="panel"><Loaded query={query}>{(rows) => rows.length ? <div className="list">{rows.map((v) => <li key={v.version}><strong className="num">{v.version}</strong><span className="grow">{sentence(v.note || 'changed')}<br /><span className="small muted">{when(v.created_at)}, {count(v.definition.nodes.length, 'step')}</span></span>{v.version === current ? <span className="tag">Current</span> : <Button small onClick={() => onChoose(v)}>Open</Button>}</li>)}</div> : <Empty>None yet</Empty>}</Loaded></div>
    </Dialog>
  )
}
