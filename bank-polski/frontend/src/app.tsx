import { Component, lazy, Suspense, type ReactNode } from 'react'
import { Navigate, Route, Routes, useLocation } from 'react-router-dom'
import { useI18n } from './i18n'
import { useCan, useSession } from './lib/session'
import { ErrorNote } from './ui/basics'
import { Login, StepUp } from './ui/login'
import { NAV, PortalShell, StaffShell } from './ui/shell'

const Dashboard = lazy(() => import('./pages/dashboard'))
const Accounts = lazy(() => import('./pages/accounts'))
const Customers = lazy(() => import('./pages/customers'))
const Payments = lazy(() => import('./pages/payments'))
const Transfers = lazy(() => import('./pages/transfers'))
const Loans = lazy(() => import('./pages/loans'))
const Deposits = lazy(() => import('./pages/deposits'))
const Treasury = lazy(() => import('./pages/treasury'))
const Fx = lazy(() => import('./pages/fx'))
const Investments = lazy(() => import('./pages/investments'))
const Corporate = lazy(() => import('./pages/corporate'))
const Risk = lazy(() => import('./pages/risk'))
const Compliance = lazy(() => import('./pages/compliance'))
const Accounting = lazy(() => import('./pages/accounting'))
const Approvals = lazy(() => import('./pages/approvals'))
const Reports = lazy(() => import('./pages/reports'))
const Administration = lazy(() => import('./pages/administration'))
const Portal = lazy(() => import('./portal'))

class Boundary extends Component<{ children: ReactNode; at: string }, { error: unknown }> {
  state = { error: null as unknown }
  static getDerivedStateFromError = (error: unknown) => ({ error })
  componentDidUpdate(before: { at: string }) {
    if (before.at !== this.props.at && this.state.error) this.setState({ error: null })
  }
  render() {
    return this.state.error ? <div className="page"><ErrorNote error={this.state.error} /></div> : this.props.children
  }
}

const pages: Record<string, ReactNode> = {
  accounts: <Accounts />, customers: <Customers />, payments: <Payments />, transfers: <Transfers />, loans: <Loans />, deposits: <Deposits />, treasury: <Treasury />, fx: <Fx />, investments: <Investments />,
  corporate: <Corporate />, risk: <Risk />, compliance: <Compliance />, accounting: <Accounting />, approvals: <Approvals />, reports: <Reports />, administration: <Administration />,
}

export function App() {
  const { me, ready, askingCode } = useSession()
  const { t } = useI18n()
  const can = useCan()
  const { pathname } = useLocation()
  if (!ready) return <div className="loading"><i /><i /><i /></div>
  if (!me) return <Login />
  const wait = <div className="page"><div className="loading"><i /><i /><i /><span className="sr">{t('loading')}</span></div></div>
  const Shell = me.kind === 'CUSTOMER' ? PortalShell : StaffShell
  return (
    <Shell>
      <Boundary at={pathname}>
        <Suspense fallback={wait}>
          {me.kind === 'CUSTOMER' ? <Portal /> : (
            <Routes>
              <Route path="/" element={<Dashboard />} />
              {NAV.flatMap(g => g.items).filter(n => n.key !== 'dashboard' && can(...n.perm)).map(n => <Route key={n.key} path={`/${n.key}/*`} element={pages[n.key]} />)}
              <Route path="*" element={<Navigate to="/" replace />} />
            </Routes>
          )}
        </Suspense>
      </Boundary>
      {askingCode && <StepUp />}
    </Shell>
  )
}
