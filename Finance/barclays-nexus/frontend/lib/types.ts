// Types mirror the FastAPI response models (backend/nexus/**/schemas.py and routers).
// Decimals arrive as strings and are never converted to floats for storage — only for display.

export type Decimal = string;

export interface Problem {
  type?: string;
  title?: string;
  status: number;
  code: string;
  detail: string;
  instance?: string;
  request_id?: string | null;
  blockers?: string[];
  conflicts?: string[];
  required?: string[];
  current_row_version?: number;
  errors?: { loc: (string | number)[]; msg: string; type: string }[];
}

export interface Me {
  id: string;
  username: string;
  email: string;
  full_name: string;
  job_title: string | null;
  desk_id: string | null;
  desk_code: string | null;
  region: string | null;
  roles: string[];
  permissions: string[];
  mfa_enabled: boolean;
  session_expires_at: string;
  csrf_token: string;
}

export interface NavSection {
  key: string;
  label: string;
  path: string;
  group: string;
  permission: string;
  phase: number;
  status: "available" | "partial" | "planned";
  summary: string;
}

export interface Navigation {
  sections: NavSection[];
  records: NavSection[];
}

export interface SystemInfo {
  app_name: string;
  version: string;
  environment: string;
  data_mode: string;
  server_time: string;
  mfa_enforced: boolean;
  notice: string;
}

export interface LoginResponse {
  token: string;
  csrf_token: string;
  mfa_required: boolean;
  expires_at: string;
}

export interface SearchHit {
  kind: "client" | "transaction" | "approval" | "user";
  id: string;
  reference: string;
  title: string;
  subtitle: string;
  link: string;
}

export type SearchResults = Partial<Record<SearchHit["kind"], SearchHit[]>>;

export interface Desk {
  id: string;
  code: string;
  name: string;
  asset_class: string;
  region: string;
}

export interface Currency {
  code: string;
  name: string;
  minor_units: number;
}

export interface NotificationItem {
  id: string;
  severity: "INFO" | "ACTION" | "WARNING" | "CRITICAL";
  category: string;
  title: string;
  body: string | null;
  link: string | null;
  resource_type: string | null;
  resource_ref: string | null;
  created_at: string;
  read_at: string | null;
}

export interface NotificationList {
  unread: number;
  items: NotificationItem[];
}

// --- Clients -------------------------------------------------------------------------------------------------

export interface ClientSummary {
  id: string;
  reference: string;
  legal_name: string;
  short_name: string | null;
  lei: string | null;
  country_of_incorporation: string;
  industry_sector: string;
  client_type: string;
  status: string;
  kyc_status: string;
  kyc_review_due: string | null;
  risk_classification: string;
  internal_credit_rating: string | null;
  relationship_manager_id: string | null;
  relationship_manager_name: string | null;
  is_restricted: boolean;
  is_synthetic: boolean;
}

export interface ClientDetail extends ClientSummary {
  registration_number: string | null;
  registered_address: string | null;
  parent_id: string | null;
  parent_name: string | null;
  notes: string | null;
  created_at: string;
  updated_at: string;
  row_version: number;
}

export interface Page<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
}

// --- Transaction Record --------------------------------------------------------------------------------------

export interface TransactionSummary {
  id: string;
  reference: string;
  title: string;
  client_id: string;
  client_name: string;
  client_reference: string;
  desk_id: string;
  desk_code: string;
  owner_id: string;
  owner_name: string;
  product_family: string;
  product_type: string;
  stage: string;
  version: number;
  row_version: number;
  notional: Decimal | null;
  currency: string | null;
  effective_date: string | null;
  maturity_date: string | null;
  trade_date: string | null;
  indicative_revenue: Decimal | null;
  indicative_revenue_currency: string | null;
  created_at: string;
  updated_at: string;
  stage_entered_at: string;
  is_synthetic: boolean;
}

export interface TransitionOption {
  target: string;
  label: string;
  kind: "forward" | "back" | "cancel" | "post_trade";
  permitted: boolean;
  allowed: boolean;
  blockers: string[];
  requires_reason: boolean;
  requires_trade_date: boolean;
  required_permission: string;
}

export interface TransactionEvent {
  sequence: number;
  event_type: string;
  from_stage: string | null;
  to_stage: string | null;
  version: number;
  actor_name: string | null;
  occurred_at: string;
  summary: string;
  data: Record<string, unknown>;
}

export interface ClientBrief {
  id: string;
  reference: string;
  legal_name: string;
  status: string;
  kyc_status: string;
  risk_classification: string;
  internal_credit_rating: string | null;
  country_of_incorporation: string;
}

export interface TransactionDetail extends TransactionSummary {
  description: string | null;
  terms: Record<string, unknown>;
  closure_reason: string | null;
  client: ClientBrief;
  events: TransactionEvent[];
  transitions: TransitionOption[];
  can_amend: boolean;
  terms_locked_reason: string | null;
  lifecycle: string[];
}

