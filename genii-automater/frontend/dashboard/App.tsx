import { useQueryClient } from '@tanstack/react-query'
import { lazy, Suspense, useEffect } from 'react'
import { createBrowserRouter, Navigate, Route, RouterProvider, Routes } from 'react-router-dom'
import { setSignedOutHandler } from '../components/api'
import { LiveUpdates } from '../components/live'
import { Loading, Note, Page, useMe } from '../components/ui'
import { Approvals } from './Approvals'
import { AutomationPage, Automations } from './Automations'
import { BrowserAutomation } from './Browser'
import { Desktop } from './Desktop'
import { Documents } from './Documents'
import { ExecutionPage, Executions } from './Executions'
import { Forms } from './Forms'
import { Frame } from './Frame'
import { Integrations } from './Integrations'
import { Memory } from './Memory'
import { OfficeEngine } from './Office'
import { Overview } from './Overview'
import { NewAutomation } from './Planning'
import { Processes } from './Processes'
import { SettingsPage } from './Settings'
import { SignIn } from './SignIn'

const Builder = lazy(() => import('../workflow_builder/Builder'))

function Sections() {
  return (
    <LiveUpdates>
      <Frame>
        <Suspense fallback={<Loading />}>
          <Routes>
            <Route path="/" element={<Overview />} />
            <Route path="/new" element={<NewAutomation />} />
            <Route path="/automations" element={<Automations />} />
            <Route path="/automations/:id" element={<AutomationPage />} />
            <Route path="/forms" element={<Forms />} />
            <Route path="/browser" element={<BrowserAutomation />} />
            <Route path="/desktop" element={<Desktop />} />
            <Route path="/office" element={<OfficeEngine />} />
            <Route path="/documents" element={<Documents />} />
            <Route path="/builder" element={<Builder />} />
            <Route path="/builder/:id" element={<Builder />} />
            <Route path="/processes" element={<Processes />} />
            <Route path="/integrations" element={<Integrations />} />
            <Route path="/approvals" element={<Approvals />} />
            <Route path="/approvals/:id" element={<Approvals />} />
            <Route path="/runs" element={<Executions />} />
            <Route path="/runs/:id" element={<ExecutionPage />} />
            <Route path="/memory" element={<Memory />} />
            <Route path="/settings" element={<SettingsPage />} />
            <Route path="/index.html" element={<Navigate to="/" replace />} />
            <Route path="*" element={<Page title="Nothing here">This address does not lead anywhere in the control centre.</Page>} />
          </Routes>
        </Suspense>
      </Frame>
    </LiveUpdates>
  )
}
// One route with all sections inside it: leaving the builder with unsaved work can be held back only by this kind of router.
const router = createBrowserRouter([{ path: '*', element: <Sections /> }])

export function App() {
  const client = useQueryClient()
  const me = useMe()
  useEffect(() => setSignedOutHandler(() => client.setQueryData(['/auth/me'], null)), [client])
  if (me.isPending) return <Loading />
  if (!me.data) return me.error && me.error.status !== 401 ? <div className="sign-in"><Note kind="critical">{me.error.message}</Note></div> : <SignIn />
  return <RouterProvider router={router} />
}
