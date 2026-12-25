import { useQuery } from '@tanstack/react-query'
import type { Overlay } from '../parts/SystemMap'
import type { Readings } from '../parts/Diagram'
import { useDesk } from '../state'
import { api } from './api'
import type { Component, Frames, Simulation, Values } from './types'

export type Reading = Overlay & Readings

export const useSimulation = (run?: string | null) => {
  const { modelId } = useDesk()
  return useQuery({ queryKey: ['simulation', modelId, run ?? ''], queryFn: () => api<Simulation>(`/control-centre/simulation?model_id=${modelId}${run ? `&run_id=${run}` : ''}`), enabled: Boolean(modelId) })
}

/** One hour of a dispatch. */
export function atFrame(f: Frames, i: number, all: Record<string, Component>): Reading {
  const pick = (o: Record<string, number[]>) => Object.fromEntries(Object.entries(o).map(([k, v]) => [k, v[i]]))
  return {
    power: pick(f.assets), loading: pick(f.loading), flow: pick(f.flow),
    soc: Object.fromEntries(Object.entries(f.soc).map(([k, v]) => [k, v[i] / Number(all[k]?.e_mwh ?? 1)])),
  }
}

/** The values of a power flow or a dispatch, ready for the map and the diagram. Null when the result has none. */
export function fromResult(data: Values, all: Record<string, Component>, i = 0): Reading | null {
  const buses = data.buses as Record<string, { vm_pu: number }> | undefined
  const branches = data.branches as Record<string, { loading_percent: number; p_from_mw: number }> | undefined
  if (buses && branches && Object.values(branches).some((b) => 'loading_percent' in b)) {
    const units = (data.units ?? {}) as Record<string, { p_mw: number } | number>
    return {
      volts: buses, loading: Object.fromEntries(Object.entries(branches).map(([k, b]) => [k, b.loading_percent])), flow: Object.fromEntries(Object.entries(branches).map(([k, b]) => [k, b.p_from_mw])),
      power: Object.fromEntries(Object.entries(units).map(([k, u]) => [k, typeof u === 'number' ? u : u.p_mw])),
    }
  }
  const p = data.p_mw as Record<string, number[]> | undefined
  if (p && Array.isArray(data.index)) {
    const mw = (data.branch_mw ?? {}) as Record<string, number[]>
    const limit = (data.branch_limit ?? {}) as Record<string, number>
    const soc = (data.soc_mwh ?? {}) as Record<string, number[]>
    return {
      power: Object.fromEntries(Object.entries(p).map(([k, v]) => [k, v[i]])), flow: Object.fromEntries(Object.entries(mw).map(([k, v]) => [k, v[i]])),
      loading: Object.fromEntries(Object.entries(mw).filter(([k]) => limit[k]).map(([k, v]) => [k, (100 * Math.abs(v[i])) / limit[k]])), soc: Object.fromEntries(Object.entries(soc).map(([k, v]) => [k, v[i] / Number(all[k]?.e_mwh ?? 1)])),
    }
  }
  return null
}

/** What a result says about one component, for the inspector. */
export function about(id: string | null, r: Reading | null | undefined): { label: string; value: unknown; unit?: string }[] {
  if (!id || !r) return []
  const out = []
  if (r.volts?.[id]) out.push({ label: 'Voltage', value: r.volts[id].vm_pu, unit: 'pu' })
  if (r.power?.[id] !== undefined) out.push({ label: 'Power', value: r.power[id], unit: 'MW' })
  if (r.flow?.[id] !== undefined) out.push({ label: 'Flow', value: r.flow[id], unit: 'MW' })
  if (r.loading?.[id] !== undefined) out.push({ label: 'Loading', value: r.loading[id], unit: '%' })
  if (r.soc?.[id] !== undefined) out.push({ label: 'State of charge', value: 100 * r.soc[id], unit: '%' })
  return out
}
