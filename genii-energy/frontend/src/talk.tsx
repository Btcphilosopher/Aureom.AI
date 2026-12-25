import { useQuery } from '@tanstack/react-query'
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { api, client } from './lib/api'
import type { Conversation, Message } from './lib/types'
import { useDesk } from './state'
import { useComplain } from './parts/ui'

interface Talk {
  messages: Message[]
  busy: boolean
  loading: boolean
  send: (text: string) => void
}
const TalkContext = createContext<Talk | null>(null)
export const useTalk = () => useContext(TalkContext)!
export const useConversations = () => useQuery({ queryKey: ['conversations'], queryFn: () => api<Conversation[]>('/conversations') })

/** One conversation, usable from every page. It always speaks about the model that is open. */
export function TalkProvider({ children }: { children: ReactNode }) {
  const { modelId, open, conversation, setConversation, setDock } = useDesk()
  const complain = useComplain()
  const [sending, setSending] = useState(false)
  const list = useQuery({
    queryKey: ['messages', conversation], queryFn: () => api<Message[]>(`/conversations/${conversation}/messages`), enabled: Boolean(conversation),
    refetchInterval: (q) => (q.state.data?.some((m) => m.state === 'queued' || m.state === 'running') ? 1500 : false),
  })
  useEffect(() => {
    if (list.isError) setConversation(null)
  }, [list.isError, setConversation])
  const messages = useMemo(() => (conversation ? (list.data ?? []) : []), [conversation, list.data])
  const last = messages.at(-1)
  const busy = sending || last?.state === 'queued' || last?.state === 'running'

  // A new or changed model from the conversation becomes the open one.
  const followed = useRef<string | null>(null)
  const watched = useRef<string | null>(null)
  useEffect(() => {
    if (!last) return
    if (last.state === 'queued' || last.state === 'running') watched.current = last.id
    else if (watched.current === last.id && followed.current !== last.id) {
      followed.current = last.id
      if (last.model_id) {
        for (const key of ['models', 'geojson', 'versions', 'simulation', 'runs']) void client.invalidateQueries({ queryKey: [key] })
        void client.invalidateQueries({ queryKey: ['model', last.model_id] })
        if (last.model_id !== modelId) open(last.model_id)
      }
    }
  }, [last, modelId, open])

  const send = useCallback((text: string) => {
    if (!text.trim() || busy) return
    setSending(true)
    if (location.pathname !== '/genii') setDock(true)
    void (async () => {
      try {
        let id = conversation
        if (!id) id = (await api<Conversation>('/conversations', { body: { model_id: modelId, title: text.trim().slice(0, 80) } })).id
        else await api(`/conversations/${id}`, { method: 'PATCH', body: modelId ? { model_id: modelId } : { close_model: true } })
        const m = await api<Message>(`/conversations/${id}/messages`, { body: { text } })
        watched.current = m.id
        client.setQueryData<Message[]>(['messages', id], (old) => [...(old ?? []), m])
        setConversation(id)
        void client.invalidateQueries({ queryKey: ['conversations'] })
        void client.invalidateQueries({ queryKey: ['messages', id] })
      } catch (e) {
        complain(e)
      } finally {
        setSending(false)
      }
    })()
  }, [busy, conversation, modelId, setConversation, setDock, complain])

  return <TalkContext value={{ messages, busy, loading: list.isLoading && Boolean(conversation), send }}>{children}</TalkContext>
}
