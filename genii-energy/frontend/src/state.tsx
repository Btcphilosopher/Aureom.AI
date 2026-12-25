import { useMutation, useQuery } from '@tanstack/react-query'
import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from 'react'
import { api, client, useOpened } from './lib/api'
import type { Me, ModelRow, Opened, Operation, Run, Schema, Values } from './lib/types'
import { useComplain, useSay } from './parts/ui'

// --- Who is signed in ---

const Who = createContext<Me | null>(null)
export const SignedIn = Who.Provider
export const useMe = () => useContext(Who)!
export const useMay = (permission: string) => useMe().permissions.includes(permission)

// --- The open model, the chosen component and the conversation at the side ---

interface Desk {
  modelId: string | null
  open: (id: string | null) => void
  opened: Opened | undefined
  loading: boolean
  chosen: string | null
  choose: (id: string | null) => void
  dock: boolean
  setDock: (on: boolean) => void
  conversation: string | null
  setConversation: (id: string | null) => void
}
const DeskContext = createContext<Desk | null>(null)
export const useDesk = () => useContext(DeskContext)!

const stored = (key: string) => localStorage.getItem(`genii-energy.${key}`)
const store = (key: string, v: string | null) => (v === null ? localStorage.removeItem(`genii-energy.${key}`) : localStorage.setItem(`genii-energy.${key}`, v))

export function DeskProvider({ children }: { children: ReactNode }) {
  const [picked, setPicked] = useState<string | null>(() => stored('model'))
  const [chosen, choose] = useState<string | null>(null)
  const [dock, setDock] = useState(false)
  const [conversation, setTalk] = useState<string | null>(() => stored('conversation'))
  const list = useModels()
  const known = list.data?.some((m) => m.id === picked)
  const modelId = !list.data ? null : known ? picked : (list.data[0]?.id ?? null)
  const opened = useOpened(modelId)
  const open = useCallback((id: string | null) => {
    store('model', id)
    setPicked(id)
    choose(null)
  }, [])
  const setConversation = useCallback((id: string | null) => {
    store('conversation', id)
    setTalk(id)
  }, [])
  const desk = useMemo<Desk>(() => ({ modelId, open, opened: opened.data, loading: list.isLoading || opened.isLoading, chosen, choose, dock, setDock, conversation, setConversation }), [modelId, open, opened.data, opened.isLoading, list.isLoading, chosen, dock, conversation, setConversation])
  return <DeskContext value={desk}>{children}</DeskContext>
}

export const useModels = () => useQuery({ queryKey: ['models'], queryFn: () => api<ModelRow[]>('/models') })
export interface Catalogue { components: Record<string, Schema>; templates: { key: string; title: string; description: string }[]; roles: string[]; permissions: Record<string, string>; maturity: { key: string; meaning: string }[] }
export const useCatalogue = () => useQuery({ queryKey: ['catalogue'], queryFn: () => api<Catalogue>('/catalogue'), staleTime: Infinity })

export function useCreateModel() {
  const { open } = useDesk()
  const complain = useComplain()
  return useMutation({
    mutationFn: (body: { template?: string; name?: string }) => api<Opened>('/models', { body }),
    onSuccess: (m) => {
      client.setQueryData(['model', m.model.id], m)
      void client.invalidateQueries({ queryKey: ['models'] }).then(() => open(m.model.id))
    },
    onError: complain,
  })
}

/** Changes the open model. Every change makes a new version on the server; nothing is changed only on the screen. */
export function useChange() {
  const { opened, modelId } = useDesk()
  const complain = useComplain()
  const say = useSay()
  return useMutation({
    mutationFn: (x: { operations: Operation[]; summary: string }) => api<Opened>(`/models/${modelId}/operations`, { body: { base_version: opened!.version.number, ...x } }),
    onSuccess: (m, x) => {
      client.setQueryData(['model', m.model.id], m)
      for (const key of ['geojson', 'versions', 'simulation', 'models']) void client.invalidateQueries({ queryKey: [key] })
      say(`${x.summary}. Version ${m.version.number}`, 'good')
    },
    onError: (e) => {
      complain(e)
      void client.invalidateQueries({ queryKey: ['model', modelId] })
    },
  })
}
export function useUndo() {
  const { modelId } = useDesk()
  const complain = useComplain()
  const say = useSay()
  return useMutation({
    mutationFn: () => api<Opened>(`/models/${modelId}/undo`, { method: 'POST' }),
    onSuccess: (m) => {
      client.setQueryData(['model', m.model.id], m)
      for (const key of ['geojson', 'versions', 'simulation', 'models']) void client.invalidateQueries({ queryKey: [key] })
      say(`Undone. Version ${m.version.number} holds the earlier state`, 'good')
    },
    onError: complain,
  })
}

export function useStart(then?: (run: Run) => void) {
  const { modelId } = useDesk()
  const complain = useComplain()
  return useMutation({
    mutationFn: (x: { study: string; inputs?: Values }) => api<Run>('/runs', { body: { study: x.study, inputs: x.inputs ?? {}, model_id: modelId } }),
    onSuccess: (r) => {
      void client.invalidateQueries({ queryKey: ['runs'] })
      then?.(r)
    },
    onError: complain,
  })
}
