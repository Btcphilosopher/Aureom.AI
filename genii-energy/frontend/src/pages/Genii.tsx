import { useMutation } from '@tanstack/react-query'
import { MessageSquarePlus, Trash2 } from 'lucide-react'
import { api, client } from '../lib/api'
import { KINDS } from '../lib/assets'
import { ago, num } from '../lib/format'
import { Chat } from '../parts/Chat'
import { Button, IconButton, Panel, useComplain } from '../parts/ui'
import { useDesk, useMay } from '../state'
import { useConversations } from '../talk'

export function GeniiPage() {
  const { conversation, setConversation, opened, open } = useDesk()
  const list = useConversations()
  const complain = useComplain()
  const may = useMay('converse')
  const drop = useMutation({ mutationFn: (id: string) => api(`/conversations/${id}`, { method: 'DELETE' }), onError: complain, onSuccess: (_, id) => { if (id === conversation) setConversation(null); void client.invalidateQueries({ queryKey: ['conversations'] }) } })
  const counts = opened ? Object.entries(Object.groupBy(Object.values(opened.version.document.components), (c) => c.kind)).map(([k, v]) => [k, v!.length] as const) : []
  return (
    <div className="genii">
      <aside className="talks">
        <h1>GENII NLP</h1>
        {may && <Button icon={<MessageSquarePlus size={15} />} onClick={() => setConversation(null)}>New conversation</Button>}
        <ul className="picks">{list.data?.map((c) => <li key={c.id} className={c.id === conversation ? 'on' : ''}><button type="button" onClick={() => { setConversation(c.id); if (c.model_id) open(c.model_id) }}><b>{c.title}</b><span>{ago(c.updated_at)}</span></button><IconButton label={`Delete ${c.title}`} onClick={() => drop.mutate(c.id)}><Trash2 size={13} /></IconButton></li>)}</ul>
      </aside>
      <Chat wide />
      <aside className="about-model">
        {opened ? <>
          <Panel title={opened.model.name}>
            <p className="muted">Version {opened.version.number}: {opened.version.summary}</p>
            <dl className="pairs">{Object.entries(opened.capacities).map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{num(v)} MW</dd></div>)}</dl>
          </Panel>
          {counts.length > 0 && <Panel title="Components"><dl className="pairs">{counts.map(([k, n]) => <div key={k}><dt>{KINDS[k] ?? k}</dt><dd>{n}</dd></div>)}</dl></Panel>}
          {opened.validation.length > 0 && <Panel title="Findings of the model check"><ul className="plain-list">{opened.validation.slice(0, 8).map((v) => <li key={v.message} className={v.level}>{v.message}</li>)}</ul></Panel>}
          {opened.review.length > 0 && <Panel title="Remarks of the agents"><ul className="plain-list">{opened.review.slice(0, 6).map((v) => <li key={v.text}>{v.text}</li>)}</ul></Panel>}
        </> : <Panel title="No model open"><p className="muted">The first instruction that builds something creates one.</p></Panel>}
      </aside>
    </div>
  )
}
