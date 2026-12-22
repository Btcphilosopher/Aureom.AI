import { Square, Trash2 } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api, useApi } from '../components/api'
import { Button, ConfirmButton, Dialog, Empty, Field, Loaded, Page, Panel, TextField, useAction, useCan } from '../components/ui'
import { Blocks } from './starters'

interface Profile { name: string; allowed_domains: string[]; persist_session: boolean; signed_in_state: boolean }
interface Session { execution_id: string; url: string; profile?: string | null; allowed_domains?: string[]; downloads?: string[] }

function View({ session }: { session: Session }) {
  const [n, tick] = useState(0)
  useEffect(() => { const t = setInterval(() => tick((x) => x + 1), 2000); return () => clearInterval(t) }, [])
  const stop = useAction(() => api.post(`/browser/sessions/${session.execution_id}/terminate`), { refresh: ['/browser/sessions', '/executions'], done: 'The browser was closed' })
  return (
    <Panel title={<Link to={`/runs/${session.execution_id}`}>Open the run</Link>} actions={<ConfirmButton look="danger" small icon={<Square size={13} />} question="Close this browser? The run stops at its current step." onConfirm={() => stop.mutate()}>Terminate</ConfirmButton>}>
      <p className="mono small wrap-any" style={{ marginBottom: 10 }}>{session.url}</p>
      <img src={`/api/v1/executions/${session.execution_id}/view?n=${n}`} alt="What this browser shows now" style={{ width: '100%', display: 'block', border: '1px solid var(--line)' }} />
    </Panel>
  )
}

export function BrowserAutomation() {
  const sessions = useApi<Session[]>('/browser/sessions', { refetchInterval: 4000 })
  const profiles = useApi<Profile[]>('/browser/profiles')
  const [adding, setAdding] = useState(false)
  const can = useCan()
  const remove = useAction((name: string) => api.del(`/browser/profiles/${encodeURIComponent(name)}`), { refresh: ['/browser/profiles'], done: 'Removed, together with its saved sign-in' })
  return (
    <Page title="Browser Automation" about="Every run gets its own browser that can only open the domains it was given. It stops for you at sign-in codes and CAPTCHAs.">
      <Loaded query={sessions}>{(rows) => rows.length === 0 ? <Panel title="Open now"><Empty>No automation has a browser open.</Empty></Panel> : <div className="columns even">{rows.map((s) => <View key={s.execution_id} session={s} />)}</div>}</Loaded>
      <Panel title="Profiles" flush actions={can('browser:use') && <Button small onClick={() => setAdding(true)}>Add a profile</Button>}>
        <Loaded query={profiles}>{(rows) => rows.length === 0 ? <Empty>A profile names the domains a browser may open and can keep a sign-in between runs. Add one for each system your automations sign in to.</Empty> : (
          <div className="scroll"><table><thead><tr><th>Profile</th><th>May open</th><th>Sign-in</th><th /></tr></thead><tbody>{rows.map((p) => (
            <tr key={p.name}><td style={{ fontWeight: 560 }}>{p.name}</td><td className="mono small wrap-any">{p.allowed_domains.join(', ')}</td><td>{!p.persist_session ? 'Not kept' : p.signed_in_state ? 'Kept, encrypted' : 'Kept once you have signed in'}</td>
              <td className="right">{can('browser:use') && <ConfirmButton look="quiet" small icon={<Trash2 size={14} />} aria-label={`Remove ${p.name}`} question={`Remove the profile ${p.name} and its saved sign-in?`} onConfirm={() => remove.mutate(p.name)} />}</td></tr>
          ))}</tbody></table></div>
        )}</Loaded>
      </Panel>
      <Panel title="Signing in yourself"><p style={{ maxWidth: '75ch' }}>To give a profile your own sign-in, including a code from your phone, run this on a computer with a screen. A browser opens, you sign in, and the profile keeps the session.</p><pre className="paper mono wrap-any" style={{ marginTop: 10, whiteSpace: 'pre-wrap' }}>genii-automater browser signin PROFILE https://address-of-the-system</pre></Panel>
      <Blocks categories={['Browser']} />
      {adding && <Add onClose={() => setAdding(false)} />}
    </Page>
  )
}

function Add({ onClose }: { onClose: () => void }) {
  const [name, setName] = useState('')
  const [domains, setDomains] = useState('')
  const [keep, setKeep] = useState(false)
  const list = domains.split(/[\s,]+/).filter(Boolean)
  const add = useAction(() => api.post('/browser/profiles', { name, allowed_domains: list, persist_session: keep }), { refresh: ['/browser/profiles'], done: 'Added', then: onClose })
  return (
    <Dialog title="Add a browser profile" onClose={onClose}>
      <TextField label="Name" value={name} onChange={setName} autoFocus placeholder="supplier-portal" />
      <Field label="Domains it may open" hint="One on each line. Everything else is refused, including links the pages try to follow.">{(id) => <textarea id={id} className="input code" rows={3} value={domains} onChange={(e) => setDomains(e.target.value)} placeholder="portal.example.com" />}</Field>
      <label className="check"><input type="checkbox" checked={keep} onChange={(e) => setKeep(e.target.checked)} /><span>Keep the sign-in between runs, encrypted</span></label>
      <footer><Button onClick={onClose}>Cancel</Button><Button look="primary" busy={add.isPending} disabled={!name || !list.length} onClick={() => add.mutate()}>Add</Button></footer>
    </Dialog>
  )
}
