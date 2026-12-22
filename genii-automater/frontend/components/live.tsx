import { createContext, useContext, useEffect, useState, type ReactNode } from 'react'
import { useRefresh } from './api'
import { useToast } from './ui'

const Live = createContext(false)
export const useLive = () => useContext(Live)

/** What each kind of event makes stale. */
const TOUCHES: Record<string, string[]> = {
  execution: ['/executions', '/automations', '/overview', '/documents', '/files', '/approvals', '/browser/sessions'],
  step: ['/executions/', '/browser/sessions'],
  approval: ['/approvals', '/overview', '/executions'],
  notification: ['/notifications'],
}

/** Keeps every page current while the server is reachable, and says so when it is not. */
export function LiveUpdates({ children }: { children: ReactNode }) {
  const [live, setLive] = useState(false)
  const refresh = useRefresh()
  const toast = useToast()
  useEffect(() => {
    let socket: WebSocket | null = null
    let timer = 0
    let wait = 1000
    let over = false
    const due = new Set<string>()
    const flush = () => { timer = 0; const all = [...due]; due.clear(); void refresh(...all) }
    const connect = () => {
      socket = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/api/v1/events`)
      socket.onmessage = (m) => {
        const event = JSON.parse(m.data) as { type: string; title?: string; level?: string }
        if (event.type === 'ready') { if (wait > 1000) void refresh('/'); setLive(true); wait = 1000 }
        if (event.type === 'notification' && event.title && ['action', 'warning', 'error'].includes(event.level ?? '')) toast(event.title, event.level === 'error' ? 'critical' : 'good')
        for (const p of TOUCHES[event.type] ?? []) due.add(p)
        if (due.size && !timer) timer = window.setTimeout(flush, 250)
      }
      socket.onclose = () => {
        setLive(false)
        if (over) return
        wait = Math.min(wait * 2, 30_000)
        window.setTimeout(() => { if (!over) connect() }, wait)
      }
    }
    connect()
    return () => { over = true; window.clearTimeout(timer); socket?.close() }
  }, []) // eslint-disable-line react-hooks/exhaustive-deps
  return <Live.Provider value={live}>{children}</Live.Provider>
}
