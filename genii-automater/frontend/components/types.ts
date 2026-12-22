export type Level = 1 | 2 | 3 | 4
export type Json = unknown
export type Dict = Record<string, unknown>

export interface Me { user_id: string; name: string; email: string; role: string; organisation: string; scopes: string[] }

export interface NodeSpec {
  id: string; type: string; name: string; params: Dict
  retry?: { attempts: number; delay: number; backoff: number }
  timeout?: number | null
  on_error?: 'fail' | 'continue' | 'route'
  position?: { x: number; y: number } | null
  body?: Graph | null
}
export interface Edge { source: string; target: string; port: string }
export interface Graph { nodes: NodeSpec[]; edges: Edge[] }
export interface InputSpec {
  name: string; label: string; required: boolean; default: Json; description: string
  type: 'text' | 'number' | 'boolean' | 'date' | 'file' | 'files' | 'folder' | 'list' | 'object'
}
export interface Condition { left?: Json; op: string; right?: Json }
export interface Definition extends Graph {
  name: string; description: string; inputs: InputSpec[]; outputs: Dict
  completion: { description: string; check: Condition }[]
  timeout: number; concurrency: number
  schedule: { cron: string; timezone: string } | null
  trigger: { kind: 'folder' | 'email' | 'webhook'; config: Dict; input: string | null } | null
}

export interface Automation {
  id: string; name: string; description: string; instruction: string | null; version: number; enabled: boolean; plan_approved: boolean
  schedule: { cron: string; timezone: string } | null; next_run_at: string | null; trigger: Definition['trigger']
  last_run: { id: string; state: string; at: string } | null; runs: Record<string, number>
  project_id: string; default_inputs: Dict; manual_minutes: number | null; archived: boolean; created_at: string; updated_at: string
  definition?: Definition; plan?: Plan | null
}
export interface Version { version: number; note: string; created_by: string; created_at: string; definition: Definition }

export interface Plan {
  instruction: string; interpretation: string; applications: string[]
  sources: { name: string; label: string; required: boolean; value: Json; ready: boolean }[]
  actions: { id: string; title: string; application: string; level: Level; level_label: string; approval: boolean; repeated: boolean }[]
  outputs: string[]; completion: string[]; permission_level: Level; permission_label: string; estimated_seconds: number
  schedule: string | null; notes: string[]; similar: string[]; planned_by: string
  definition: Definition; default_inputs: Dict; manual_minutes: number | null
}

export interface Step {
  key: string; node_id: string; name: string; type: string; state: string; level: Level; application: string; attempts: number
  params: Dict | null; output: Dict | null; port: string | null; verification: { ok: boolean; checks: Check[] } | null
  error: { code: string; message: string } | null; progress: string | null; reversible: boolean
  started_at: string | null; finished_at: string | null; duration: number | null
}
export interface Check { description: string; ok: boolean; found?: Json; expected?: Json; detail?: string }
export interface Execution {
  id: string; automation_id: string; automation: string; version: number; state: string; trigger: string; test_mode: boolean
  inputs: Dict; outputs: Dict | null; completion: { ok: boolean; checks: Check[] } | null; error: { code: string; message: string } | null
  created_at: string; started_at: string | null; finished_at: string | null; active_seconds: number; elapsed_seconds: number
  control: string | null; run_as: string; project_id: string; output_dir: string
}
export interface ExecutionDetail extends Execution { steps: Step[]; approvals: Approval[]; definition: Definition }

export interface Approval {
  id: string; execution_id: string; automation: string; step_key: string; kind: 'approval' | 'input'; operation: string; level: Level
  title: string; state: string; preview: Dict; requested_by: string; created_at: string; expires_at: string | null
  decided_by: string | null; decided_at: string | null; reason: string | null; covers: string[]
}
export interface Question {
  name: string; label: string; type: string; required: boolean; options: { value: string; label: string }[]
  reason?: string; status?: string; found?: Json; help?: string; alternatives?: { value: Json; source?: string }[]
}

export interface NodeType {
  type: string; title: string; category: string; description: string; application: string; level: Level; level_label: string
  ports: string[]; outputs: Record<string, string>; reversible: boolean; schema: Schema
}
export interface Schema {
  type?: string; title?: string; description?: string; properties?: Record<string, Schema>; required?: string[]; items?: Schema
  enum?: string[]; const?: Json; anyOf?: Schema[]; default?: Json; $ref?: string; $defs?: Record<string, Schema>
  additionalProperties?: boolean | Schema; format?: string; writeOnly?: boolean; minimum?: number; maximum?: number
}
export interface Report {
  ok: boolean; level: number; level_label: string; approvals: { node: string; title?: string }[]; applications: string[]; estimated_seconds: number
  problems: { severity: string; node: string | null; field: string | null; message: string }[]
}
export interface Template { id: string; name: string; description: string; definition: Definition }

export interface Connector {
  id: string; name: string; kind: string; title: string; category: string; auth: string; status: string; status_detail: string
  tested: string; checked_at: string | null; config: Dict
}
export interface ConnectorKind {
  kind: string; title: string; category: string; auth: string; error_handling: string; rate_limit: string; tested: string; audit: string
  config_schema: Schema; operations: { name: string; level: Level; description: string }[]
}

/** One mapped value of a form, with where it came from. */
export interface Review {
  field: string; label: string; value: Json; status: string; confidence: number; source: string; reason: string; required: boolean; section?: string; record?: string
}
export interface DocumentRow {
  id: string; name: string; type: string; kind: string; status: string; confidence: number; data: Dict | null; execution_id: string | null; at: string
}
export interface FileEntry { name: string; path: string; folder: boolean; size: number | null; modified: number }
