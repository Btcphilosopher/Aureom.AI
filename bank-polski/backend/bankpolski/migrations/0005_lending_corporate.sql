-- Bank Polski · 0005 · credit applications, loans, collateral, provisions, trade finance
CREATE TABLE lending.products (
  code        text PRIMARY KEY,
  segment     text NOT NULL CHECK (segment IN ('CONSUMER','MORTGAGE','CORPORATE')),
  name_en     text NOT NULL,
  name_pl     text NOT NULL,
  gl_code     text NOT NULL REFERENCES core.gl_accounts(code),
  revolving   boolean NOT NULL DEFAULT false,
  secured     boolean NOT NULL DEFAULT false,
  base_index  text CHECK (base_index IN ('WIBOR3M','WIBOR6M','POLSTR','EURIBOR3M')),
  margin      numeric(9,6) NOT NULL,              -- margin over the index, or the full rate when fixed
  max_amount  numeric(20,2) NOT NULL,
  max_term    int NOT NULL,
  max_ltv     numeric(5,4),
  lgd         numeric(5,4) NOT NULL CHECK (lgd BETWEEN 0 AND 1),
  origination_fee numeric(7,6) NOT NULL DEFAULT 0
);
CREATE TABLE lending.index_rates (
  code      text NOT NULL,
  rate_date date NOT NULL,
  rate      numeric(9,6) NOT NULL,
  PRIMARY KEY (code, rate_date)
);
CREATE TABLE lending.applications (
  id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  reference       text NOT NULL UNIQUE,
  customer_id     bigint NOT NULL REFERENCES crm.customers(id),
  product_code    text NOT NULL REFERENCES lending.products(code),
  amount          numeric(20,2) NOT NULL CHECK (amount > 0),
  currency        char(3) NOT NULL DEFAULT 'PLN' REFERENCES core.currencies(code),
  term_months     int NOT NULL CHECK (term_months BETWEEN 1 AND 420),
  repayment_type  text NOT NULL DEFAULT 'ANNUITY' CHECK (repayment_type IN ('ANNUITY','DECREASING','BULLET')),
  grace_months    int NOT NULL DEFAULT 0 CHECK (grace_months >= 0),
  settlement_account_id bigint NOT NULL REFERENCES core.accounts(id),
  purpose         text NOT NULL,
  monthly_income  numeric(20,2) NOT NULL DEFAULT 0,       -- individuals
  monthly_obligations numeric(20,2) NOT NULL DEFAULT 0,
  annual_cash_flow numeric(20,2) NOT NULL DEFAULT 0,      -- companies (EBITDA)
  annual_debt_service numeric(20,2) NOT NULL DEFAULT 0,
  collateral_type text CHECK (collateral_type IN ('RESIDENTIAL','COMMERCIAL_PROPERTY','EQUIPMENT','RECEIVABLES','CASH','LAND')),
  collateral_value numeric(20,2) NOT NULL DEFAULT 0 CHECK (collateral_value >= 0),
  collateral_ref  text,                                   -- land and mortgage register number (KW)
  status          text NOT NULL DEFAULT 'SUBMITTED' CHECK (status IN ('SUBMITTED','ASSESSED','IN_APPROVAL','APPROVED','DECLINED','DISBURSED','WITHDRAWN')),
  decision_reason text,
  created_by      bigint REFERENCES iam.users(id),
  created_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX applications_status_idx ON lending.applications(status, id DESC);
CREATE INDEX applications_customer_idx ON lending.applications(customer_id);
CREATE TABLE lending.assessments (        -- advisory only: the credit decision is always taken by people
  id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  application_id bigint NOT NULL REFERENCES lending.applications(id),
  model_version  text NOT NULL,
  score          int NOT NULL CHECK (score BETWEEN 0 AND 1000),
  rating         text NOT NULL,
  pd             numeric(9,6) NOT NULL CHECK (pd BETWEEN 0 AND 1),
  metrics        jsonb NOT NULL,          -- dsti, dti, ltv, dscr, exposure …
  factors        jsonb NOT NULL,          -- every contribution to the score, for explanation to the customer
  breaches       jsonb NOT NULL,          -- policy rules not met
  recommendation text NOT NULL CHECK (recommendation IN ('APPROVE','REFER','DECLINE')),
  created_by     bigint REFERENCES iam.users(id),
  created_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX assessments_application_idx ON lending.assessments(application_id, id DESC);
CREATE TABLE lending.loans (
  id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  number         text NOT NULL UNIQUE,
  application_id bigint NOT NULL UNIQUE REFERENCES lending.applications(id),
  customer_id    bigint NOT NULL REFERENCES crm.customers(id),
  account_id     bigint NOT NULL UNIQUE REFERENCES core.accounts(id),  -- its ledger balance IS the outstanding principal
  settlement_account_id bigint NOT NULL REFERENCES core.accounts(id),
  product_code   text NOT NULL REFERENCES lending.products(code),
  principal      numeric(20,2) NOT NULL CHECK (principal > 0),
  currency       char(3) NOT NULL REFERENCES core.currencies(code),
  base_index     text,
  base_rate      numeric(9,6) NOT NULL DEFAULT 0,
  margin         numeric(9,6) NOT NULL,
  annual_rate    numeric(9,6) NOT NULL CHECK (annual_rate >= 0),
  term_months    int NOT NULL,
  repayment_type text NOT NULL,
  start_date     date NOT NULL,
  maturity_date  date NOT NULL,
  collateral_type  text,
  collateral_value numeric(20,2) NOT NULL DEFAULT 0,
  collateral_ref   text,
  status         text NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE','REPAID','WRITTEN_OFF','RESTRUCTURED')),
  days_past_due  int NOT NULL DEFAULT 0,
  stage          int NOT NULL DEFAULT 1 CHECK (stage IN (1,2,3)),
  origination_pd numeric(9,6) NOT NULL,
  current_pd     numeric(9,6) NOT NULL,
  interest_accrued numeric(20,8) NOT NULL DEFAULT 0   -- accrued since the last due date; posted via gl_accrual_state
);
CREATE INDEX loans_customer_idx ON lending.loans(customer_id);
CREATE INDEX loans_status_idx ON lending.loans(status, days_past_due);
CREATE TABLE lending.schedule (
  loan_id        bigint NOT NULL REFERENCES lending.loans(id),
  no             int NOT NULL,
  period_from    date NOT NULL,
  due_date       date NOT NULL,
  opening        numeric(20,2) NOT NULL,
  principal      numeric(20,2) NOT NULL CHECK (principal >= 0),
  interest       numeric(20,2) NOT NULL CHECK (interest >= 0),
  closing        numeric(20,2) NOT NULL CHECK (closing >= 0),
  paid_principal numeric(20,2) NOT NULL DEFAULT 0,
  paid_interest  numeric(20,2) NOT NULL DEFAULT 0,
  paid_on        date,
  status         text NOT NULL DEFAULT 'DUE' CHECK (status IN ('DUE','PARTIAL','PAID','OVERDUE')),
  PRIMARY KEY (loan_id, no),
  CHECK (closing = opening - principal),
  CHECK (paid_principal <= principal AND paid_interest <= interest)
);
CREATE INDEX schedule_due_idx ON lending.schedule(due_date) WHERE status <> 'PAID';
CREATE TABLE lending.provisions (
  loan_id   bigint NOT NULL REFERENCES lending.loans(id),
  run_date  date NOT NULL,
  stage     int NOT NULL,
  pd        numeric(9,6) NOT NULL,
  lgd       numeric(9,6) NOT NULL,
  ead       numeric(20,2) NOT NULL,
  ecl       numeric(20,2) NOT NULL CHECK (ecl >= 0),
  ecl_pln   numeric(20,2) NOT NULL CHECK (ecl_pln >= 0),
  PRIMARY KEY (loan_id, run_date)
);
CREATE INDEX provisions_date_idx ON lending.provisions(run_date);

-- ───────────────────────── corporate banking ─────────────────────────
CREATE TABLE corporate.trade_instruments (
  id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  reference      text NOT NULL UNIQUE,
  kind           text NOT NULL CHECK (kind IN ('LETTER_OF_CREDIT','GUARANTEE','INVOICE_FINANCING')),
  customer_id    bigint NOT NULL REFERENCES crm.customers(id),
  account_id     bigint NOT NULL REFERENCES core.accounts(id),
  counterparty   text NOT NULL,
  counterparty_country char(2) NOT NULL,
  amount         numeric(20,2) NOT NULL CHECK (amount > 0),
  currency       char(3) NOT NULL REFERENCES core.currencies(code),
  advance_pct    numeric(5,4) CHECK (advance_pct > 0 AND advance_pct <= 1),   -- invoice financing
  fee_rate       numeric(7,6) NOT NULL DEFAULT 0.005,
  issued_on      date,
  expires_on     date NOT NULL,
  terms          text,
  status         text NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT','IN_APPROVAL','ISSUED','DOCUMENTS_PRESENTED','PAID','EXPIRED','REJECTED')),
  journal_id     bigint REFERENCES core.journals(id),
  created_by     bigint REFERENCES iam.users(id),
  created_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX trade_customer_idx ON corporate.trade_instruments(customer_id);
CREATE TABLE corporate.merchant_mandates (    -- merchant banking: advisory and principal participation
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  customer_id  bigint NOT NULL REFERENCES crm.customers(id),
  kind         text NOT NULL CHECK (kind IN ('M_AND_A_ADVISORY','EQUITY_PARTICIPATION','MEZZANINE','CAPITAL_RAISING')),
  title        text NOT NULL,
  value_pln    numeric(20,2) NOT NULL CHECK (value_pln > 0),
  fee_pct      numeric(7,6) NOT NULL DEFAULT 0.01,
  stage        text NOT NULL DEFAULT 'ORIGINATION' CHECK (stage IN ('ORIGINATION','DUE_DILIGENCE','DEAL_STRUCTURING','EXECUTION','CLOSED','ABANDONED')),
  probability  numeric(4,3) NOT NULL DEFAULT 0.3 CHECK (probability BETWEEN 0 AND 1),
  target_close date,
  created_at   timestamptz NOT NULL DEFAULT now()
);
