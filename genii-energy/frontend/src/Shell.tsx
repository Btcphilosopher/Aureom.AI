import { useMutation } from '@tanstack/react-query'
import { ArrowUp, ChevronsUpDown, LogOut, MessageSquareText, PanelLeft, Plug, X } from 'lucide-react'
import { useEffect, useState, type ReactNode } from 'react'
import { NavLink, useLocation } from 'react-router-dom'
import { api, client, ended, useRuns } from './lib/api'
import { words } from './lib/format'
import { GROUPS, SECTIONS } from './nav'
import { Mark } from './pages/SignIn'
import { Chat } from './parts/Chat'
import { ModelMenu } from './parts/ModelMenu'
import { Badge, IconButton } from './parts/ui'
import { useDesk, useMay, useMe } from './state'
import { useTalk } from './talk'

export const MATURITY_TONE: Record<string, 'neutral' | 'info' | 'good'> = { conceptual: 'neutral', preliminary: 'neutral', simulated: 'info', validated: 'good', independently_reviewed: 'good', operationally_approved: 'good', certified: 'good' }

export function Shell({ children, connected }: { children: ReactNode; connected: boolean }) {
  const { dock, setDock, opened } = useDesk()
  const { pathname } = useLocation()
  const [slim, setSlim] = useState(() => window.innerWidth < 1180)
  const me = useMe()
  const out = useMutation({ mutationFn: () => api('/auth/logout', { method: 'POST' }), onSettled: () => { client.clear(); location.assign('/') } })
  useEffect(() => {
    const s = SECTIONS.find((x) => x.path === pathname)
    document.title = s ? `${s.title} · GENII Energy` : 'GENII Energy'
  }, [pathname])
  const docked = dock && pathname !== '/genii'
  return (
    <div className={`shell ${slim ? 'slim' : ''} ${docked ? 'docked' : ''}`}>
      <a className="skip" href="#main">Skip to the content</a>
      <nav className="nav" aria-label="Sections">
        <div className="nav-head"><Mark size={26} />{!slim && <strong>GENII Energy</strong>}<IconButton label={slim ? 'Widen the navigation' : 'Narrow the navigation'} onClick={() => setSlim(!slim)}><PanelLeft size={16} /></IconButton></div>
        <div className="nav-list">
          {GROUPS.map((g) => (
            <section key={g.title}><h2>{g.title}</h2>{g.sections.map((s) => <NavLink key={s.path} to={s.path} end title={slim ? s.title : undefined}><s.icon size={16} /><span>{s.title}</span></NavLink>)}</section>
          ))}
        </div>
        <div className="nav-foot">
          <span className={`link-state ${connected ? 'on' : ''}`} title={connected ? 'This page is updated by the server as things happen' : 'No connection for updates; the page asks from time to time'}><Plug size={13} /><span>{connected ? 'Server connected' : 'Reconnecting'}</span></span>
          <div className="person"><span><b>{me.user.name}</b><small>{words(me.role)}, {me.organisation.name}</small></span><IconButton label="Sign out" onClick={() => out.mutate()}><LogOut size={15} /></IconButton></div>
        </div>
      </nav>
      <div className="stage">
        <header className="top">
          <ModelMenu trigger={<><span className="model-name">{opened?.model.name ?? 'No model open'}</span><ChevronsUpDown size={14} /></>} />
          {opened && <span className="top-tags"><span className="muted">v{opened.version.number}</span><Badge tone={MATURITY_TONE[opened.version.maturity]} title={opened.version.meaning}>{words(opened.version.maturity)}</Badge>{opened.model.synthetic && <Badge tone="warning" title="Generated for demonstration. It represents no real network, plant or company">Synthetic</Badge>}</span>}
          <Command />
          <Work />
          {pathname !== '/genii' && <IconButton label={dock ? 'Close the conversation' : 'Open the conversation'} className={dock ? 'on' : ''} onClick={() => setDock(!dock)}><MessageSquareText size={17} /></IconButton>}
        </header>
        <main id="main" tabIndex={-1}>{children}</main>
      </div>
      {docked && <aside className="dock" aria-label="Conversation"><header><h2>Conversation</h2><span className="grow" /><NavLink to="/genii">Full page</NavLink><IconButton label="Close" onClick={() => setDock(false)}><X size={16} /></IconButton></header><Chat /></aside>}
    </div>
  )
}

/** The instruction line: words are the way in from every page. */
function Command() {
  const { send, busy } = useTalk()
  const { pathname } = useLocation()
  const { dock } = useDesk()
  const may = useMay('converse')
  const [text, setText] = useState('')
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        document.querySelector<HTMLElement>('.command input, .ask textarea')?.focus()
      }
    }
    window.addEventListener('keydown', key)
    return () => window.removeEventListener('keydown', key)
  }, [])
  if (!may || pathname === '/genii' || dock) return <span className="grow" />
  return (
    <form className="command" onSubmit={(e) => { e.preventDefault(); send(text); setText('') }}>
      <input value={text} aria-label="Instruction" placeholder="Tell GENII what to model, change or calculate" onChange={(e) => setText(e.target.value)} />
      <kbd>Ctrl K</kbd>
      <button type="submit" aria-label="Send" disabled={busy || !text.trim()}><ArrowUp size={15} /></button>
    </form>
  )
}

function Work() {
  const runs = useRuns({ limit: 12 })
  const active = (runs.data ?? []).filter((r) => !ended(r.state))
  if (!active.length) return null
  return <span className="work" title={active.map((r) => r.title).join(', ')}><i className="pulse" />{active.length === 1 ? active[0].title : `${active.length} studies`}</span>
}
