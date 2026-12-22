import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { api, fileName, isFile, timezone, useApi } from '../components/api'
import { FileInput } from '../components/files'
import { count, percent, sentence, when } from '../components/format'
import type { Dict, DocumentRow, Plan, Review } from '../components/types'
import { Button, Empty, Field, Loaded, Loading, Note, Page, Panel, State, Tabs, TextField, useAction, useCan } from '../components/ui'
import { FileLink, Pictures, ReviewTable } from '../components/values'

interface FormField { name: string; label: string; type: string; required: boolean; options: { value: string; label: string }[]; section: string; help: string; attestation: boolean; condition: unknown; pattern: string | null }
interface Analysis { form: { form_name: string; source: string; source_type: string; pages: number; notes: string[]; fields: FormField[] }; fields: number; required: number }
interface Filled {
  file: string | null; ready: boolean; subject: string; review: Review[]; previews: string[]; fields: number; completed: number; confidence: number
  issues: { field: string; severity: string; code: string; message: string }[]; attestations: { field: string; wording: string }[]; mismatches: { field: string; expected: unknown; found: unknown }[]
}

export function Forms() {
  const [kind, setKind] = useState<'file' | 'web'>('file')
  const can = useCan()
  const drafts = useApi<DocumentRow[]>('/documents?kind=form')
  return (
    <Page title="Form Engine" about="Reads a form, fills it from the sources you approve and checks every value. It never submits a form and never makes up a value.">
      <Tabs value={kind} onChange={setKind} options={[['file', 'PDF, Word or Excel form'], ['web', 'Web form']]} />
      {!can('forms:prepare') ? <Note>Your role can look at completed forms but not prepare new ones.</Note> : kind === 'file' ? <FileForm /> : <WebForm />}
      <Panel title="Forms prepared so far" flush>
        <Loaded query={drafts}>{(rows) => rows.length === 0 ? <Empty>Completed drafts appear here.</Empty> : (
          <div className="scroll"><table><thead><tr><th>Form</th><th className="right">Confidence</th><th>State</th><th>Prepared</th></tr></thead>
            <tbody>{rows.map((r) => <tr key={r.id}><td className="wrap-any">{isFile(r.name) ? <FileLink path={r.name} /> : <>{String(r.data?.form ?? r.name)}{r.data?.subject ? ` for ${r.data.subject}` : ''}<div className="small muted mono">{String(r.data?.website ?? '')}</div></>}</td><td className="right num">{percent(r.confidence)}</td><td>{sentence(r.status)}</td><td className="num">{r.execution_id?.startsWith('exe_') ? <Link to={`/runs/${r.execution_id}`}>{when(r.at)}</Link> : when(r.at)}</td></tr>)}</tbody></table></div>
        )}</Loaded>
      </Panel>
    </Page>
  )
}

function Structure({ found }: { found: Analysis }) {
  return (
    <Panel title={found.form.form_name || fileName(found.form.source)} flush actions={<span className="muted small">{count(found.fields, 'field')}, {found.required} required, {count(found.form.pages, 'page')}</span>}>
      {found.form.notes.length > 0 && <div style={{ padding: 16 }} className="stack s">{found.form.notes.map((n) => <Note key={n}>{n}</Note>)}</div>}
      <div className="scroll"><table>
        <thead><tr><th>Field</th><th>Type</th><th>Required</th><th>Rules and choices</th></tr></thead>
        <tbody>{found.form.fields.map((f) => <tr key={f.name}><td>{f.label}{f.section && <div className="small muted">{f.section}</div>}</td><td>{sentence(f.type)}</td><td>{f.required ? 'Yes' : ''}</td><td className="small wrap-any">{f.attestation ? 'Declaration. Only a person can give it.' : f.options.length ? f.options.map((o) => o.label).join(', ') : f.help || (f.pattern && <span className="mono">{f.pattern}</span>)}{Boolean(f.condition) && <div className="muted">Only when another answer calls for it</div>}</td></tr>)}</tbody>
      </table></div>
    </Panel>
  )
}

