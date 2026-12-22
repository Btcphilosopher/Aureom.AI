import { Download, FileText } from 'lucide-react'
import { fileName, fileUrl, isFile, isPicture } from './api'
import { percent, sentence } from './format'
import type { Dict, Review } from './types'
import { State } from './ui'

const blank = (v: unknown) => v === null || v === undefined || v === '' || (Array.isArray(v) && !v.length) || (typeof v === 'object' && !Object.keys(v as object).length)
const plain = (v: unknown) => typeof v !== 'object' || v === null
const text = (v: unknown) => (v === true ? 'Yes' : v === false ? 'No' : String(v))

export function FileLink({ path, project = 'default' }: { path: string; project?: string }) {
  const viewable = isPicture(path) || path.endsWith('.pdf')
  return (
    <span className="chip static" title={path}>
      <FileText size={14} style={{ flex: 'none' }} />
      <span>{viewable ? <a href={fileUrl(path, true, project)} target="_blank" rel="noreferrer">{fileName(path)}</a> : fileName(path)}</span>
      <a href={fileUrl(path, false, project)} download aria-label={`Download ${fileName(path)}`}><Download size={14} style={{ display: 'block' }} /></a>
    </span>
  )
}

export const Pictures = ({ paths, project }: { paths: string[]; project?: string }) => (
  <div className="pictures">
    {paths.map((p) => <a key={p} href={fileUrl(p, true, project)} target="_blank" rel="noreferrer"><img src={fileUrl(p, true, project)} alt={fileName(p)} loading="lazy" /></a>)}
  </div>
)

const isReview = (v: unknown): v is Review[] =>
  Array.isArray(v) && v.length > 0 && v.every((x) => x && typeof x === 'object' && 'label' in x && 'status' in x && 'source' in x)

/** Every value of a form with its source, so that a person can check it without opening anything else. */
export function ReviewTable({ rows }: { rows: Review[] }) {
  const several = rows.some((r) => r.record)
  return (
    <div className="scroll">
      <table>
        <thead><tr>{several && <th>Record</th>}<th>Field</th><th>Value</th><th>Source</th><th className="right">Confidence</th><th>State</th></tr></thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i} className={['review', 'missing', 'conflict'].includes(r.status) ? 'flag' : ''}>
              {several && <td className="wrap-any">{r.record}</td>}
              <td>{r.label}{r.required && !blank(r.value) ? '' : r.required ? <span className="muted"> (required)</span> : ''}</td>
              <td className="wrap-any">{blank(r.value) ? <span className="muted">empty</span> : <strong style={{ fontWeight: 560 }}>{plain(r.value) ? text(r.value) : <Value value={r.value} />}</strong>}</td>
              <td className="wrap-any small">{r.source ? <span className="mono">{r.source}</span> : <span className="muted">{r.reason}</span>}</td>
              <td className="right num">{r.source ? percent(r.confidence) : ''}</td>
              <td title={r.reason}><State value={r.status} /></td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

/** A readable form of any value a run produces or shows. Everything is shown; nothing is cut without saying so. */
export function Value({ value, project }: { value: unknown; project?: string }) {
  if (blank(value)) return <span className="muted">none</span>
  if (isFile(value)) return <FileLink path={value} project={project} />
  if (plain(value)) return <span className="pre">{text(value)}</span>
  if (Array.isArray(value)) {
    if (value.every(isFile)) {
      const pictures = value.filter(isPicture)
      const others = value.filter((v) => !isPicture(v))
      return <div className="stack s">{others.length > 0 && <div className="chips">{others.map((v) => <FileLink key={v} path={v} project={project} />)}</div>}{pictures.length > 0 && <Pictures paths={pictures} project={project} />}</div>
    }
    if (isReview(value)) return <ReviewTable rows={value} />
    if (value.every(plain)) return <span className="wrap-any">{value.map(text).join(', ')}</span>
    const rows = value.filter((v): v is Dict => typeof v === 'object' && v !== null && !Array.isArray(v))
    if (rows.length === value.length) {
      const columns = [...new Set(rows.flatMap((r) => Object.keys(r)))].filter((c) => rows.some((r) => !blank(r[c])))
      const wide = columns.length > (rows.every((r) => Object.values(r).every((v) => plain(v) && text(v).length <= 40)) ? 14 : 7) || rows.some((r) => columns.some((c) => !blank(r[c]) && (!plain(r[c]) || text(r[c]).length > 160)))
      if (!wide) {
        return (
          <div className="scroll"><table className={columns.length > 7 ? 'dense' : ''}>
            <thead><tr>{columns.map((c) => <th key={c} className={rows.every((r) => blank(r[c]) || typeof r[c] === 'number') ? 'right' : ''}>{sentence(c)}</th>)}</tr></thead>
            <tbody>{rows.slice(0, 200).map((r, i) => <tr key={i}>{columns.map((c) => <td key={c} className={typeof r[c] === 'number' ? 'right num nowrap' : columns.length > 7 ? (text(r[c]).includes(' ') ? 'words' : 'nowrap') : 'wrap-any'}>{blank(r[c]) ? '' : <Value value={r[c]} project={project} />}</td>)}</tr>)}</tbody>
          </table>{rows.length > 200 && <p className="muted small" style={{ padding: 10 }}>The first 200 of {rows.length} rows</p>}</div>
        )
      }
    }
    return <div className="stack s">{value.slice(0, 50).map((v, i) => <div key={i} className="paper"><Value value={v} project={project} /></div>)}{value.length > 50 && <p className="muted small">The first 50 of {value.length}</p>}</div>
  }
  const entries = Object.entries(value as Dict).filter(([, v]) => !blank(v))
  return (
    <dl className="facts">
      {entries.map(([k, v]) => [<dt key={`k${k}`}>{sentence(k)}</dt>, <dd key={k}><Value value={v} project={project} /></dd>])}
    </dl>
  )
}
