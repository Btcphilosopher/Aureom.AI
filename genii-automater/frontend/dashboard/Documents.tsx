import { useState } from 'react'
import { Link } from 'react-router-dom'
import { api, useApi } from '../components/api'
import { FileBrowser, FileInput } from '../components/files'
import { count, percent, sentence, when } from '../components/format'
import type { Check, Dict, DocumentRow } from '../components/types'
import { Button, Dialog, Empty, Facts, Field, Loaded, Loading, Note, Page, Panel, State, Tabs, useAction, useCan } from '../components/ui'
import { Value } from '../components/values'
import { Starters } from './starters'

interface Source { document: string; page: number | null; sheet: string | null; cell: string | null; excerpt: string | null; method: string }
interface Found { value: unknown; confidence: number; source: Source | null; note: string | null }
interface Invoice extends Dict { fields: Record<string, Found>; line_items: Dict[]; issues?: { message: string; severity: string }[]; confidence: number }
interface Read {
  text: string; tables: { sheet: string | null; page: number | null; rows: unknown[][] }[]; pages: number; type: string; type_confidence: number; method: string
  summary: string; warnings: string[]; checks: Check[]; invoice?: Invoice | null; entities?: Dict
}

const place = (s: Source | null) => s && [s.page && `page ${s.page}`, s.sheet, s.cell].filter(Boolean).join(', ')

export function Documents() {
  const [tab, setTab] = useState<'read' | 'done' | 'files'>('read')
  const [kind, setKind] = useState('')
  const [open, setOpen] = useState<DocumentRow | null>(null)
  const rows = useApi<DocumentRow[]>(`/documents${kind ? `?kind=${kind}` : ''}`)
  return (
    <Page title="Documents" about="Reads PDF, Word, Excel, PowerPoint, text and scanned pages. Every value it finds keeps its place in the document.">
      <Tabs value={tab} onChange={setTab} options={[['read', 'Read a document'], ['done', 'Processed'], ['files', 'Files']]} />
      {tab === 'read' && <><Reader /><Starters title="For many documents at once" ids={['invoice_processing', 'read_documents', 'compare_files']} /></>}
      {tab === 'files' && <Panel flush><FileBrowser /></Panel>}
      {tab === 'done' && (
        <Panel flush title={<select className="input" style={{ width: 'auto' }} aria-label="Kind" value={kind} onChange={(e) => setKind(e.target.value)}><option value="">All kinds</option><option value="document">Documents</option><option value="form">Forms</option></select>}>
          <Loaded query={rows}>{(list) => list.length === 0 ? <Empty>Nothing has been processed yet.</Empty> : (
            <div className="scroll"><table><thead><tr><th>Document</th><th>Type</th><th className="right">Confidence</th><th>State</th><th>Read</th></tr></thead>
              <tbody>{list.map((d) => <tr key={d.id} className="link" onClick={() => setOpen(d)}><td className="wrap-any"><button className="btn quiet small" style={{ padding: 0, whiteSpace: 'normal', textAlign: 'left' }}>{d.name.split('/').pop()}</button></td><td>{sentence(d.type)}</td><td className="right num">{percent(d.confidence)}</td><td>{sentence(d.status)}</td><td className="num">{when(d.at)}</td></tr>)}</tbody></table></div>
          )}</Loaded>
        </Panel>
      )}
      {open && <Dialog wide title={open.name.split('/').pop()} onClose={() => setOpen(null)}><Facts rows={[['Type', sentence(open.type)], ['Confidence', percent(open.confidence)], ['Read', when(open.at)], ['Run', open.execution_id?.startsWith('exe_') && <Link to={`/runs/${open.execution_id}`}>Open</Link>]]} /><Value value={open.data} /></Dialog>}
    </Page>
  )
}

