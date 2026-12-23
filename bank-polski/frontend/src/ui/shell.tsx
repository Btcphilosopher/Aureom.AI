import { useEffect, useRef, useState, type ReactNode } from 'react'
import { Link, NavLink, useLocation } from 'react-router-dom'
import { useI18n, type UiKey } from '../i18n'
import { request, useApi } from '../lib/api'
import { useCan, useMe, useSession } from '../lib/session'
import { Form, F } from './form'
import { Modal, useToast } from './basics'

type Item = { key: string; perm: string[] }
/** The order of the main navigation follows the organisation of the bank. An empty list means every employee. */
export const NAV: { group: UiKey; items: Item[] }[] = [
  { group: 'navBank', items: [
    { key: 'dashboard', perm: [] }, { key: 'approvals', perm: [] }, { key: 'customers', perm: ['customers.view'] }, { key: 'accounts', perm: ['accounts.view'] }, { key: 'payments', perm: ['payments.view'] },
    { key: 'transfers', perm: ['payments.create', 'payments.operate'] }, { key: 'loans', perm: ['lending.view'] }, { key: 'deposits', perm: ['accounts.view'] }, { key: 'corporate', perm: ['corporate.view'] },
  ] },
  { group: 'navMarkets', items: [{ key: 'treasury', perm: ['treasury.view'] }, { key: 'fx', perm: ['fx.view'] }, { key: 'investments', perm: ['invest.view'] }] },
  { group: 'navControl', items: [
    { key: 'risk', perm: ['risk.view'] }, { key: 'compliance', perm: ['compliance.view'] }, { key: 'accounting', perm: ['accounting.view'] }, { key: 'reports', perm: ['reporting.executive', 'accounting.view'] },
    { key: 'administration', perm: ['org.view', 'iam.view', 'audit.view', 'system.operate'] },
  ] },
]
export const navLabel = (key: string) => `nav_${key}` as UiKey

export function LangSwitch({ saved }: { saved?: boolean }) {
  const { lang, setLang, t } = useI18n()
  const pick = (l: 'pl' | 'en') => { setLang(l); if (saved) void request(`/identity/me/locale/${l}`, 'PUT').catch(() => {}) }
  return <div className="lang" role="group" aria-label={t('language')}><button type="button" lang="pl" aria-pressed={lang === 'pl'} onClick={() => pick('pl')}>Polski</button><button type="button" lang="en" aria-pressed={lang === 'en'} onClick={() => pick('en')}>English</button></div>
}
export function Brand({ sub }: { sub: string }) {
  return <Link to="/" className="brand"><img src="/mark.svg" alt="" /><div><b>Bank Polski</b><span>{sub}</span></div></Link>
}

function UserMenu() {
  const { t, v, money } = useI18n()
  const me = useMe()
  const { signOut } = useSession()
  const [password, setPassword] = useState(false)
  const toast = useToast()
  const ref = useRef<HTMLDetailsElement>(null)
  const { pathname } = useLocation()
  useEffect(() => { if (ref.current) ref.current.open = false }, [pathname])
  return (
    <details ref={ref} onKeyDown={e => { if (e.key === 'Escape') ref.current!.open = false }}>
      <summary><b>{me.display_name}</b><small>{me.roles.map(v).join(', ')}</small></summary>
      <div className="menu">
        <dl><dt>{t('userName')}</dt><dd>{me.username}</dd>{Number(me.approval_limit) > 0 && <><dt>{t('approvalLimit')}</dt><dd>{money(me.approval_limit)}</dd></>}</dl>
        <button type="button" onClick={() => setPassword(true)}>{t('changePassword')}</button>
        <button type="button" onClick={() => void signOut()}>{t('signOut')}</button>
      </div>
      {password && <Modal title={t('changePassword')} onClose={() => setPassword(false)}>
        <Form path="/identity/me/password" method="PUT" cancel={() => setPassword(false)} onDone={() => { setPassword(false); toast(t('done')) }}
          fields={[F('current', 'password', { wide: true }), F('new', 'password', { wide: true, hint: t('passwordRule') })]} />
      </Modal>}
    </details>
  )
}

