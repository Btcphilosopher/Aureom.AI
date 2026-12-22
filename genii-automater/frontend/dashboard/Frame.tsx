import {
  Bell, Bot, BrainCircuit, Cable, ClipboardList, FileSearch, FileSpreadsheet, Gauge, Globe, History, LogOut, Menu, Monitor, Moon, Plus, Settings, Sun, Waypoints, Workflow, Stamp,
} from 'lucide-react'
import { useEffect, useRef, useState, type ReactElement, type ReactNode } from 'react'
import { Link, NavLink, useLocation, useNavigate } from 'react-router-dom'
import { api, useApi } from '../components/api'
import { when } from '../components/format'
import { useLive } from '../components/live'
import type { Approval } from '../components/types'
import { Button, useAction, useCan, useMe } from '../components/ui'

const NAV: [string, [string, string, ReactElement][]][] = [
  ['Work', [
    ['/', 'Overview', <Gauge size={16} />],
    ['/automations', 'Automations', <Bot size={16} />],
    ['/approvals', 'Approval Queue', <Stamp size={16} />],
    ['/runs', 'Execution History', <History size={16} />],
  ]],
  ['Engines', [
    ['/forms', 'Form Engine', <ClipboardList size={16} />],
    ['/browser', 'Browser Automation', <Globe size={16} />],
    ['/desktop', 'Desktop Automation', <Monitor size={16} />],
    ['/office', 'Office Engine', <FileSpreadsheet size={16} />],
    ['/documents', 'Documents', <FileSearch size={16} />],
  ]],
  ['Design', [
    ['/builder', 'Workflow Builder', <Workflow size={16} />],
    ['/processes', 'Process Intelligence', <Waypoints size={16} />],
  ]],
  ['Installation', [
    ['/integrations', 'Integrations', <Cable size={16} />],
    ['/memory', 'Memory', <BrainCircuit size={16} />],
    ['/settings', 'Settings', <Settings size={16} />],
  ]],
]

export const Mark = () => (
  <svg width="26" height="26" viewBox="0 0 32 32" aria-hidden><rect width="32" height="32" rx="6" fill="#5dbac6" /><path d="M7 21v3h3v-3zM12 17v7h3v-7zM17 13v11h3V13zM22 8v16h3V8z" fill="#0c1a1d" /></svg>
)

function useTheme() {
  const [theme, setTheme] = useState(() => {
    try { const kept = localStorage.getItem('genii-theme'); if (kept) return kept } catch { /* private window */ }
    return matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'
  })
  useEffect(() => { document.documentElement.dataset.theme = theme }, [theme])
  return [theme, () => { const next = theme === 'dark' ? 'light' : 'dark'; setTheme(next); try { localStorage.setItem('genii-theme', next) } catch { /* private window */ } }] as const
}

interface Notice { id: string; title: string; body: string; level: string; execution_id: string | null; read: boolean; at: string }
function Notices() {
  const [open, setOpen] = useState(false)
  const box = useRef<HTMLDivElement>(null)
  const { data = [] } = useApi<Notice[]>('/notifications')
  const read = useAction(() => api.post('/notifications/read'), { refresh: ['/notifications'] })
  const fresh = data.filter((n) => !n.read).length
  useEffect(() => {
    if (!open) return
    const close = (e: Event) => { if (e instanceof KeyboardEvent ? e.key === 'Escape' : !box.current?.contains(e.target as Node)) setOpen(false) }
    document.addEventListener('mousedown', close); document.addEventListener('keydown', close)
    return () => { document.removeEventListener('mousedown', close); document.removeEventListener('keydown', close) }
  }, [open])
  return (
    <div ref={box} style={{ position: 'relative' }}>
      <Button look="quiet" icon={<Bell size={17} fill={fresh ? 'var(--warning)' : 'none'} />} aria-label={fresh ? `${fresh} new notifications` : 'Notifications'} aria-expanded={open} onClick={() => { setOpen(!open); if (!open && fresh) read.mutate() }} />
      {open && (
        <div className="popover">
          {data.length === 0 ? <div className="empty">Nothing yet. Finished runs and requests for you appear here.</div> : (
            <ul>{data.slice(0, 20).map((n) => <li key={n.id}>{n.execution_id ? <Link to={`/runs/${n.execution_id}`} onClick={() => setOpen(false)}>{n.title}</Link> : n.title}{n.body && <div className="small">{n.body}</div>}<div className="small muted">{when(n.at)}</div></li>)}</ul>
          )}
        </div>
      )}
    </div>
  )
}

export function Frame({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState(false)
  const [theme, flip] = useTheme()
  const { data: me } = useMe()
  const { data: waiting = [] } = useApi<Approval[]>('/approvals')
  const live = useLive()
  const can = useCan()
  const at = useLocation()
  const go = useNavigate()
  useEffect(() => { setOpen(false); window.scrollTo(0, 0) }, [at.pathname])
  const out = useAction(() => api.post('/auth/logout'), { then: () => location.assign('/') })
  return (
    <div className="frame">
      <aside className={`rail ${open ? 'open' : ''}`}>
        <Link className="brand" to="/"><Mark /><span>GENII AUTOMATER<small>{me?.organisation}</small></span></Link>
        <nav aria-label="Sections">
          {NAV.map(([group, items]) => (
            <div key={group}>
              <h2>{group}</h2>
              {items.map(([to, name, icon]) => (
                <NavLink key={to} to={to} end={to === '/'}>{icon}{name}{to === '/approvals' && waiting.length > 0 && <span className="tally">{waiting.length}</span>}</NavLink>
              ))}
            </div>
          ))}
        </nav>
      </aside>
      {open && <button className="scrim" aria-label="Close the menu" onClick={() => setOpen(false)} />}
      <div className="main">
        <div className="topbar">
          <Button look="quiet" className="menu-button" icon={<Menu size={18} />} aria-label="Open the menu" onClick={() => setOpen(true)} />
          <span className="grow small muted" role="status">{live ? '' : 'Reconnecting. What you see may be out of date.'}</span>
          {can('automation:edit') && !['/', '/new', '/automations'].includes(at.pathname) && <Button small icon={<Plus size={15} />} onClick={() => go('/new')}>New automation</Button>}
          <Notices />
          <Button look="quiet" icon={theme === 'dark' ? <Sun size={17} /> : <Moon size={17} />} aria-label={theme === 'dark' ? 'Light colours' : 'Dark colours'} onClick={flip} />
          <Button look="quiet" icon={<LogOut size={17} />} aria-label={`Sign out ${me?.name}`} title={`Sign out ${me?.name}`} onClick={() => out.mutate()} />
        </div>
        {children}
      </div>
    </div>
  )
}