function Reader() {
  const [file, setFile] = useState<string[]>([])
  const [wanted, setWanted] = useState('')
  const can = useCan()
  const names = wanted.split('\n').map((x) => x.trim()).filter(Boolean)
  const read = useAction(() => api.post<Read>('/documents/extract', { file: file[0] }), { refresh: ['/documents'] })
  const find = useAction(() => api.post<{ values: Dict; fields: Record<string, Found>; missing: string[] }>('/documents/extract', { file: file[0], fields: names.map((n) => ({ name: n.toLowerCase().replace(/\W+/g, '_'), labels: [n] })) }))
  const r = read.data
  const busy = read.isPending || find.isPending
  if (!can('documents:process')) return null
  return (
    <>
      <Panel>
        <div className="columns even">
          <Field label="Document">{(id) => <FileInput id={id} pick="file" value={file} onChange={(v) => { setFile(v); read.reset(); find.reset() }} />}</Field>
          <Field label={<>Look for these values <span className="muted" style={{ fontWeight: 400 }}>(optional)</span></>} hint="One on each line, such as Contract number">{(id) => <textarea id={id} className="input" rows={2} value={wanted} onChange={(e) => setWanted(e.target.value)} />}</Field>
        </div>
        <div style={{ marginTop: 16 }}><Button look="primary" busy={busy} disabled={!file.length} onClick={() => { read.mutate(); if (names.length) find.mutate(); else find.reset() }}>Read it</Button></div>
      </Panel>
      {busy && <Loading />}
      {read.error && <Note kind="critical">{read.error.message}</Note>}
      {find.data && <Panel title="Values you asked for" flush><Values fields={find.data.fields} />{find.data.missing.length > 0 && <div style={{ padding: 16 }}><Note kind="warning">Not found, and not guessed: {find.data.missing.map(sentence).join(', ')}</Note></div>}</Panel>}
      {r && !busy && (
        <>
          {r.invoice ? <InvoiceView invoice={r.invoice} /> : null}
          <Panel title="What it is">
            <div className="stack">
              {r.warnings.map((w) => <Note key={w} kind="warning">{sentence(w)}</Note>)}
              <Facts rows={[['Type', `${r.type === 'unknown' ? 'Not recognised' : sentence(r.type)} (${percent(r.type_confidence)} sure)`], ['Length', count(r.pages, 'page')], ['Read from', { text: 'Its text', ocr: 'A scan, by text recognition', mixed: 'Text and scanned pages' }[r.method] ?? sentence(r.method)], ['Summary', r.summary]]} />
              {r.tables.map((t, i) => <details key={i} open={r.tables.length === 1}><summary>Table {i + 1}{t.sheet ? `, ${t.sheet}` : t.page ? `, page ${t.page}` : ''}</summary><div className="scroll panel" style={{ marginTop: 8 }}><table><tbody>{t.rows.slice(0, 100).map((row, n) => <tr key={n}>{row.map((c, m) => <td key={m}>{c == null ? '' : String(c)}</td>)}</tr>)}</tbody></table>{t.rows.length > 100 && <p className="small muted" style={{ padding: 10 }}>The first 100 of {t.rows.length} rows</p>}</div></details>)}
              {r.text && <details><summary>Text</summary><div className="paper pre wrap-any" style={{ marginTop: 8, maxHeight: 420, overflow: 'auto' }}>{r.text}</div></details>}
            </div>
          </Panel>
        </>
      )}
    </>
  )
}

const Values = ({ fields }: { fields: Record<string, Found> }) => (
  <div className="scroll"><table><thead><tr><th>Value</th><th>Found</th><th>Where</th><th className="right">Confidence</th></tr></thead>
    <tbody>{Object.entries(fields).map(([k, f]) => <tr key={k} className={f.confidence < 0.55 ? 'flag' : ''}><td>{sentence(k)}</td><td className="wrap-any" style={{ fontWeight: 560 }}>{f.value == null ? '' : String(f.value)}</td><td className="small wrap-any">{place(f.source)}{f.source?.excerpt && <div className="muted">“{f.source.excerpt}”</div>}</td><td className="right num">{percent(f.confidence)}</td></tr>)}</tbody></table></div>
)

function InvoiceView({ invoice }: { invoice: Invoice }) {
  return (
    <Panel title={`Invoice ${invoice.invoice_number ?? ''} from ${invoice.supplier ?? 'an unknown supplier'}`} flush>
      {invoice.issues?.length ? <div className="stack s" style={{ padding: 16 }}>{invoice.issues.map((i) => <Note key={i.message} kind={i.severity === 'error' ? 'critical' : 'warning'}>{sentence(i.message)}</Note>)}</div> : <div style={{ padding: 16 }}><State value="verified" /> <span className="muted">The arithmetic adds up.</span></div>}
      <Values fields={invoice.fields} />
      {invoice.line_items.length > 0 && <><h3 style={{ padding: '14px 16px 6px' }}>Lines</h3><Value value={invoice.line_items} /></>}
    </Panel>
  )
}
