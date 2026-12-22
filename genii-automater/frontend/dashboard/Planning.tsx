import { FileUp, FolderOpen, Send, X } from 'lucide-react'
import { useRef, useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { api, fileName, timezone, upload } from '../components/api'
import { duration } from '../components/format'
import { FileBrowser } from '../components/files'
import type { Automation, Dict, ExecutionDetail, Plan } from '../components/types'
import { Button, Dialog, Facts, LevelMark, Loading, Note, Page, Panel, useAction, useCan } from '../components/ui'
import { InputFields, ready } from './inputs'

const EXAMPLES = [
  'Extract every invoice from this folder and produce an Excel summary',
  'Complete these supplier registration forms using the company spreadsheet',
  'Prepare a weekly sales report from these workbooks',
  'Identify emails requiring a response and prepare drafts',
  'Update the CRM with the approved customer information',
  'Create a recurring monthly management report',
]

/** Where work begins: say what should be done and hand over the files it needs. */
export function Instruction({ initial = '', onPlan, busy }: { initial?: string; onPlan: (instruction: string, files: string[]) => void; busy?: boolean }) {
  const [text, setText] = useState(initial)
  const [files, setFiles] = useState<string[]>([])
  const [browsing, setBrowsing] = useState(false)
  const [draft, setDraft] = useState<string[]>([])
  const picker = useRef<HTMLInputElement>(null)
  // Each hand-over gets its own folder, so "this folder" means exactly these files.
  const add = useAction((given: File[]) => upload(given, `added-${new Date().toISOString().slice(0, 19).replace(/[:T]/g, '-')}`), { then: (paths) => setFiles((f) => [...f, ...paths]), refresh: ['/files'] })
  const send = () => { if (text.trim()) onPlan(text.trim(), files) }
  return (
    <div className="stack s">
      <div className="slip" onDragOver={(e) => e.preventDefault()} onDrop={(e) => { e.preventDefault(); if (e.dataTransfer.files.length) add.mutate([...e.dataTransfer.files]) }}>
        <label className="sr" htmlFor="instruction">What should be done?</label>
        <textarea id="instruction" rows={3} value={text} placeholder="What should be done? For example: extract every invoice from this folder and produce an Excel summary" onChange={(e) => setText(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) send() }} />
        {files.length > 0 && <div className="chips" style={{ padding: '4px 16px' }}>{files.map((f) => <span key={f} className="chip static"><span>{fileName(f)}</span><button aria-label={`Remove ${fileName(f)}`} onClick={() => setFiles(files.filter((x) => x !== f))}><X size={14} /></button></span>)}</div>}
        <footer>
          <div className="row">
            <input ref={picker} type="file" multiple hidden onChange={(e) => { if (e.target.files?.length) add.mutate([...e.target.files]); e.target.value = '' }} />
            <Button small icon={<FileUp size={15} />} busy={add.isPending} onClick={() => picker.current?.click()}>Add files</Button>
            <Button small icon={<FolderOpen size={15} />} onClick={() => { setDraft([]); setBrowsing(true) }}>From the workspace</Button>
          </div>
          <Button look="primary" icon={<Send size={15} />} busy={busy} disabled={!text.trim()} onClick={send}>Show the plan</Button>
        </footer>
      </div>
      {!text && <div className="chips" aria-label="Examples">{EXAMPLES.map((e) => <button key={e} className="chip" onClick={() => setText(e)}><span>{e}</span></button>)}</div>}
      {browsing && (
        <Dialog wide title="Choose a folder from the workspace" onClose={() => setBrowsing(false)}>
          <div className="panel"><FileBrowser pick="folder" chosen={draft} onChoose={setDraft} /></div>
          <footer><Button onClick={() => setBrowsing(false)}>Cancel</Button><Button look="primary" disabled={!draft.length} onClick={() => { setFiles((f) => [...f, ...draft]); setBrowsing(false) }}>Use this folder</Button></footer>
        </Dialog>
      )}
    </div>
  )
}