/** Finds customers, accounts and payments. */
function Find() {
  const { t, iban, money } = useI18n()
  const can = useCan()
  const [text, setText] = useState('')
  const [q, setQ] = useState('')
  const { pathname, search } = useLocation()
  useEffect(() => { const h = setTimeout(() => setQ(text.trim()), 300); return () => clearTimeout(h) }, [text])
  useEffect(() => setText(''), [pathname, search])
  const on = q.length >= 3 && text.length >= 3
  const e = encodeURIComponent(q)
  const c = useApi(on && can('customers.view') ? `/customers?q=${e}&limit=5` : null)
  const a = useApi(on && can('accounts.view') ? `/accounts?q=${e}&limit=5` : null)
  const p = useApi(on && can('payments.view') ? `/payments?q=${e}&limit=5` : null)
  const groups = [
    { key: 'customers', rows: c.data?.items.map((r: any) => [`/customers/${r.id}`, `${r.display_name} · ${r.number}`]) },
    { key: 'accounts', rows: a.data?.items.map((r: any) => [`/accounts/${r.id}`, `${iban(r.number)} · ${r.customer}`]) },
    { key: 'payments', rows: p.data?.items.map((r: any) => [`/payments/${r.id}`, `${r.reference} · ${r.creditor_name} · ${money(r.amount, r.currency)}`]) },
  ].filter(g => g.rows?.length)
  if (!can('customers.view', 'accounts.view', 'payments.view')) return null
  return (
    <div className="find" onKeyDown={ev => { if (ev.key === 'Escape') setText('') }}>
      <input type="search" value={text} onChange={ev => setText(ev.target.value)} placeholder={t('findAnything')} aria-label={t('findAnything')} />
      {on && <ul>{groups.map(g => [<li key={g.key} className="group">{t(navLabel(g.key))}</li>, ...g.rows.map(([to, l]: string[]) => <li key={to}><Link to={to}>{l}</Link></li>)])}{!groups.length && !c.isFetching && !a.isFetching && !p.isFetching && <li className="none">{t('noMatch')}</li>}</ul>}
    </div>
  )
}

export function StaffShell({ children }: { children: ReactNode }) {
  const { t, date } = useI18n()
  const me = useMe()
  const can = useCan()
  const [open, setOpen] = useState(false)
  const { pathname } = useLocation()
  const waiting = useApi<{ pending_approvals: number; business_date: string }>('/identity/me', { refetchInterval: 60_000 }).data ?? me
  useEffect(() => setOpen(false), [pathname])
  return (
    <div className="shell">
      <aside className={open ? 'side open' : 'side'}>
        <Brand sub={t('coreSystem')} />
        <LangSwitch saved />
        <nav aria-label={t('mainNav')}>
          {NAV.map(g => {
            const items = g.items.filter(n => can(...n.perm))
            return items.length > 0 && <div key={g.group}><h6>{t(g.group)}</h6>{items.map(n => (
              <NavLink key={n.key} to={n.key === 'dashboard' ? '/' : `/${n.key}`} end={n.key === 'dashboard'}>{t(navLabel(n.key))}{n.key === 'approvals' && waiting.pending_approvals > 0 && <span className="count">{waiting.pending_approvals}</span>}</NavLink>
            ))}</div>
          })}
        </nav>
        {me.environment !== 'production' && <div className="env">{t('testEnvironment')}</div>}
      </aside>
      <div>
        <div className="top">
          <button type="button" className="burger" aria-label={t('mainNav')} onClick={() => setOpen(!open)}>☰</button>
          <Find />
          <div className="day"><small>{t('businessDate')}</small><b>{date(waiting.business_date)}</b></div>
          <UserMenu />
        </div>
        <main>{children}</main>
      </div>
    </div>
  )
}

const PORTAL: [string, UiKey, ('company' | 'person')?][] = [['/', 'p_overview'], ['/company', 'p_company', 'company'], ['/transfers', 'p_transfers'], ['/payments', 'p_payments'], ['/savings', 'p_savings'], ['/loans', 'p_loans'], ['/cards', 'p_cards'], ['/approvals', 'nav_approvals', 'company'], ['/messages', 'p_messages'], ['/profile', 'p_profile']]
export function PortalShell({ children }: { children: ReactNode }) {
  const { t } = useI18n()
  const o = useApi('/portal/overview')
  const company = o.data?.customer.kind === 'COMPANY'
  return (
    <div className="portal">
      <div className="top"><Brand sub={t(company ? 'onlineCompany' : 'onlinePersonal')} /><LangSwitch saved /><UserMenu /></div>
      <nav aria-label={t('mainNav')}><div>{PORTAL.filter(([, , k]) => !k || (k === 'company') === company).map(([to, key]) => <NavLink key={to} to={to} end={to === '/'}>{t(key)}{key === 'p_messages' && o.data?.unread_messages > 0 && ` (${o.data.unread_messages})`}</NavLink>)}</div></nav>
      <main>{children}</main>
    </div>
  )
}
