-- Bank Polski · 0001 · schemas, identity & access, organisation, audit trail
CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE SCHEMA iam;        -- Identity and Access Service
CREATE SCHEMA org;        -- branches, departments, employees
CREATE SCHEMA audit;      -- append-only audit trail
CREATE SCHEMA crm;        -- Customer Service
CREATE SCHEMA core;       -- Core Banking + Accounts Service
CREATE SCHEMA payments;   -- Payments Service
CREATE SCHEMA lending;    -- Lending Service
CREATE SCHEMA corporate;  -- trade finance, merchant banking
CREATE SCHEMA treasury;   -- Treasury Service
CREATE SCHEMA fx;         -- FX Service
CREATE SCHEMA invest;     -- Investment Service
CREATE SCHEMA risk;       -- Risk Service
CREATE SCHEMA compliance; -- Compliance Service
CREATE SCHEMA accounting; -- Accounting Service
CREATE SCHEMA reporting;  -- Reporting Service

-- Raised by triggers that protect append-only tables.
CREATE FUNCTION audit.reject_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION USING ERRCODE = 'BP001', MESSAGE = 'IMMUTABLE_RECORD',
    DETAIL = json_build_object('table', TG_TABLE_SCHEMA || '.' || TG_TABLE_NAME, 'operation', TG_OP)::text;
END $$;

-- ───────────────────────── identity & access ─────────────────────────
CREATE TABLE iam.permissions (
  code       text PRIMARY KEY CHECK (code ~ '^[a-z_]+\.[a-z_]+$'),
  name_en    text NOT NULL,
  name_pl    text NOT NULL
);
CREATE TABLE iam.roles (
  code       text PRIMARY KEY CHECK (code ~ '^[A-Z_]+$'),
  name_en    text NOT NULL,
  name_pl    text NOT NULL,
  audience   text NOT NULL DEFAULT 'STAFF' CHECK (audience IN ('STAFF','CUSTOMER','SYSTEM')),
  -- largest amount (PLN) that a holder may approve with a single vote
  approval_limit_pln numeric(20,2) NOT NULL DEFAULT 0 CHECK (approval_limit_pln >= 0)
);
CREATE TABLE iam.role_permissions (
  role_code       text NOT NULL REFERENCES iam.roles(code),
  permission_code text NOT NULL REFERENCES iam.permissions(code),
  PRIMARY KEY (role_code, permission_code)
);
CREATE TABLE iam.users (
  id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  username       text NOT NULL UNIQUE CHECK (username = lower(username)),
  display_name   text NOT NULL,
  kind           text NOT NULL CHECK (kind IN ('STAFF','CUSTOMER','SYSTEM')),
  customer_id    bigint,                       -- FK added in 0003
  password_hash  text,
  mfa_secret_enc bytea,                        -- envelope-encrypted TOTP secret
  mfa_enabled    boolean NOT NULL DEFAULT false,
  mfa_last_step  bigint,                       -- replay protection
  status         text NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE','LOCKED','DISABLED')),
  failed_logins  int NOT NULL DEFAULT 0,
  locked_until   timestamptz,
  locale         text NOT NULL DEFAULT 'pl' CHECK (locale IN ('en','pl')),
  last_login_at  timestamptz,
  created_at     timestamptz NOT NULL DEFAULT now(),
  CHECK (kind <> 'CUSTOMER' OR customer_id IS NOT NULL)
);
CREATE TABLE iam.user_roles (
  user_id    bigint NOT NULL REFERENCES iam.users(id),
  role_code  text   NOT NULL REFERENCES iam.roles(code),
  granted_by bigint REFERENCES iam.users(id),
  granted_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, role_code)
);
CREATE TABLE iam.sessions (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  token_hash    text NOT NULL UNIQUE,          -- sha256 of the bearer token; the token itself is never stored
  user_id       bigint NOT NULL REFERENCES iam.users(id),
  created_at    timestamptz NOT NULL DEFAULT now(),
  last_seen_at  timestamptz NOT NULL DEFAULT now(),
  expires_at    timestamptz NOT NULL,
  mfa_verified  boolean NOT NULL DEFAULT false,
  step_up_until timestamptz,                   -- recent MFA re-verification for sensitive operations
  ip            text,
  user_agent    text,
  revoked_at    timestamptz,
  revoked_by    bigint REFERENCES iam.users(id)
);
CREATE INDEX sessions_user_idx ON iam.sessions(user_id, created_at DESC);

-- Maker-checker workflow used by every sensitive operation in the bank.
CREATE TABLE iam.approval_requests (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  operation    text NOT NULL,
  scope        text NOT NULL DEFAULT 'BANK' CHECK (scope IN ('BANK','CUSTOMER')),
  customer_id  bigint,
  entity_type  text NOT NULL,
  entity_id    text NOT NULL,
  title        text NOT NULL,
  payload      jsonb NOT NULL DEFAULT '{}',
  amount_pln   numeric(20,2),
  permission   text NOT NULL REFERENCES iam.permissions(code),
  required     int  NOT NULL DEFAULT 1 CHECK (required BETWEEN 1 AND 5),
  status       text NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING','APPROVED','REJECTED','CANCELLED','EXPIRED')),
  requested_by bigint NOT NULL REFERENCES iam.users(id),
  requested_at timestamptz NOT NULL DEFAULT now(),
  decided_at   timestamptz,
  CHECK (scope = 'BANK' OR customer_id IS NOT NULL)
);
CREATE INDEX approval_pending_idx ON iam.approval_requests(status, scope, permission);
CREATE UNIQUE INDEX approval_one_open_idx ON iam.approval_requests(operation, entity_type, entity_id) WHERE status = 'PENDING';
CREATE TABLE iam.approval_votes (
  request_id bigint NOT NULL REFERENCES iam.approval_requests(id),
  user_id    bigint NOT NULL REFERENCES iam.users(id),
  decision   text NOT NULL CHECK (decision IN ('APPROVE','REJECT')),
  comment    text,
  voted_at   timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (request_id, user_id)
);
-- The four-eyes principle is enforced by the database, not only by the application.
CREATE FUNCTION iam.enforce_four_eyes() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF EXISTS (SELECT 1 FROM iam.approval_requests WHERE id = NEW.request_id AND requested_by = NEW.user_id) THEN
    RAISE EXCEPTION USING ERRCODE = 'BP001', MESSAGE = 'FOUR_EYES_VIOLATION';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER approval_four_eyes BEFORE INSERT OR UPDATE ON iam.approval_votes
  FOR EACH ROW EXECUTE FUNCTION iam.enforce_four_eyes();

