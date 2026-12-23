import { useEffect, useState } from 'react'
import { useI18n } from '../i18n'
import { request, useApi } from '../lib/api'
import { useMe, useSession } from '../lib/session'
import { ErrorNote, Modal } from './basics'
import { LangSwitch } from './shell'

const code = (s: string) => s.replace(/\D/g, '').slice(0, 6)

/** In development and test only, the server gives the code of a synthetic user so that no telephone is needed. */
async function developmentCode(username: string) {
  const r = await request<{ code: string; wait?: number }>(`/identity/development/code/${encodeURIComponent(username)}`)
  if (r.wait) await new Promise(done => setTimeout(done, r.wait! * 1000 + 300)) // a code works only once
  return r.code
}

export function Login() {
  const { t, v } = useI18n()
  const { signIn } = useSession()
  const env = useApi('/identity/environment').data
  const [user, setUser] = useState('')
  const [password, setPassword] = useState('')
  const [otp, setOtp] = useState('')
  const [step, setStep] = useState<'password' | 'code' | 'enrol'>('password')
  const [enrol, setEnrol] = useState<{ token: string; secret: string } | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  useEffect(() => { document.title = `${t('signIn')} · Bank Polski` }, [t])
  const go = async (name = user, pass = password, second = otp) => {
    setBusy(true); setError(null)
    try {
      if (step === 'enrol' && enrol) {
        const r = await fetch('/api/v1/identity/mfa/enrol', { method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${enrol.token}` }, body: JSON.stringify({ code: second }) })
        const b = await r.json()
        if (!r.ok) throw new Error(b.message)
        return await signIn(b.token ?? enrol.token)
      }
      const r = await request('/identity/login', 'POST', { username: name, password: pass, ...(second ? { code: second } : {}) })
      if (r.enrol) { setEnrol(r); setStep('enrol'); setOtp('') } else if (r.mfa_required) setStep('code')
      else await signIn(r.token)
    } catch (e) {
      setError(e); setOtp('')
    } finally {
      setBusy(false)
    }
  }
  const demo = async (name: string) => {
    setUser(name); setPassword('BankPolski2026')
    try { const c = await developmentCode(name); setOtp(c); setStep('code'); await go(name, 'BankPolski2026', c) } catch (e) { setError(e) }
  }
  const people = ['ceo', 'cfo', 'cro', 'head.treasury', 'head.retail', 'head.corporate', 'head.compliance', 'advisor', 'corporate.advisor', 'credit.analyst', 'credit.officer', 'payments.operator', 'payments.supervisor', 'dealer', 'invest.analyst', 'risk.analyst', 'aml.analyst', 'accountant', 'chief.accountant', 'it.admin', 'security.officer', 'auditor', 'klient', 'firma', 'firma.prezes']
  return (
    <div className="login">
      <aside>
        <img src="/mark.svg" alt="" />
        <div><h1>Bank Polski</h1><p>{t('loginLead')}</p></div>
        <footer><p>{t('loginLegal')}</p></footer>
      </aside>
      <main>
        <LangSwitch />
        <h1>{t('signIn')}</h1>
        <form onSubmit={e => { e.preventDefault(); void go() }} style={{ marginTop: 18 }}>
          <div className="fields">
            {step !== 'enrol' && <>
              <div className="field"><label htmlFor="user">{t('userName')}</label><input id="user" autoComplete="username" autoFocus required value={user} onChange={e => { setUser(e.target.value); setStep('password') }} /></div>
              <div className="field"><label htmlFor="pass">{t('password')}</label><input id="pass" type="password" autoComplete="current-password" required value={password} onChange={e => setPassword(e.target.value)} /></div>
            </>}
            {step === 'enrol' && enrol && <div className="note">{t('enrolHint')}<br /><b className="mono">{enrol.secret.replace(/(.{4})/g, '$1 ')}</b></div>}
            {step !== 'password' && <div className="field"><label htmlFor="otp">{t('code')}</label><input id="otp" inputMode="numeric" autoComplete="one-time-code" autoFocus required value={otp} onChange={e => setOtp(code(e.target.value))} /><small>{t('codeHint')}</small></div>}
          </div>
          <ErrorNote error={error} />
          <footer><button className="primary" disabled={busy}>{step === 'password' ? t('next') : t('signIn')}</button></footer>
        </form>
        {env && env.environment !== 'production' && (
          <div className="dev">
            <label htmlFor="demo"><b>{t('devLogin')}</b></label>
            <p><small>{t('devHint')}</small></p>
            <select id="demo" value="" disabled={busy} onChange={e => void demo(e.target.value)}>
              <option value="">{t('choose')}</option>
              {people.map(p => <option key={p} value={p}>{v(`user_${p.replace('.', '_')}`)}</option>)}
            </select>
          </div>
        )}
      </main>
    </div>
  )
}

export function StepUp() {
  const { t } = useI18n()
  const me = useMe()
  const { askingCode } = useSession()
  const [otp, setOtp] = useState('')
  const [error, setError] = useState<unknown>(null)
  const [busy, setBusy] = useState(false)
  const go = async (c: string) => {
    setBusy(true); setError(null)
    try { await request('/identity/step-up', 'POST', { code: c }); askingCode!(true) } catch (e) { setError(e); setOtp('') } finally { setBusy(false) }
  }
  return (
    <Modal title={t('confirmOperation')} onClose={() => askingCode!(false)}>
      <form onSubmit={e => { e.preventDefault(); void go(otp) }}>
        <p>{t('confirmHint')}</p>
        <div className="field"><label htmlFor="step">{t('code')}</label><input id="step" className="big-code" inputMode="numeric" autoComplete="one-time-code" autoFocus value={otp} onChange={e => setOtp(code(e.target.value))} /></div>
        <ErrorNote error={error} />
        <footer>
          {me.environment !== 'production' && <button type="button" onClick={() => developmentCode(me.username).then(setOtp, setError)}>{t('devCode')}</button>}
          <button className="primary" disabled={busy || otp.length !== 6}>{t('confirm')}</button>
        </footer>
      </form>
    </Modal>
  )
}
