import type { Component, Schema, Values } from './types'

export interface Plain extends Schema { optional: boolean }

/** Resolves references and "this or nothing" into one plain schema. */
export function plain(s: Schema, root: Schema): Plain {
  if (s.$ref) {
    const key = s.$ref.split('/').pop()!
    return plain({ ...root.$defs?.[key], ...s, $ref: undefined }, root)
  }
  if (s.anyOf) {
    const real = s.anyOf.filter((x) => x.type !== 'null')
    const optional = real.length < s.anyOf.length
    const open = real.find((x) => !x.const) ?? real[0]
    const { anyOf: _, ...rest } = s
    return { ...plain({ ...open, ...rest }, root), optional }
  }
  return { ...s, optional: false }
}

const BUS = ['bus', 'bus_from', 'bus_to', 'bus_hv', 'bus_lv', 'fault_bus']
const NODE = ['node', 'node_from', 'node_to']
const PLACE = ['source', 'sink']
/** Fields that name a component of the model, with the kinds they may name. */
export function names(field: string, study?: string, s?: Schema): string[] | null {
  if (s && s.type !== 'string') return null
  if (BUS.includes(field)) return ['bus']
  if (NODE.includes(field)) return ['hydrogen_node']
  if (field === 'substation') return ['substation']
  if (field === 'line') return ['line']
  if (!study) return null
  if (PLACE.includes(field)) return ['substation', 'bus']
  if (field === 'farm') return study === 'renewables.solar_farm' ? ['solar_farm'] : ['wind_farm']
  if (field === 'network') return ['distribution_network']
  if (field === 'battery') return ['storage']
  if (field === 'trip') return ['line', 'transformer']
  if (field === 'element') return ['line', 'transformer', 'generator', 'wind_farm', 'hvdc_link', 'storage']
  if (field === 'unit') return ['generator', 'wind_farm', 'solar_farm', 'external_grid', 'hvdc_link', 'storage']
  return null
}
export const choices = (kinds: string[], components: Record<string, Component> | undefined) => Object.values(components ?? {}).filter((c) => kinds.includes(c.kind)).sort((a, b) => a.name.localeCompare(b.name))

export function defaults(schema: Schema): Values {
  const out: Values = {}
  for (const [k, s] of Object.entries(schema.properties ?? {})) if (s.default !== undefined) out[k] = s.default
  return out
}

/** Only what differs from the defaults, so that a record says what was chosen. */
export function chosen(schema: Schema, values: Values): Values {
  const base = defaults(schema)
  return Object.fromEntries(Object.entries(values).filter(([k, v]) => k in (schema.properties ?? {}) && v !== undefined && JSON.stringify(v) !== JSON.stringify(base[k])))
}

export function problem(s: Plain, v: unknown, needed: boolean): string {
  if (v === undefined || v === null || v === '') return needed && !s.optional ? 'Needs a value' : ''
  if (s.type === 'number' || s.type === 'integer') {
    if (typeof v !== 'number' || Number.isNaN(v)) return 'Needs a number'
    if (s.type === 'integer' && !Number.isInteger(v)) return 'Needs a whole number'
    if (s.minimum !== undefined && v < s.minimum) return `At least ${s.minimum}`
    if (s.maximum !== undefined && v > s.maximum) return `At most ${s.maximum}`
    if (s.exclusiveMinimum !== undefined && v <= s.exclusiveMinimum) return `Above ${s.exclusiveMinimum}`
    if (s.exclusiveMaximum !== undefined && v >= s.exclusiveMaximum) return `Below ${s.exclusiveMaximum}`
  }
  if (typeof v === 'string' && s.pattern && !new RegExp(s.pattern).test(v)) return s.pattern.startsWith('^\\d{4}') ? 'A date such as 2030-01-14' : 'Not in the expected form'
  return ''
}

export function problems(schema: Schema, values: Values, skip: string[] = []): Record<string, string> {
  const out: Record<string, string> = {}
  for (const [k, raw] of Object.entries(schema.properties ?? {})) {
    if (skip.includes(k)) continue
    const said = problem(plain(raw, schema), values[k], (schema.required ?? []).includes(k) || ![undefined, null, ''].includes(raw.default as string))
    if (said) out[k] = said
  }
  return out
}
