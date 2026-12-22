import { useQuery, useQueryClient, type UseQueryOptions } from '@tanstack/react-query'

export class ApiError extends Error {
  constructor(message: string, readonly status: number, readonly code: string, readonly detail: unknown) {
    super(message)
  }
}

/** Called when a session has ended, so that the sign-in page appears instead of a page of errors. */
let onSignedOut = () => {}
export const setSignedOutHandler = (f: () => void) => { onSignedOut = f }

async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  const form = body instanceof FormData
  let answer: Response
  try {
    answer = await fetch(`/api/v1${path}`, {
      method,
      credentials: 'same-origin',
      headers: { 'x-genii': '1', ...(body !== undefined && !form ? { 'content-type': 'application/json' } : {}) },
      body: body === undefined ? undefined : form ? body : JSON.stringify(body),
    })
  } catch {
    throw new ApiError('The server cannot be reached.', 0, 'offline', null)
  }
  if (answer.status === 204) return undefined as T
  const data = await answer.json().catch(() => null)
  if (!answer.ok) {
    const e = data?.error
    if (answer.status === 401 && !path.startsWith('/auth/login')) onSignedOut()
    const text = String(e?.message ?? `The server answered ${answer.status}.`)
    throw new ApiError(text.charAt(0).toUpperCase() + text.slice(1), answer.status, e?.code ?? 'error', e?.detail)
  }
  return data as T
}

export const api = {
  get: <T>(path: string) => call<T>('GET', path),
  post: <T>(path: string, body: unknown = {}) => call<T>('POST', path, body),
  patch: <T>(path: string, body: unknown) => call<T>('PATCH', path, body),
  del: <T>(path: string) => call<T>('DELETE', path),
}

type Options<T> = Omit<UseQueryOptions<T, ApiError>, 'queryKey' | 'queryFn'>
export const useApi = <T>(path: string, options: Options<T> = {}) =>
  useQuery<T, ApiError>({ queryKey: [path], queryFn: () => api.get<T>(path), ...options })

/** Refetch everything whose address starts with one of these. */
export function useRefresh() {
  const client = useQueryClient()
  return (...prefixes: string[]) =>
    client.invalidateQueries({ predicate: (q) => prefixes.some((p) => String(q.queryKey[0]).startsWith(p)) })
}

export async function upload(files: Iterable<File>, folder = '', project = 'default'): Promise<string[]> {
  const body = new FormData()
  for (const f of files) body.append('files', f)
  body.append('folder', folder)
  body.append('project_id', project)
  return (await call<{ files: string[] }>('POST', '/files', body)).files
}

export const fileUrl = (path: string, inline = false, project = 'default') =>
  `/api/v1/files/content?${new URLSearchParams({ path, project_id: project, inline: String(inline) })}`
export const isFile = (v: unknown): v is string => typeof v === 'string' && /^(files|runs)\/.+\.\w{2,5}$/.test(v)
export const isPicture = (v: string) => /\.(png|jpe?g|gif|webp)$/i.test(v)
export const fileName = (path: string) => path.split('/').pop() ?? path
export const timezone = Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'
