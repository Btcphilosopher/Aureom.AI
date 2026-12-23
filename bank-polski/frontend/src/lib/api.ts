// The only place that talks to the server.
import { QueryClient, useQuery, useQueryClient } from '@tanstack/react-query'
import { useRef, useState } from 'react'

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string, public details: any = {}, public requestId = '') {
    super(message)
  }
}

let locale = 'pl'
let token = sessionStorage.getItem('bp.token') ?? ''
let onSignedOut = () => {}
let confirmStepUp: () => Promise<boolean> = async () => false

export const setLocale = (l: string) => void (locale = l)
export const hasToken = () => token !== ''
export function setToken(value: string) {
  token = value
  if (value) sessionStorage.setItem('bp.token', value)
  else sessionStorage.removeItem('bp.token')
}
export const connectSession = (signedOut: () => void, stepUp: () => Promise<boolean>) => {
  onSignedOut = signedOut
  confirmStepUp = stepUp
}

const OFFLINE = { pl: 'Brak połączenia z bankiem. Sprawdź sieć i spróbuj ponownie.', en: 'The bank cannot be reached. Check the network and try again.' }

async function send(path: string, method: string, body: unknown, key?: string): Promise<Response> {
  const headers: Record<string, string> = { 'Accept-Language': locale }
  if (token) headers.Authorization = `Bearer ${token}`
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  if (key) headers['Idempotency-Key'] = key
  try {
    return await fetch(`/api/v1${path}`, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) })
  } catch {
    throw new ApiError(0, 'OFFLINE', OFFLINE[locale as 'pl' | 'en'])
  }
}

export async function request<T = any>(path: string, method = 'GET', body?: unknown, key?: string, raw = false): Promise<T> {
  let r = await send(path, method, body, key)
  if (!r.ok) {
    let e = await failure(r)
    if (e.code === 'STEP_UP_REQUIRED' && (await confirmStepUp())) {
      r = await send(path, method, body, key)
      if (!r.ok) e = await failure(r)
    }
    if (!r.ok) {
      if (e.code === 'UNAUTHENTICATED' && token) {
        setToken('')
        onSignedOut()
      }
      throw e
    }
  }
  return raw ? ((await r.blob()) as T) : r.status === 204 ? (undefined as T) : r.json()
}

async function failure(r: Response) {
  const b = await r.json().catch(() => null)
  return new ApiError(r.status, b?.code ?? 'INTERNAL', b?.message ?? OFFLINE[locale as 'pl' | 'en'], b?.details, b?.request_id)
}

export async function download(path: string, name: string) {
  const blob = await request<Blob>(path, 'GET', undefined, undefined, true)
  saveBlob(blob, name)
}
export function saveBlob(blob: Blob, name: string) {
  const a = Object.assign(document.createElement('a'), { href: URL.createObjectURL(blob), download: name })
  a.click()
  setTimeout(() => URL.revokeObjectURL(a.href), 1000)
}

export const queryClient = new QueryClient({
  defaultOptions: { queries: { staleTime: 5_000, refetchOnWindowFocus: false, retry: (n, e) => n < 2 && e instanceof ApiError && (e.status === 0 || e.status === 503) } },
})

export function useApi<T = any>(path: string | null, options: { refetchInterval?: number } = {}) {
  return useQuery<T, ApiError>({ queryKey: [path], queryFn: () => request<T>(path!), enabled: path !== null, placeholderData: previous => previous, ...options })
}

/**
 * Sends a change. The idempotency key stays the same while the same content is retried, so that a lost answer or a
 * double click cannot post twice; it is renewed after success or when the content changes.
 */
export function useSend<T = any>() {
  const client = useQueryClient()
  const attempt = useRef({ content: '', key: '' })
  const [busy, setBusy] = useState(false)
  const run = async (path: string, body?: unknown, method = 'POST'): Promise<T> => {
    const content = `${method} ${path} ${JSON.stringify(body)}`
    if (attempt.current.content !== content) attempt.current = { content, key: crypto.randomUUID() }
    setBusy(true)
    try {
      const result = await request<T>(path, method, body, attempt.current.key)
      attempt.current.content = ''
      void client.invalidateQueries()
      return result
    } finally {
      setBusy(false)
    }
  }
  return { run, busy }
}

export function query(params: Record<string, unknown>) {
  const p = new URLSearchParams()
  for (const [k, v] of Object.entries(params)) if (v !== '' && v !== null && v !== undefined) p.set(k, String(v))
  const s = p.toString()
  return s ? `?${s}` : ''
}
