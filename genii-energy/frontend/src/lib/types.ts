export type Json = string | number | boolean | null | Json[] | { [k: string]: Json }
export type Values = Record<string, unknown>

export interface Schema {
  type?: string
  title?: string
  description?: string
  default?: unknown
  enum?: (string | number)[]
  const?: unknown
  anyOf?: Schema[]
  $ref?: string
  $defs?: Record<string, Schema>
  properties?: Record<string, Schema>
  required?: string[]
  items?: Schema
  minimum?: number
  maximum?: number
  exclusiveMinimum?: number
  exclusiveMaximum?: number
  minItems?: number
  maxLength?: number
  pattern?: string
  format?: string
  unit?: string
  primary?: boolean
  advanced?: boolean
}

export interface Component {
  id: string
  kind: string
  name: string
  status: string
  location: { lon: number; lat: number } | null
  provenance: { source: string; reference: string }
  assumed: Record<string, string>
  protection: Values | null
  tags: string[]
  notes: string
  [field: string]: unknown
}
export interface Operation { op: 'add' | 'update' | 'remove'; id?: string; kind?: string; values?: Values; cascade?: boolean }

export interface ModelRow { id: string; name: string; description: string; template: string | null; synthetic: boolean; archived: boolean; current_version: number; updated_at: string; maturity?: string; components?: number }
export interface Version { id: string; number: number; summary: string; maturity: string; meaning: string; author: string; created_at: string; digest: string; operation_count: number; document?: SystemDoc }
export interface SystemDoc { name: string; description: string; frequency_hz: number; base_mva: number; synthetic: boolean; components: Record<string, Component> }
export interface Opened { model: ModelRow; version: Version & { document: SystemDoc }; validation: { level: string; message: string; component: string | null }[]; review: { agent: string; level: string; text: string; component: string | null; study: string | null }[]; capacities: Record<string, number> }

export interface Kpi { key: string; label: string; value: number | string | null; unit: string; note: string; tone: 'neutral' | 'good' | 'warning' | 'critical' }
export interface Column { key: string; label: string; unit: string; limit: number | null }
export interface Table { key: string; title: string; columns: Column[]; rows: Values[]; note: string }
export interface Trace { key: string; label: string; values: (number | null)[]; style: 'line' | 'area' | 'bar' | 'step' | 'band_low' | 'band_high' | 'points' | 'limit'; stack: boolean }
export interface ChartData { key: string; title: string; x_label: string; x_unit: string; x: (string | number)[]; y_label: string; y_unit: string; traces: Trace[]; limits: { value: number; label: string }[]; note: string }
export interface Check { key: string; label: string; status: 'pass' | 'warning' | 'fail' | 'info'; detail: string; value: number | null; limit: number | null }
export interface Result { study: string; title: string; status: string; engine: { name: string; version: string; method: string }; summary: string; kpis: Kpi[]; tables: Table[]; charts: ChartData[]; checks: Check[]; assumptions: string[]; limitations: string[]; warnings: string[]; data: Values; inputs: Values; mode: string; synthetic: boolean; model_digest: string; started_at: string; seconds: number }

export interface Run { id: string; model_id: string | null; version: number | null; scenario_id: string | null; scenario?: string | null; message_id: string | null; demonstration_id: string | null; study: string; title: string; agent: string; inputs: Values; state: 'queued' | 'running' | 'done' | 'failed' | 'cancelled'; status: string; verdict: string; summary: string; engine: string; kpis: Kpi[]; error: string; seconds: number | null; created_at: string; finished_at: string | null }
export interface FullRun extends Run { result: Result | null; verdict_by_validation?: { status: string; reasons: string[]; usable: boolean; maturity: string }; next_steps?: NextStep[] }
export interface NextStep { sender: string; receiver: string; reason: string; study: string; instruction: string }

export interface Study { id: string; module: string; agent: string; title: string; description: string; needs_model: boolean; long: boolean; examples: string[]; input_schema: Schema }
export interface Agent { key: string; title: string; mission: string; studies: string[] }

export interface Me { user: { id: string; name: string; email: string; mfa: boolean }; organisation: { id: string; name: string; require_mfa: boolean; require_second_person: boolean }; organisations: { id: string; name: string; role: string }[]; role: string; permissions: string[]; next: 'mfa' | 'mfa_setup' | 'change_password' | null }

export interface Stage { number: number; name: string; status: string; summary: string; seconds: number }
export interface Message {
  id: string; conversation_id: string; text: string; state: string; stage: string; reply: string; model_id: string | null; version: number | null; run_ids: string[]; error: string; created_at: string; runs: Run[]
  detail: null | { interpreter: string; intent: string; changed: boolean; new_model: boolean; ok: boolean; stages: Stage[]; done: string[]; assumptions: { text: string; component: string | null; field: string | null }[]; questions: { text: string; component: string | null; field: string | null; suggestions: string[] }[]; problems: string[]; unused: string[]; operations: Operation[]; findings: { agent: string; level: string; text: string }[]; messages: { sender: string; receiver: string; reason: string }[]; next_steps: NextStep[]; answers: string[] }
}
export interface Conversation { id: string; title: string; model_id: string | null; updated_at: string }

export interface Frames {
  index: string[]; groups: Record<string, number[]>; demand: number[]; price: number[]; unserved: number[]; generation: number[]; renewables: number[]; nuclear: number[]; gas: number[]; battery: number[]; pumped: number[]; imports: number[]; exports: number[]
  electrolysis: number[]; hydrogen_kg_h: number[]; carbon_g_kwh: (number | null)[]; stored_mwh: number[]; storage_capacity_mwh: number; assets: Record<string, number[]>; soc: Record<string, number[]>; loading: Record<string, number[]>; flow: Record<string, number[]>; congested: number[]
}
export interface Simulation {
  mode: 'simulation'; model: ModelRow; synthetic: boolean; events: { id: string; at: string; level: string; text: string; run_id: string | null }[]; run: Run | null; stale: boolean; source: string; frames: Frames | null
  network: null | { run: Run; stale: boolean; buses: Record<string, { vm_pu: number; p_mw: number }>; branches: Record<string, { loading_percent: number; p_from_mw: number }>; kpis: Kpi[] }
  frequency: null | { run: Run; stale: boolean }
  forecast: null | { run: Run; stale: boolean; chart: ChartData | null }
}
export interface Measured { mode: string; at: string; connected: string[]; series: { id: string; name: string; quantity: string; unit: string; source: string; region: string; synthetic: boolean; value: number | null; at: string | null; age_minutes: number | null; points: [string, number | null][] }[] }