function FileForm() {
  const [form, setForm] = useState<string[]>([])
  const [sources, setSources] = useState<string[]>([])
  const [answers, setAnswers] = useState<Dict>({})
  const go = useNavigate()
  const analyse = useAction(() => api.post<Analysis>('/forms/analyse', { file: form[0] }))
  const fill = useAction(() => api.post<Filled>('/forms/populate', { form: form[0], sources, answers }), { refresh: ['/documents', '/files'] })
  const found = analyse.data
  const done = fill.data
  const open = done?.issues.filter((i) => i.severity === 'error') ?? []
  const field = (name: string) => found?.form.fields.find((f) => f.name === name)
  return (
    <div className="stack">
      <Panel>
        <div className="columns even">
          <Field label="Blank form" hint="The original is never changed">{(id) => <FileInput id={id} pick="file" value={form} onChange={(v) => { setForm(v); setAnswers({}); analyse.reset(); fill.reset() }} />}</Field>
          <Field label="Approved sources" hint="Company records, spreadsheets or documents the values may come from">{(id) => <FileInput id={id} pick="files" value={sources} onChange={setSources} />}</Field>
        </div>
        <div className="row" style={{ marginTop: 16 }}>
          <Button look="primary" busy={fill.isPending} disabled={!form.length || !sources.length} onClick={() => { analyse.mutate(); fill.mutate() }}>Prepare the form</Button>
          <Button busy={analyse.isPending} disabled={!form.length} onClick={() => { fill.reset(); analyse.mutate() }}>Only show its fields</Button>
          <Button look="quiet" disabled={!form.length} onClick={() => go('/new', { state: { instruction: 'Complete these forms using the company spreadsheet', files: [...form, ...sources] } })}>Make this an automation</Button>
        </div>
      </Panel>
      {fill.isPending && <Loading />}
      {fill.error && <Note kind="critical">{fill.error.message}</Note>}
      {done && !fill.isPending && (
        <>
          <Note kind={done.ready ? 'good' : 'warning'}>{done.completed} of {done.fields} fields completed{done.subject && ` for ${done.subject}`}. {done.ready ? 'Everything required is there. A person still has to check, sign and send it.' : `${count(open.length, 'thing')} to settle before the form is complete.`}</Note>
          {done.mismatches.length > 0 && <Note kind="critical">These values did not read back from the finished file as they were written: {done.mismatches.map((m) => m.field).join(', ')}</Note>}
          {open.length > 0 && (
            <Panel title="Your answers are needed" attention>
              <div className="form">
                {[...new Set(open.map((i) => i.field))].map((name) => {
                  const f = field(name)
                  const issue = open.find((i) => i.field === name)!
                  return f?.options.length ? (
                    <Field key={name} label={f.label} hint={sentence(issue.message)}>{(id) => <select id={id} className="input" value={String(answers[name] ?? '')} onChange={(e) => setAnswers({ ...answers, [name]: e.target.value })}><option value="">Choose</option>{f.options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}</select>}</Field>
                  ) : <TextField key={name} label={f?.label ?? sentence(name)} hint={sentence(issue.message)} value={String(answers[name] ?? '')} onChange={(v) => setAnswers({ ...answers, [name]: v })} />
                })}
                <div><Button look="primary" disabled={!Object.values(answers).some(Boolean)} onClick={() => fill.mutate()}>Add to the form</Button></div>
              </div>
            </Panel>
          )}
          <Panel title="Every value and its source" flush actions={done.file && <FileLink path={done.file} />}><ReviewTable rows={done.review} /></Panel>
          {done.attestations.length > 0 && <Panel title="Left for a person to declare"><ul className="stack s">{done.attestations.map((a) => <li key={a.field}><State value="attestation" bare /> {a.wording}</li>)}</ul></Panel>}
          {done.previews.length > 0 && <Panel title="Preview"><Pictures paths={done.previews} /></Panel>}
        </>
      )}
      {found && !done && !fill.isPending && <Structure found={found} />}
    </div>
  )
}

function WebForm() {
  const [url, setUrl] = useState('')
  const [profile, setProfile] = useState('')
  const [sources, setSources] = useState<string[]>([])
  const go = useNavigate()
  const profiles = useApi<{ name: string }[]>('/browser/profiles')
  const analyse = useAction(() => api.post<Analysis>('/forms/analyse', { url, profile: profile || null }))
  const plan = useAction(() => api.post<Plan>('/plan', { instruction: `Complete the form at ${url} using ${sources.map(fileName).join(', ')}`, files: sources, timezone }), { then: (p) => go('/new', { state: { plan: p } }) })
  return (
    <div className="stack">
      <Panel>
        <div className="columns even">
          <div className="form">
            <TextField label="Address of the form" type="url" placeholder="https://" value={url} onChange={setUrl} />
            <Field label="Browser profile" hint="Needed when the form is behind a sign-in">{(id) => <select id={id} className="input" value={profile} onChange={(e) => setProfile(e.target.value)}><option value="">None</option>{profiles.data?.map((p) => <option key={p.name} value={p.name}>{p.name}</option>)}</select>}</Field>
          </div>
          <Field label="Approved sources" hint="Company records, spreadsheets or documents the values may come from">{(id) => <FileInput id={id} pick="files" value={sources} onChange={setSources} />}</Field>
        </div>
        <div className="row" style={{ marginTop: 16 }}>
          <Button look="primary" busy={plan.isPending} disabled={!url || !sources.length} onClick={() => plan.mutate()}>Plan the completion</Button>
          <Button busy={analyse.isPending} disabled={!url} onClick={() => analyse.mutate()}>Only show its fields</Button>
        </div>
      </Panel>
      {analyse.isPending && <Loading />}
      {analyse.error && <Note kind="critical">{analyse.error.message}</Note>}
      {analyse.data && <Structure found={analyse.data} />}
    </div>
  )
}
