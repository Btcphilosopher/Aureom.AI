import { ChevronRight, Folder, FolderOpen, Paperclip, Trash2, Upload, X } from 'lucide-react'
import { useRef, useState } from 'react'
import { fileName, upload, useApi } from './api'
import { size } from './format'
import type { FileEntry } from './types'
import { Button, ConfirmButton, Dialog, Loaded, useAction, useCan } from './ui'
import { api } from './api'
import { FileLink } from './values'

type Pick = 'file' | 'files' | 'folder'

/** The project's files, to look through or to choose from. */
export function FileBrowser({ pick, project = 'default', chosen, onChoose }: { pick?: Pick; project?: string; chosen?: string[]; onChoose?: (paths: string[]) => void }) {
  const [path, setPath] = useState('files')
  const query = useApi<{ path: string; entries: FileEntry[] }>(`/files?${new URLSearchParams({ path, project_id: project })}`)
  const input = useRef<HTMLInputElement>(null)
  const can = useCan()
  const add = useAction((files: File[]) => upload(files, path.startsWith('files') ? path : '', project), { refresh: ['/files'], done: 'Added' })
  const remove = useAction((p: string) => api.del(`/files?${new URLSearchParams({ path: p, project_id: project })}`), { refresh: ['/files'], done: 'Removed' })
  const parts = path.split('/')
  const toggle = (p: string) => onChoose?.(pick === 'files' ? (chosen?.includes(p) ? chosen.filter((x) => x !== p) : [...(chosen ?? []), p]) : [p])
  return (
    <div onDragOver={(e) => e.preventDefault()} onDrop={(e) => { e.preventDefault(); if (e.dataTransfer.files.length) add.mutate([...e.dataTransfer.files]) }}>
      <div className="row between" style={{ padding: '10px 16px', borderBottom: '1px solid var(--line)' }}>
        <div className="row tight wrap-any" style={{ flexWrap: 'wrap', gap: 2 }}>
          {parts.map((p, i) => (
            <span key={i} className="row tight" style={{ gap: 2 }}>
              {i > 0 && <ChevronRight size={14} color="var(--faint)" />}
              <button className="btn quiet small" onClick={() => setPath(parts.slice(0, i + 1).join('/'))}>{i === 0 ? (p === 'runs' ? 'Results of runs' : 'Files') : p}</button>
            </span>
          ))}
          {parts.length === 1 && <button className="btn quiet small" onClick={() => setPath(path === 'files' ? 'runs' : 'files')}>{path === 'files' ? 'Results of runs' : 'Files'}</button>}
        </div>
        {can('files:write') && path.startsWith('files') && (
          <>
            <input ref={input} type="file" multiple hidden onChange={(e) => { if (e.target.files?.length) add.mutate([...e.target.files]); e.target.value = '' }} />
            <Button small icon={<Upload size={14} />} busy={add.isPending} onClick={() => input.current?.click()}>Add files</Button>
          </>
        )}
      </div>
      <Loaded query={query}>
        {(data) => data.entries.length === 0 ? (
          <div className="empty">This folder is empty. Drop files here to add them.</div>
        ) : (
          <div className="scroll"><table>
            <tbody>
              {data.entries.map((f) => (
                <tr key={f.path}>
                  <td className="wrap-any">
                    <span className="row tight">
                      {pick && (pick === 'folder') === f.folder && (
                        <input type={pick === 'files' ? 'checkbox' : 'radio'} name="file" checked={chosen?.includes(f.path) ?? false} onChange={() => toggle(f.path)} aria-label={`Choose ${f.name}`} />
                      )}
                      {f.folder ? <><Folder size={16} color="var(--accent)" /><button className="btn quiet small" style={{ padding: '0 4px', whiteSpace: 'normal', textAlign: 'left' }} onClick={() => setPath(f.path)}>{f.name}</button></>
                        : pick ? <button className="btn quiet small" style={{ padding: '0 4px', whiteSpace: 'normal', textAlign: 'left' }} disabled={pick === 'folder'} onClick={() => toggle(f.path)}>{f.name}</button>
                        : <FileLink path={f.path} project={project} />}
                    </span>
                  </td>
                  <td className="right num muted">{size(f.size)}</td>
                  <td className="right num muted small">{new Date(f.modified * 1000).toLocaleDateString()}</td>
                  {!pick && can('files:write') && <td className="right">{f.path.startsWith('files/') && <ConfirmButton look="quiet" small icon={<Trash2 size={14} />} aria-label={`Remove ${f.name}`} question={`Remove ${f.name}${f.folder ? ' and everything in it' : ''}?`} onConfirm={() => remove.mutate(f.path)} />}</td>}
                </tr>
              ))}
            </tbody>
          </table></div>
        )}
      </Loaded>
    </div>
  )
}

/** Choose workspace files, or add new ones, for one input. */
export function FileInput({ id, pick, value, onChange, project }: { id?: string; pick: Pick; value: string[]; onChange: (v: string[]) => void; project?: string }) {
  const [open, setOpen] = useState(false)
  const [draft, setDraft] = useState<string[]>([])
  return (
    <div className="chips">
      {value.map((v) => (
        <span key={v} className="chip static" title={v}>{pick === 'folder' ? <FolderOpen size={14} /> : <Paperclip size={14} />}<span>{fileName(v)}</span>
          <button onClick={() => onChange(value.filter((x) => x !== v))} aria-label={`Remove ${fileName(v)}`}><X size={14} /></button></span>
      ))}
      <Button id={id} aria-labelledby={id && `${id}-label ${id}`} small onClick={() => { setDraft(value); setOpen(true) }}>{value.length ? 'Change' : pick === 'folder' ? 'Choose a folder' : pick === 'files' ? 'Choose files' : 'Choose a file'}</Button>
      {open && (
        <Dialog wide title={pick === 'folder' ? 'Choose a folder' : pick === 'files' ? 'Choose files' : 'Choose a file'} onClose={() => setOpen(false)}>
          <div className="panel"><FileBrowser pick={pick} project={project} chosen={draft} onChoose={setDraft} /></div>
          <footer><Button onClick={() => setOpen(false)}>Cancel</Button><Button look="primary" disabled={!draft.length} onClick={() => { onChange(draft); setOpen(false) }}>Use {draft.length > 1 ? `${draft.length} files` : draft.length ? fileName(draft[0]!) : 'selection'}</Button></footer>
        </Dialog>
      )}
    </div>
  )
}
