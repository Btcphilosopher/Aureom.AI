-- Bank Polski · 0002 · customers, KYC state, secure messaging, service desk
CREATE TABLE crm.customers (
  id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  number          text NOT NULL UNIQUE,
  kind            text NOT NULL CHECK (kind IN ('INDIVIDUAL','COMPANY')),
  display_name    text NOT NULL,
  email           text,
  phone           text,
  street          text, city text, postcode text,
  country         char(2) NOT NULL DEFAULT 'PL',
  branch_id       bigint NOT NULL REFERENCES org.branches(id),
  manager_id      bigint REFERENCES org.employees(id),
  status          text NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE','DORMANT','CLOSED','ERASED')),
  -- KYC: a customer is created UNVERIFIED and can only become VERIFIED through an approved review.
  kyc_status      text NOT NULL DEFAULT 'UNVERIFIED' CHECK (kyc_status IN ('UNVERIFIED','IN_REVIEW','VERIFIED','REJECTED','EXPIRED')),
  kyc_verified_by bigint REFERENCES iam.users(id),
  kyc_verified_at timestamptz,
  kyc_next_review date,
  risk_class      text NOT NULL DEFAULT 'UNASSESSED' CHECK (risk_class IN ('UNASSESSED','LOW','MEDIUM','HIGH','PROHIBITED')),
  pep             boolean NOT NULL DEFAULT false,
  created_by      bigint REFERENCES iam.users(id),
  created_at      timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT kyc_verified_needs_evidence CHECK (kyc_status <> 'VERIFIED'
    OR (kyc_verified_by IS NOT NULL AND kyc_verified_at IS NOT NULL AND kyc_next_review IS NOT NULL
        AND risk_class NOT IN ('UNASSESSED','PROHIBITED')))
);
CREATE INDEX customers_name_trgm ON crm.customers USING gin (display_name gin_trgm_ops);
CREATE INDEX customers_kyc_idx ON crm.customers(kyc_status, kyc_next_review);
CREATE INDEX customers_branch_idx ON crm.customers(branch_id);
ALTER TABLE iam.users ADD CONSTRAINT users_customer_fk FOREIGN KEY (customer_id) REFERENCES crm.customers(id);
ALTER TABLE iam.approval_requests ADD CONSTRAINT approvals_customer_fk FOREIGN KEY (customer_id) REFERENCES crm.customers(id);
CREATE INDEX users_customer_idx ON iam.users(customer_id);

CREATE TABLE crm.individuals (
  customer_id    bigint PRIMARY KEY REFERENCES crm.customers(id),
  first_name     text NOT NULL,
  last_name      text NOT NULL,
  birth_date     date NOT NULL,
  pesel_enc      bytea,                -- AES-256-GCM envelope
  pesel_index    text UNIQUE,          -- keyed HMAC, for equality lookup only
  id_doc_type    text CHECK (id_doc_type IN ('ID_CARD','PASSPORT','RESIDENCE_CARD')),
  id_doc_enc     bytea,
  id_doc_expires date,
  nationality    char(2) NOT NULL DEFAULT 'PL',
  occupation     text,
  monthly_income numeric(20,2) CHECK (monthly_income >= 0),
  monthly_obligations numeric(20,2) NOT NULL DEFAULT 0 CHECK (monthly_obligations >= 0)
);
CREATE TABLE crm.companies (
  customer_id     bigint PRIMARY KEY REFERENCES crm.customers(id),
  legal_name      text NOT NULL,
  legal_form      text NOT NULL,
  krs             text UNIQUE CHECK (krs ~ '^\d{10}$'),
  nip             text NOT NULL UNIQUE CHECK (nip ~ '^\d{10}$'),
  regon           text UNIQUE CHECK (regon ~ '^(\d{9}|\d{14})$'),
  pkd             text,
  industry        text,
  incorporated_on date,
  employees       int CHECK (employees >= 0),
  annual_revenue  numeric(20,2) CHECK (annual_revenue >= 0)
);
CREATE TABLE crm.beneficial_owners (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  customer_id bigint NOT NULL REFERENCES crm.customers(id),
  full_name   text NOT NULL,
  nationality char(2) NOT NULL DEFAULT 'PL',
  share_pct   numeric(5,2) NOT NULL CHECK (share_pct > 0 AND share_pct <= 100),
  pep         boolean NOT NULL DEFAULT false
);
CREATE INDEX beneficial_owners_customer_idx ON crm.beneficial_owners(customer_id);
CREATE TABLE crm.financial_statements (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  customer_id  bigint NOT NULL REFERENCES crm.customers(id),
  fiscal_year  int NOT NULL,
  revenue      numeric(20,2) NOT NULL,
  ebitda       numeric(20,2) NOT NULL,
  net_profit   numeric(20,2) NOT NULL,
  total_assets numeric(20,2) NOT NULL,
  total_debt   numeric(20,2) NOT NULL,
  equity       numeric(20,2) NOT NULL,
  debt_service numeric(20,2) NOT NULL DEFAULT 0,
  UNIQUE (customer_id, fiscal_year)
);
CREATE TABLE crm.messages (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  customer_id bigint NOT NULL REFERENCES crm.customers(id),
  from_bank   boolean NOT NULL,
  author_id   bigint REFERENCES iam.users(id),
  subject     text NOT NULL,
  body        text NOT NULL,
  sent_at     timestamptz NOT NULL DEFAULT now(),
  read_at     timestamptz
);
CREATE INDEX messages_customer_idx ON crm.messages(customer_id, sent_at DESC);
CREATE TABLE crm.service_cases (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  customer_id bigint NOT NULL REFERENCES crm.customers(id),
  branch_id   bigint REFERENCES org.branches(id),
  category    text NOT NULL CHECK (category IN ('COMPLAINT','ENQUIRY','CARD','PAYMENT','LOAN','TECHNICAL')),
  subject     text NOT NULL,
  detail      text,
  status      text NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN','IN_PROGRESS','RESOLVED')),
  assigned_to bigint REFERENCES iam.users(id),
  due_on      date NOT NULL,             -- statutory complaint deadline is 30 days
  opened_at   timestamptz NOT NULL DEFAULT now(),
  resolved_at timestamptz,
  resolution  text
);
CREATE INDEX service_cases_open_idx ON crm.service_cases(status, due_on);