/** Everything a person needs to know before anything runs. */
export function PlanView({ plan }: { plan: Plan }) {
  return (
    <div className="stack">
      <p style={{ fontSize: 16, maxWidth: '68ch' }}>{plan.interpretation}</p>
      {plan.notes.map((n) => <Note key={n}>{n}</Note>)}
      <div className="panel scroll">
        <table>
          <thead><tr><th>Step</th><th>Application</th><th>Level</th><th>Asks you first</th></tr></thead>
          <tbody>
            {plan.actions.map((a, i) => (
              <tr key={`${a.id}${i}`}>
                <td style={a.repeated ? { paddingLeft: 34 } : undefined}>{a.title}{a.repeated && <span className="muted small"> for each item</span>}</td>
                <td>{a.application}</td><td><LevelMark level={a.level} /></td><td>{a.approval ? 'Yes' : <span className="muted">No</span>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <Facts rows={[
        ['Applications', plan.applications.join(', ')],
        ['You will get', plan.outputs.join(', ') || 'nothing besides the record of the run'],
        ['Done when', plan.completion.join('; ')],
        ['Highest level', <LevelMark key="l" level={plan.permission_level} />],
        ['Estimated time', `${duration(plan.estimated_seconds)}, without waiting for people`],
        ['Runs', plan.schedule],
        ['Similar to', plan.similar.join(', ')],
        ['Planned by', plan.planned_by],
      ]} />
    </div>
  )
}

export function NewAutomation() {
  const at = useLocation() as { state?: { instruction?: string; files?: string[]; plan?: Plan } | null }
  const [plan, setPlan] = useState<Plan | null>(at.state?.plan ?? null)
  const [inputs, setInputs] = useState<Dict>(at.state?.plan?.default_inputs ?? {})
  const [test, setTest] = useState(false)
  const go = useNavigate()
  const can = useCan()
  const ask = useAction((v: { instruction: string; files: string[] }) => api.post<Plan>('/plan', { ...v, timezone }), { then: (p) => { setPlan(p); setInputs(p.default_inputs) } })
  const save = useAction(async ({ run }: { run: boolean }) => {
    const p = plan!
    const made = await api.post<Automation>('/automations', { instruction: p.instruction, definition: p.definition, default_inputs: inputs, manual_minutes: p.manual_minutes, timezone })
    if (!run) return { made, ran: null }
    await api.post(`/automations/${made.id}/plan/approve`)
    if (made.schedule || made.trigger) return { made, ran: null }
    return { made, ran: await api.post<ExecutionDetail>(`/automations/${made.id}/run`, { test_mode: test }) }
  }, { refresh: ['/automations', '/executions', '/overview'], then: ({ made, ran }) => go(ran ? `/runs/${ran.id}` : `/automations/${made.id}`) })
  if (!can('automation:edit')) return <Page title="New automation"><Note>Your role can look at automations but not create them.</Note></Page>
  const recurring = plan && (plan.schedule || plan.definition.trigger)
  return (
    <Page title="New automation" about="Say what should be done. You see the plan first, and nothing runs until you approve it.">
      <Instruction key={at.state?.instruction ?? ''} initial={plan?.instruction ?? at.state?.instruction} busy={ask.isPending} onPlan={(instruction, files) => ask.mutate({ instruction, files })} />
      {ask.isPending && <Loading />}
      {ask.error && !ask.isPending && <Note kind="warning">{ask.error.message}</Note>}
      {plan && !ask.isPending && !ask.error && (
        <div className="columns">
          <Panel title={plan.definition.name}><PlanView plan={plan} /></Panel>
          <div className="stack">
            <Panel title="What it works with">
              <InputFields specs={plan.definition.inputs} value={inputs} onChange={setInputs} />
              {!plan.definition.inputs.length && <p className="muted">It needs nothing from you.</p>}
            </Panel>
            <Panel title="Your decision">
              <div className="stack">
                {!recurring && <label className="check"><input type="checkbox" checked={test} onChange={(e) => setTest(e.target.checked)} /><span>Test run: nothing outside its output folder is changed</span></label>}
                <Button look="primary" busy={save.isPending} disabled={!recurring && !ready(plan.definition.inputs, inputs)} onClick={() => save.mutate({ run: true })}>{recurring ? 'Approve and switch on' : 'Approve and run'}</Button>
                <Button disabled={save.isPending} onClick={() => go('/builder', { state: { definition: plan.definition, inputs, instruction: plan.instruction } })}>Edit in the workflow builder</Button>
                <Button disabled={save.isPending} onClick={() => save.mutate({ run: false })}>Save for later</Button>
                <Button look="danger" disabled={save.isPending} onClick={() => setPlan(null)}>Reject</Button>
                <p className="muted small">Approving the plan does not approve its consequential steps. Each of those waits in the approval queue with its exact content.</p>
              </div>
            </Panel>
          </div>
        </div>
      )}
    </Page>
  )
}
