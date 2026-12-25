import { QueryClient, useQuery } from '@tanstack/react-query'
import type { FullRun, Opened, Run, Study } from './types'

export class ApiError extends Error {
  constructor(message: string, readonly status: number, readonly code: string) {
    super(message)
  }
}

export async function api<T>(path: string, options: { method?: string; body?: unknown; form?: FormData } = {}): Promise<T> {
  let answer: Response
  try {
    answer = await fetch(`/api${path}`, {
      method: options.method ?? (options.body !== undefined || options.form ? 'POST' : 'GET'),
      headers: options.body !== undefined ? { 'Content-Type': 'application/json' } : undefined,
      body: options.form ?? (options.body !== undefined ? JSON.stringify(options.body) : undefined),
      credentials: 'same-origin',
    })
  } catch {
    throw new ApiError('The server cannot be reached. Check that GENII Energy is running.', 0, 'network')
  }
  if (!answer.ok) {
    const said = await answer.json().catch(() => null)
    const detail = said?.detail
    throw new ApiError(detail?.message ?? (typeof detail === 'string' ? detail : `The server answered with status ${answer.status}`), answer.status, detail?.code ?? 'error')
  }
  if (answer.status === 204) return undefined as T
  return answer.json() as Promise<T>
}

export const client = new QueryClient({
  defaultOptions: { queries: { staleTime: 30_000, retry: (n, e) => n < 2 && !(e instanceof ApiError && e.status >= 400 && e.status < 500), refetchOnWindowFocus: false } },
})

export const query = (o: Record<string, string | number | null | undefined>) => {
  const p = new URLSearchParams()
  for (const [k, v] of Object.entries(o)) if (v !== null && v !== undefined && v !== '') p.set(k, String(v))
  const s = p.toString()
  return s ? `?${s}` : ''
}

export const useStudies = () => useQuery({ queryKey: ['studies'], queryFn: () => api<Study[]>('/studies'), staleTime: Infinity })
export const useOpened = (id: string | null) => useQuery({ queryKey: ['model', id], queryFn: () => api<Opened>(`/models/${id}`), enabled: Boolean(id) })
export const useRuns = (filter: { model_id?: string | null; study?: string; agent?: string; limit?: number }) => useQuery({ queryKey: ['runs', filter], queryFn: () => api<Run[]>(`/runs${query(filter)}`) })

export const ended = (state?: string) => state === 'done' || state === 'failed' || state === 'cancelled'
/** A run with its result. The live channel announces its end; the slow poll is for when that channel is down. */
export const useRun = (id: string | null | undefined) =>
  useQuery({
    queryKey: ['run', id], queryFn: () => api<FullRun>(`/runs/${id}`), enabled: Boolean(id),
    refetchInterval: (q) => (ended(q.state.data?.state) ? false : 2500),
  })
