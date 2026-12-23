import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { connectSession, hasToken, queryClient, request, setToken } from './api'

export interface Me {
  id: number; username: string; display_name: string; kind: 'STAFF' | 'CUSTOMER'; customer_id: number | null; roles: string[]; permissions: string[]
  approval_limit: string; locale: string; pending_approvals: number; business_date: string; environment: string
}
interface Session { me: Me | null; ready: boolean; signIn: (token: string) => Promise<void>; signOut: () => Promise<void>; reload: () => Promise<void>; askingCode: ((ok: boolean) => void) | null }
const Context = createContext<Session>(null!)
export const useSession = () => useContext(Context)
export const useMe = () => useSession().me!
/** True when the user holds at least one of the permissions. The server checks again on every request. */
export function useCan() {
  const { me } = useSession()
  return useCallback((...any: string[]) => any.length === 0 || any.some(p => me?.permissions.includes(p)), [me])
}

export function SessionProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null)
  const [ready, setReady] = useState(!hasToken())
  const [askingCode, setAsking] = useState<((ok: boolean) => void) | null>(null)
  const waiting = useRef<Promise<boolean> | null>(null)
  const reload = useCallback(async () => setMe(await request<Me>('/identity/me')), [])

  useEffect(() => {
    connectSession(
      () => { setMe(null); queryClient.clear() },
      () => (waiting.current ??= new Promise<boolean>(resolve => setAsking(() => (ok: boolean) => { waiting.current = null; setAsking(null); resolve(ok) }))),
    )
    if (hasToken()) reload().catch(() => setToken('')).finally(() => setReady(true))
  }, [reload])

  const value = useMemo<Session>(() => ({
    me, ready, reload, askingCode,
    signIn: async token => { setToken(token); queryClient.clear(); await reload() },
    signOut: async () => { await request('/identity/logout', 'POST').catch(() => {}); setToken(''); queryClient.clear(); setMe(null) },
  }), [me, ready, reload, askingCode])
  return <Context.Provider value={value}>{children}</Context.Provider>
}