-- ───────────────────────── audit trail ─────────────────────────
CREATE TABLE audit.records (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  audit_ref   uuid NOT NULL DEFAULT gen_random_uuid() UNIQUE,
  at          timestamptz NOT NULL DEFAULT clock_timestamp(),
  user_id     bigint,
  username    text,
  service     text NOT NULL,
  action      text NOT NULL,
  entity_type text,
  entity_id   text,
  details     jsonb NOT NULL DEFAULT '{}',
  ip          text,
  request_id  text,
  record_hash text NOT NULL DEFAULT ''
);
CREATE INDEX audit_entity_idx ON audit.records(entity_type, entity_id);
CREATE INDEX audit_at_idx ON audit.records(at DESC);
CREATE INDEX audit_user_idx ON audit.records(user_id, at DESC);
CREATE FUNCTION audit.hash_record() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  NEW.record_hash := encode(sha256(convert_to(concat_ws('|', NEW.audit_ref, extract(epoch FROM NEW.at), NEW.user_id,
    NEW.service, NEW.action, NEW.entity_type, NEW.entity_id, NEW.details::text), 'UTF8')), 'hex');
  RETURN NEW;
END $$;
CREATE TRIGGER audit_hash BEFORE INSERT ON audit.records FOR EACH ROW EXECUTE FUNCTION audit.hash_record();
CREATE TRIGGER audit_immutable BEFORE UPDATE OR DELETE ON audit.records FOR EACH ROW EXECUTE FUNCTION audit.reject_mutation();
CREATE TRIGGER audit_no_truncate BEFORE TRUNCATE ON audit.records FOR EACH STATEMENT EXECUTE FUNCTION audit.reject_mutation();

-- Transactional outbox: domain events relayed to the message queue by the worker.
CREATE TABLE audit.outbox (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  topic        text NOT NULL,
  key          text,
  payload      jsonb NOT NULL,
  created_at   timestamptz NOT NULL DEFAULT now(),
  published_at timestamptz
);
CREATE INDEX outbox_unpublished_idx ON audit.outbox(id) WHERE published_at IS NULL;

-- ───────────────────────── organisation ─────────────────────────
CREATE TABLE org.branches (
  id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  code       text NOT NULL UNIQUE,
  name       text NOT NULL,
  kind       text NOT NULL DEFAULT 'BRANCH' CHECK (kind IN ('HEAD_OFFICE','REGIONAL','BRANCH','CORPORATE_CENTRE')),
  voivodeship text NOT NULL,
  city       text NOT NULL,
  address    text NOT NULL,
  postcode   text NOT NULL CHECK (postcode ~ '^\d{2}-\d{3}$'),
  lat        numeric(8,5) NOT NULL CHECK (lat BETWEEN 49 AND 55),
  lon        numeric(8,5) NOT NULL CHECK (lon BETWEEN 14 AND 24.2),
  phone      text,
  opened_on  date NOT NULL,
  status     text NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN','SUSPENDED','CLOSED'))
);
CREATE TABLE org.departments (
  code    text PRIMARY KEY,
  name_en text NOT NULL,
  name_pl text NOT NULL
);
CREATE TABLE org.job_roles (
  code            text PRIMARY KEY,
  name_en         text NOT NULL,
  name_pl         text NOT NULL,
  department_code text NOT NULL REFERENCES org.departments(code),
  default_role    text REFERENCES iam.roles(code)
);
CREATE TABLE org.employees (
  id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  number          text NOT NULL UNIQUE,
  first_name      text NOT NULL,
  last_name       text NOT NULL,
  email           text NOT NULL UNIQUE,
  branch_id       bigint NOT NULL REFERENCES org.branches(id),
  job_role_code   text NOT NULL REFERENCES org.job_roles(code),
  manager_id      bigint REFERENCES org.employees(id),
  user_id         bigint UNIQUE REFERENCES iam.users(id),
  hired_on        date NOT NULL,
  left_on         date CHECK (left_on >= hired_on),
  status          text NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE','ON_LEAVE','LEFT'))
);
CREATE INDEX employees_branch_idx ON org.employees(branch_id);
CREATE INDEX employees_job_idx ON org.employees(job_role_code);
CREATE TABLE org.tasks (           -- operational workflow items
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  title       text NOT NULL,
  detail      text,
  department_code text NOT NULL REFERENCES org.departments(code),
  assignee_id bigint REFERENCES org.employees(id),
  priority    text NOT NULL DEFAULT 'NORMAL' CHECK (priority IN ('LOW','NORMAL','HIGH','CRITICAL')),
  status      text NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN','IN_PROGRESS','DONE','CANCELLED')),
  due_on      date,
  created_by  bigint REFERENCES iam.users(id),
  created_at  timestamptz NOT NULL DEFAULT now(),
  closed_at   timestamptz
);
CREATE INDEX tasks_open_idx ON org.tasks(status, department_code);
