import '@fontsource-variable/ibm-plex-sans'
import '@fontsource/ibm-plex-sans-condensed/400.css'
import '@fontsource/ibm-plex-sans-condensed/500.css'
import '@fontsource/ibm-plex-sans-condensed/600.css'
import { QueryClientProvider, useQuery } from '@tanstack/react-query'
import { Component, lazy, StrictMode, Suspense, type ReactNode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter, Route, Routes } from 'react-router-dom'
import { api, client } from './lib/api'
import { useChannel } from './lib/live'
import type { Me } from './lib/types'
import { SECTIONS } from './nav'
import { Hurdle, SetUp, SignIn } from './pages/SignIn'
import { Button, Failed, Loading, Note, Toasts } from './parts/ui'
import { Shell } from './Shell'
import { DeskProvider, SignedIn } from './state'
import './styles.css'
import { TalkProvider } from './talk'

const page = <K extends string>(load: () => Promise<Record<K, React.ComponentType<never>>>, name: K) => lazy(async () => ({ default: (await load())[name] as React.ComponentType<Record<string, unknown>> }))
const PAGES: Record<string, React.ComponentType<Record<string, unknown>>> = {
  '/': page(() => import('./pages/Control'), 'ControlPage'), '/genii': page(() => import('./pages/Genii'), 'GeniiPage'), '/twin': page(() => import('./pages/Twin'), 'TwinPage'), '/data': page(() => import('./pages/Data'), 'DataPage'),
  '/reports': page(() => import('./pages/Reports'), 'ReportsPage'), '/admin': page(() => import('./pages/Admin'), 'AdminPage'),
}
const ModulePage = lazy(async () => ({ default: (await import('./pages/Module')).ModulePage }))
const Missing = page(() => import('./pages/Reports'), 'Missing')

/** Keeps the rest of the workstation usable when one page breaks. */
class Guard extends Component<{ children: ReactNode; at: string }, { error: Error | null }> {
  state = { error: null as Error | null }
  static getDerivedStateFromError = (error: Error) => ({ error })
  componentDidUpdate(before: { at: string }) {
    if (before.at !== this.props.at && this.state.error) this.setState({ error: null })
  }
  render() {
    return this.state.error ? <Note tone="critical" action={<Button onClick={() => this.setState({ error: null })}>Try again</Button>}>This page could not be drawn: {this.state.error.message}. Your model and results are safe on the server.</Note> : this.props.children
  }
}

function App() {
  const status = useQuery({ queryKey: ['me'], queryFn: () => api<{ needs_setup: boolean; setup_here: boolean; me: Me | null }>('/auth/status'), staleTime: 60_000 })
  const me = status.data?.me ?? null
  const inside = Boolean(me && !me.next)
  const connected = useChannel(inside)
  if (status.isLoading) return <div className="gate"><Loading what="Starting" /></div>
  if (status.error || !status.data) return <div className="gate"><Failed error={status.error} /></div>
  if (status.data.needs_setup) return <SetUp here={status.data.setup_here} />
  if (!me) return <SignIn />
  if (me.next) return <Hurdle me={me} />
  return (
    <SignedIn value={me}><DeskProvider><TalkProvider><Shell connected={connected}>
      <Routes>
        {SECTIONS.map((s) => { const Page = PAGES[s.path]; return <Route key={s.path} path={s.path} element={<Guard at={s.path}><Suspense fallback={<Loading />}>{Page ? <Page /> : <ModulePage key={s.path} section={s} />}</Suspense></Guard>} /> })}
        <Route path="*" element={<Suspense fallback={<Loading />}><Missing /></Suspense>} />
      </Routes>
    </Shell></TalkProvider></DeskProvider></SignedIn>
  )
}

createRoot(document.getElementById('root')!).render(<StrictMode><QueryClientProvider client={client}><Toasts><BrowserRouter><App /></BrowserRouter></Toasts></QueryClientProvider></StrictMode>)
