import { useMutation } from '@tanstack/react-query'
import { useState, type FormEvent } from 'react'
import { api, client } from '../lib/api'
import type { Me } from '../lib/types'
import { Button, Failed, Field, Note } from '../parts/ui'

const refresh = () => client.invalidateQueries({ queryKey: ['me'] })
const Frame = ({ title, children }: { title: string; children: React.ReactNode }) => (
  <main className="gate">
    <div className="gate-about">
      <Mark />
      <h1>GENII Energy</h1>
      <p>Describe an energy system in words. Study it with power-flow, dispatch, hydrogen and market engines. Keep every version, assumption and result.</p>
    </div>
    <section className="gate-form"><h2>{title}</h2>{children}</section>
  </main>
)
export const Mark = ({ size = 40 }: { size?: number }) => <svg width={size} height={size} viewBox="0 0 32 32" aria-hidden="true"><path d="M3 16h5M24 16h5" stroke="var(--muted)" strokeWidth="2.2" strokeLinecap="round" /><circle cx="13" cy="16" r="5.4" fill="none" stroke="var(--text)" strokeWidth="2.2" /><circle cx="19" cy="16" r="5.4" fill="none" stroke="var(--steel)" strokeWidth="2.2" /></svg>

export function SetUp({ here }: { here: boolean }) {
  const [f, set] = useState({ organisation: '', name: '', email: '', password: '' })
  const go = useMutation({ mutationFn: () => api('/auth/setup', { body: f }), onSuccess: refresh })
  if (!here) return <Frame title="Not set up yet"><Note>Create the first administrator on the server with <code>genii-energy setup</code>, then reload this page.</Note></Frame>
  const field = (k: keyof typeof f, label: string, type = 'text', auto = 'off', hint?: string) => <Field label={label} hint={hint}><input type={type} autoComplete={auto} required value={f[k]} onChange={(e) => set({ ...f, [k]: e.target.value })} /></Field>
  return (
    <Frame title="Set up this installation">
      <form onSubmit={(e: FormEvent) => { e.preventDefault(); go.mutate() }}>
        {field('organisation', 'Organisation', 'text', 'organization')}
        {field('name', 'Your name', 'text', 'name')}
        {field('email', 'E-mail', 'email', 'username')}
        {field('password', 'Password', 'password', 'new-password', 'At least 12 characters. A few unrelated words work well.')}
        <Failed error={go.error} />
        <Button kind="primary" type="submit" busy={go.isPending}>Create administrator</Button>
      </form>
    </Frame>
  )
}

export function SignIn() {
  const [f, set] = useState({ email: '', password: '' })
  const go = useMutation({ mutationFn: () => api('/auth/login', { body: f }), onSuccess: refresh })
  return (
    <Frame title="Sign in">
      <form onSubmit={(e: FormEvent) => { e.preventDefault(); go.mutate() }}>
        <Field label="E-mail"><input type="email" autoComplete="username" required autoFocus value={f.email} onChange={(e) => set({ ...f, email: e.target.value })} /></Field>
        <Field label="Password"><input type="password" autoComplete="current-password" required value={f.password} onChange={(e) => set({ ...f, password: e.target.value })} /></Field>
        <Failed error={go.error} />
        <Button kind="primary" type="submit" busy={go.isPending}>Sign in</Button>
      </form>
    </Frame>
  )
}

/** What stands between a signed-in person and the platform: a second factor, or a password that must change. */
export function Hurdle({ me }: { me: Me }) {
  const out = useMutation({ mutationFn: () => api('/auth/logout', { method: 'POST' }), onSuccess: refresh })
  return (
    <Frame title={{ mfa: 'Confirm it is you', mfa_setup: 'Set up two-step sign-in', change_password: 'Choose a password of your own' }[me.next!]}>
      {me.next === 'mfa' && <SecondFactor />}
      {me.next === 'mfa_setup' && <><p>{me.organisation.name} asks everybody for a second factor.</p><MfaSetup onDone={refresh} /></>}
      {me.next === 'change_password' && <><p>The password you signed in with works only once.</p><PasswordForm onDone={refresh} /></>}
      <Button kind="quiet" onClick={() => out.mutate()}>Sign out</Button>
    </Frame>
  )
}

const CodeInput = ({ value, onChange }: { value: string; onChange: (v: string) => void }) => <Field label="Code from your authenticator app"><input inputMode="numeric" autoComplete="one-time-code" pattern="[0-9 ]{6,8}" maxLength={8} required autoFocus value={value} onChange={(e) => onChange(e.target.value)} /></Field>

function SecondFactor() {
  const [code, setCode] = useState('')
  const go = useMutation({ mutationFn: () => api('/auth/mfa', { body: { code } }), onSuccess: refresh })
  return <form onSubmit={(e) => { e.preventDefault(); go.mutate() }}><CodeInput value={code} onChange={setCode} /><Failed error={go.error} /><Button kind="primary" type="submit" busy={go.isPending}>Continue</Button></form>
}

export function MfaSetup({ onDone }: { onDone: () => void }) {
  const [code, setCode] = useState('')
  const [secret, setSecret] = useState<{ secret: string; uri: string } | null>(null)
  const start = useMutation({ mutationFn: () => api<{ secret: string; uri: string }>('/auth/mfa/setup', { method: 'POST' }), onSuccess: setSecret })
  const confirm = useMutation({ mutationFn: () => api('/auth/mfa/confirm', { body: { code } }), onSuccess: onDone })
  if (!secret) return <><Failed error={start.error} /><Button kind="primary" busy={start.isPending} onClick={() => start.mutate()}>Create a key</Button></>
  return (
    <form onSubmit={(e) => { e.preventDefault(); confirm.mutate() }}>
      <Field label="Key" hint="Enter this key in your authenticator app, as a time-based code."><input readOnly className="mono" value={secret.secret.replace(/(.{4})/g, '$1 ').trim()} onFocus={(e) => e.target.select()} /></Field>
      <p><a href={secret.uri}>Open in an authenticator on this device</a></p>
      <CodeInput value={code} onChange={setCode} />
      <Failed error={confirm.error} />
      <Button kind="primary" type="submit" busy={confirm.isPending}>Turn on</Button>
    </form>
  )
}

export function PasswordForm({ onDone }: { onDone: () => void }) {
  const [f, set] = useState({ current: '', new: '' })
  const go = useMutation({ mutationFn: () => api('/auth/password', { body: f }), onSuccess: () => { set({ current: '', new: '' }); onDone() } })
  return (
    <form onSubmit={(e) => { e.preventDefault(); go.mutate() }}>
      <Field label="Current password"><input type="password" autoComplete="current-password" required value={f.current} onChange={(e) => set({ ...f, current: e.target.value })} /></Field>
      <Field label="New password" hint="At least 12 characters."><input type="password" autoComplete="new-password" required value={f.new} onChange={(e) => set({ ...f, new: e.target.value })} /></Field>
      <Failed error={go.error} />
      <Button kind="primary" type="submit" busy={go.isPending}>Change password</Button>
    </form>
  )
}
