import { RefreshCw, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { api, useApi } from '../components/api'
import { sentence, when } from '../components/format'
import { SchemaFields } from '../components/schema'
import type { Connector, ConnectorKind, Dict } from '../components/types'
import { Button, ConfirmButton, Dialog, Empty, Facts, LevelMark, Loaded, Page, Panel, State, TextField, useAction, useCan } from '../components/ui'

export function Integrations() {
  const mine = useApi<Connector[]>('/connectors')
  const kinds = useApi<ConnectorKind[]>('/connectors/kinds', { staleTime: Infinity })
  const [adding, setAdding] = useState<ConnectorKind | null>(null)
  const [about, setAbout] = useState<ConnectorKind | null>(null)
  const can = useCan()
  const admin = can('admin')
  const check = useAction((name: string) => api.post<Connector>(`/connectors/${name}/check`), { refresh: ['/connectors', '/overview'], done: (c) => `${c.name}: ${c.status_detail || c.status}` })
  const remove = useAction((name: string) => api.del(`/connectors/${name}`), { refresh: ['/connectors', '/overview'], done: 'Removed' })
  return (
    <Page title="Integrations" about="Applications your automations may work with. A connection counts as working only after it has answered.">
      <Panel title="Your connections" flush>
        <Loaded query={mine}>{(rows) => rows.length === 0 ? <Empty>No application is connected yet. {admin ? 'Choose one below.' : 'An administrator can add one.'}</Empty> : (
          <div className="list">{rows.map((c) => (
            <li key={c.name} style={{ flexWrap: 'wrap' }}>
              <span className="grow" style={{ minWidth: 220 }}><strong style={{ fontWeight: 580 }}>{c.name}</strong> <span className="muted">{c.title}, {c.category}</span><br /><span className="small muted wrap-any">{c.status_detail}{c.checked_at && `, ${when(c.checked_at)}`}</span></span>
              <State value={c.status} />
              {admin && <><Button small icon={<RefreshCw size={13} />} busy={check.isPending && check.variables === c.name} onClick={() => check.mutate(c.name)}>Check</Button><ConfirmButton small look="quiet" icon={<Trash2 size={14} />} aria-label={`Remove ${c.name}`} question={`Remove the connection ${c.name}? Workflows that use it will stop at that step.`} onConfirm={() => remove.mutate(c.name)} /></>}
            </li>
          ))}</div>
        )}</Loaded>
      </Panel>
      <Panel title="What can be connected" flush>
        <Loaded query={kinds}>{(rows) => (
          <div className="scroll"><table><thead><tr><th>Application</th><th>Signs in with</th><th>How far it has been tested</th><th /></tr></thead>
            <tbody>{rows.map((k) => <tr key={k.kind}><td><button className="btn quiet small" style={{ padding: 0, color: 'var(--accent)', whiteSpace: 'normal', textAlign: 'left' }} onClick={() => setAbout(k)}>{k.title}</button><div className="small muted">{k.category}</div></td><td>{k.auth}</td><td>{k.tested}</td><td className="right">{admin && <Button small onClick={() => setAdding(k)}>Connect</Button>}</td></tr>)}</tbody></table></div>
        )}</Loaded>
      </Panel>
      <p className="muted small" style={{ maxWidth: '80ch' }}>CRM, ERP, accounting, HR, inventory and project systems connect through “REST API” with the operations you describe, or through their database. Systems without an interface can be worked through the browser or desktop engine.</p>
      {admin && <Secrets />}
      {adding && <Connect kind={adding} onClose={() => setAdding(null)} />}
      {about && (
        <Dialog wide title={about.title} onClose={() => setAbout(null)}>
          <Facts rows={[['Signs in with', about.auth], ['Tested', about.tested], ['Rate limit', about.rate_limit], ['Errors', about.error_handling], ['Audit', about.audit]]} />
          {about.operations.length > 0 && <div className="panel scroll"><table><thead><tr><th>Operation</th><th>Level</th></tr></thead><tbody>{about.operations.map((o) => <tr key={o.name}><td>{sentence(o.name)}<div className="small muted">{o.description}</div></td><td><LevelMark level={o.level} /></td></tr>)}</tbody></table></div>}
        </Dialog>
      )}
    </Page>
  )
}

function Connect({ kind, onClose }: { kind: ConnectorKind; onClose: () => void }) {
  const [name, setName] = useState(kind.kind)
  const [config, setConfig] = useState<Dict>({})
  const save = useAction(async () => {
    await api.post('/connectors', { name, kind: kind.kind, config })
    return api.post<Connector>(`/connectors/${name}/check`)
  }, { refresh: ['/connectors', '/overview'], done: (c) => (c.status === 'verified' ? `${c.name} is working` : `${c.name} was saved but does not work yet: ${c.status_detail}`), then: onClose })
  return (
    <Dialog wide title={`Connect ${kind.title}`} onClose={onClose}>
      <TextField label="Name" hint="Workflows refer to the connection by this name" value={name} onChange={setName} />
      <SchemaFields schema={kind.config_schema} value={config} onChange={setConfig} />
      <footer><Button onClick={onClose}>Cancel</Button><Button look="primary" busy={save.isPending} disabled={!name} onClick={() => save.mutate()}>Save and check</Button></footer>
    </Dialog>
  )
}

function Secrets() {
  const query = useApi<{ name: string; created_at: string }[]>('/secrets')
  const [name, setName] = useState('')
  const [value, setValue] = useState('')
  const save = useAction(() => api.post('/secrets', { name, value }), { refresh: ['/secrets'], done: 'Stored, encrypted', then: () => { setName(''); setValue('') } })
  const remove = useAction((n: string) => api.del(`/secrets/${n}`), { refresh: ['/secrets'], done: 'Removed' })
  return (
    <Panel title="Secrets" flush>
      <div style={{ padding: 16 }} className="stack">
        <p className="muted">Passwords and keys are stored encrypted and never shown again. A connection refers to one as <span className="mono">secret://name</span>.</p>
        <form className="row" style={{ alignItems: 'flex-end' }} onSubmit={(e) => { e.preventDefault(); save.mutate() }}>
          <div className="grow"><TextField label="Name" value={name} onChange={setName} pattern="[A-Za-z0-9_.\-]+" required /></div>
          <div className="grow"><TextField label="Value" type="password" autoComplete="off" value={value} onChange={setValue} required /></div>
          <Button type="submit" busy={save.isPending} disabled={!name || !value}>Store</Button>
        </form>
      </div>
      <Loaded query={query}>{(rows) => <div className="list">{rows.map((s) => <li key={s.name}><span className="grow mono">{s.name}</span><span className="muted small">{when(s.created_at)}</span><ConfirmButton small look="quiet" icon={<Trash2 size={14} />} aria-label={`Remove ${s.name}`} question={`Remove the secret ${s.name}? Connections that use it will stop working.`} onConfirm={() => remove.mutate(s.name)} /></li>)}</div>}</Loaded>
    </Panel>
  )
}
