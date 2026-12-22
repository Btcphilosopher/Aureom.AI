import { useQueryClient } from '@tanstack/react-query'
import { useState, type FormEvent } from 'react'
import { api, useApi } from '../components/api'
import { Button, Loaded, Note, TextField } from '../components/ui'
import { Mark } from './Frame'

/** The setup link carries its one-time code after the '#', which browsers do not send to servers or proxies. */
const code = () => new URLSearchParams(location.hash.slice(1)).get('setup') ?? ''

export function SignIn() {
  const status = useApi<{ setup_required: boolean }>('/auth/status')
  return (
    <div className="sign-in">
      <main>
        <div className="row"><Mark /><strong style={{ letterSpacing: '.02em' }}>GENII AUTOMATER</strong></div>
        <Loaded query={status}>{(s) => (s.setup_required ? <SetUp /> : <Entry />)}</Loaded>
      </main>
    </div>
  )
}

function useSubmit(path: string) {
  const client = useQueryClient()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const send = async (e: FormEvent, body: unknown) => {
    e.preventDefault()
    setBusy(true); setError('')
    try {
      await api.post(path, body)
      history.replaceState(null, '', location.pathname)
      await client.resetQueries()
    } catch (x) { setError((x as Error).message) } finally { setBusy(false) }
  }
  return { send, error, busy }
}

function Entry() {
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const { send, error, busy } = useSubmit('/auth/login')
  return (
    <form className="panel" onSubmit={(e) => send(e, { email, password })}>
      <div className="body form">
        <h1>Sign in</h1>
        {error && <Note kind="critical">{error}</Note>}
        <TextField label="Email" type="email" autoComplete="username" required value={email} onChange={setEmail} autoFocus />
        <TextField label="Password" type="password" autoComplete="current-password" required value={password} onChange={setPassword} />
        <Button type="submit" look="primary" busy={busy}>Sign in</Button>
      </div>
    </form>
  )
}

function SetUp() {
  const [f, set] = useState({ code: code(), organisation: '', name: '', email: '', password: '' })
  const { send, error, busy } = useSubmit('/auth/setup')
  const put = (k: keyof typeof f) => (v: string) => set({ ...f, [k]: v })
  return (
    <form className="panel" onSubmit={(e) => send(e, f)}>
      <div className="body form">
        <div><h1>Set up this installation</h1><p className="muted" style={{ marginTop: 4 }}>You become its administrator. Colleagues are added under Settings.</p></div>
        {error && <Note kind="critical">{error}</Note>}
        {!code() && <TextField label="Setup code" hint="Printed where the server was started" required value={f.code} onChange={put('code')} />}
        <TextField label="Organisation" required value={f.organisation} onChange={put('organisation')} autoFocus />
        <TextField label="Your name" autoComplete="name" required value={f.name} onChange={put('name')} />
        <TextField label="Email" type="email" autoComplete="username" required value={f.email} onChange={put('email')} />
        <TextField label="Password" type="password" autoComplete="new-password" minLength={12} required hint="At least 12 characters" value={f.password} onChange={put('password')} />
        <Button type="submit" look="primary" busy={busy}>Set up</Button>
      </div>
    </form>
  )
}