// --- Approvals -----------------------------------------------------------------------------------------------

export interface Approval {
  id: string;
  reference: string;
  approval_type: "RISK" | "CREDIT" | "LEGAL" | "COMPLIANCE";
  subject_type: string;
  subject_id: string;
  subject_ref: string;
  subject_version: number;
  status: "PENDING" | "APPROVED" | "REJECTED" | "SUPERSEDED" | "WITHDRAWN";
  summary: string;
  context: Record<string, unknown>;
  requested_by: string;
  requested_by_name: string | null;
  requested_at: string;
  due_by: string | null;
  overdue: boolean;
  decided_by: string | null;
  decided_by_name: string | null;
  decided_at: string | null;
  decision_comment: string | null;
  closed_reason: string | null;
  can_decide: boolean;
  blockers: string[];
}

// --- Directory / admin / audit -------------------------------------------------------------------------------

/** GET /api/v1/directory/users — active staff for pickers; no contact, credential or lock details. */
export interface DirectoryEntry {
  id: string;
  username: string;
  full_name: string;
  job_title: string | null;
  desk_code: string | null;
  roles: string[];
}

export const COVERAGE_ROLES = ["RELATIONSHIP_MANAGER", "SALES"];

export interface UserOut {
  id: string;
  username: string;
  email: string;
  full_name: string;
  job_title: string | null;
  desk_id: string | null;
  region: string | null;
  is_active: boolean;
  is_synthetic: boolean;
  mfa_enabled: boolean;
  last_login_at: string | null;
  locked_until: string | null;
  roles: string[];
}

export interface RoleOut {
  code: string;
  name: string;
  description: string;
  permissions: string[];
}

export interface PermissionOut {
  code: string;
  category: string;
  description: string;
}

export interface AuditEvent {
  id: number;
  occurred_at: string;
  actor_username: string | null;
  action: string;
  resource_type: string;
  resource_id: string | null;
  resource_ref: string | null;
  outcome: "SUCCESS" | "DENIED" | "FAILURE";
  ip: string | null;
  request_id: string | null;
  details: Record<string, unknown>;
  hash: string;
  prev_hash: string;
}

export interface AuditVerify {
  valid: boolean;
  events_checked: number;
  head_hash: string;
  first_invalid_id: number | null;
  problem: string | null;
  verified_at: string;
}

// --- Dashboard -----------------------------------------------------------------------------------------------

export interface DashboardAlert {
  severity: "CRITICAL" | "WARNING" | "ACTION" | "INFO";
  code: string;
  title: string;
  detail: string;
  link: string | null;
}

export interface ExecutiveDashboard {
  as_of: string;
  data_mode: string;
  fx_reference: { as_of: string | null; source: string | null; note: string };
  kpis: {
    pipeline_count: number;
    pipeline_notional_gbp: Decimal;
    live_count: number;
    live_notional_gbp: Decimal;
    active_counterparties: number;
    clients_total: number;
    clients_active: number;
    clients_onboarding: number;
    pending_approvals: number;
    my_actionable_approvals: number;
    overdue_approvals: number;
    estimated_pipeline_revenue_gbp: Decimal;
    estimated_live_revenue_gbp: Decimal;
  };
  revenue_note: string;
  pipeline_by_stage: { stage: string; count: number; notional_gbp: Decimal }[];
  by_product_family: { product_family: string; count: number; pipeline_gbp: Decimal; live_gbp: Decimal }[];
  by_desk: { desk: string; count: number; pipeline_gbp: Decimal; live_gbp: Decimal }[];
  live_by_currency: { currency: string; notional_gbp: Decimal }[];
  monthly: { month: string; originated: number; executed: number; executed_gbp: Decimal }[];
  upcoming_maturities: {
    reference: string;
    title: string;
    client: string;
    maturity_date: string;
    days: number;
    notional: Decimal | null;
    currency: string | null;
    notional_gbp: Decimal | null;
  }[];
  approval_queue: {
    id: string;
    reference: string;
    approval_type: string;
    subject_ref: string;
    summary: string;
    requested_at: string;
    age_hours: number;
    overdue: boolean;
    actionable: boolean;
  }[];
  approvals_by_type: Record<string, number>;
  alerts: DashboardAlert[];
  recent_activity: {
    reference: string;
    title: string;
    event_type: string;
    summary: string;
    actor: string | null;
    occurred_at: string;
    to_stage: string | null;
  }[];
  unavailable: { panel: string; phase: number; module: string }[];
}

// --- Realtime ------------------------------------------------------------------------------------------------

export interface NexusEvent {
  event_id?: string;
  event_type: string;
  aggregate_type?: string;
  aggregate_id?: string;
  occurred_at?: string;
  payload: Record<string, unknown>;
}
