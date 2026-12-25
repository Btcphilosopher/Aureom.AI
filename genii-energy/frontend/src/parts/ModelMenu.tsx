import { useMutation } from '@tanstack/react-query'
import { Archive, Check, Plus, Upload } from 'lucide-react'
import { useRef, useState, type ReactNode } from 'react'
import { api, client } from '../lib/api'
import { ago, words } from '../lib/format'
import type { Opened } from '../lib/types'
import { useCatalogue, useCreateModel, useDesk, useMay, useModels } from '../state'
import { Button, Dialog, Field, IconButton, useComplain, useSay } from './ui'

export function ModelMenu({ trigger }: { trigger: ReactNode }) {
  const [open, setOpen] = useState(false)
  return <><button type="button" className="model-button" onClick={() => setOpen(true)} aria-haspopup="dialog">{trigger}</button>{open && <ModelDialog onClose={() => setOpen(false)} />}</>
}

export function ModelDialog({ onClose }: { onClose: () => void }) {
  const desk = useDesk()
  const models = useModels()
  const may = useMay('edit_model')
  const complain = useComplain()
  const shelve = useMutation({ mutationFn: (id: string) => api(`/models/${id}`, { method: 'PATCH', body: { archived: true } }), onError: complain, onSuccess: () => client.invalidateQueries({ queryKey: ['models'] }) })
  return (
    <Dialog title="Models" onClose={onClose} wide>
      <div className="models">
        <section>
          <h3>Open a model</h3>
          {models.data?.length === 0 && <p className="muted">There is none yet. Start from a reference system, or describe one in words.</p>}
          <ul className="picks">{models.data?.map((m) => (
            <li key={m.id} className={m.id === desk.modelId ? 'on' : ''}>
              <button type="button" onClick={() => { desk.open(m.id); onClose() }}><b>{m.id === desk.modelId && <Check size={14} />}{m.name}</b><span>{m.components} components, version {m.current_version}, {words(m.maturity ?? '').toLowerCase()}{m.synthetic && ', synthetic'} · {ago(m.updated_at)}</span></button>
              {may && <IconButton label={`Archive ${m.name}`} onClick={() => shelve.mutate(m.id)}><Archive size={14} /></IconButton>}
            </li>
          ))}</ul>
        </section>
        {may && <NewModel onDone={onClose} />}
      </div>
    </Dialog>
  )
}

export function NewModel({ onDone }: { onDone?: () => void }) {
  const catalogue = useCatalogue()
  const create = useCreateModel()
  const desk = useDesk()
  const complain = useComplain()
  const say = useSay()
  const [name, setName] = useState('')
  const file = useRef<HTMLInputElement>(null)
  const bring = useMutation({
    mutationFn: (f: File) => { const form = new FormData(); form.set('file', f); return api<Opened>('/models/import', { form }) },
    onError: complain,
    onSuccess: (m) => { void client.invalidateQueries({ queryKey: ['models'] }).then(() => desk.open(m.model.id)); say(`${m.model.name} imported`, 'good'); onDone?.() },
  })
  return (
    <section>
      <h3>Start from a reference system</h3>
      <ul className="picks">{catalogue.data?.templates.map((t) => <li key={t.key}><button type="button" disabled={create.isPending} onClick={() => create.mutate({ template: t.key }, { onSuccess: onDone })}><b>{t.title}</b><span>{t.description}. Synthetic data.</span></button></li>)}</ul>
      <h3>Or from nothing</h3>
      <form className="inline" onSubmit={(e) => { e.preventDefault(); create.mutate({ name: name.trim() || 'New model' }, { onSuccess: onDone }) }}>
        <Field label="Name"><input value={name} maxLength={160} onChange={(e) => setName(e.target.value)} /></Field>
        <Button type="submit" icon={<Plus size={15} />} busy={create.isPending}>Empty model</Button>
      </form>
      <h3>Or from a file</h3>
      <input ref={file} type="file" hidden accept=".json,.m,.txt" onChange={(e) => { const f = e.target.files?.[0]; if (f) bring.mutate(f); e.target.value = '' }} />
      <Button icon={<Upload size={15} />} busy={bring.isPending} onClick={() => file.current?.click()}>Import GENII JSON or a MATPOWER case</Button>
    </section>
  )
}
