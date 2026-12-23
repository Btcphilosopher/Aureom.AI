-- Bank Polski · 0008 · periods, payables/receivables, reconciliation, snapshots, reports
CREATE TABLE accounting.periods (
  id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  code       text NOT NULL UNIQUE,                  -- 2026-11
  starts_on  date NOT NULL UNIQUE,
  ends_on    date NOT NULL CHECK (ends_on >= starts_on),
  status     text NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN','CLOSED')),
  checklist  jsonb NOT NULL DEFAULT '{}',
  closed_by  bigint REFERENCES iam.users(id),
  closed_at  timestamptz
);
-- Nothing is posted into a closed period.
CREATE FUNCTION accounting.guard_period() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF EXISTS (SELECT 1 FROM accounting.periods WHERE status = 'CLOSED' AND NEW.booking_date BETWEEN starts_on AND ends_on) THEN
    RAISE EXCEPTION USING ERRCODE = 'BP001', MESSAGE = 'PERIOD_CLOSED';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER journals_guard_period BEFORE INSERT ON core.journals FOR EACH ROW EXECUTE FUNCTION accounting.guard_period();

CREATE TABLE accounting.daily_balances (           -- end-of-day snapshot per GL account and currency
  snapshot_date date NOT NULL,
  gl_code       text NOT NULL REFERENCES core.gl_accounts(code),
  currency      char(3) NOT NULL REFERENCES core.currencies(code),
  balance       numeric(24,2) NOT NULL,            -- in the account's normal side
  balance_pln   numeric(32,10) NOT NULL,           -- unrounded, so that a snapshot balances exactly
  PRIMARY KEY (snapshot_date, gl_code, currency)
);
CREATE TABLE accounting.invoices (                 -- payables and receivables
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  kind         text NOT NULL CHECK (kind IN ('PAYABLE','RECEIVABLE')),
  number       text NOT NULL,
  party        text NOT NULL,
  party_nip    text CHECK (party_nip ~ '^\d{10}$'),
  party_iban   text,
  gl_code      text NOT NULL REFERENCES core.gl_accounts(code),
  net          numeric(20,2) NOT NULL CHECK (net > 0),
  vat          numeric(20,2) NOT NULL DEFAULT 0 CHECK (vat >= 0),
  gross        numeric(20,2) GENERATED ALWAYS AS (net + vat) STORED,
  issued_on    date NOT NULL,
  due_on       date NOT NULL,
  description  text NOT NULL,
  status       text NOT NULL DEFAULT 'IN_APPROVAL' CHECK (status IN ('IN_APPROVAL','POSTED','PAID','REJECTED')),
  journal_id   bigint REFERENCES core.journals(id),
  paid_journal_id bigint REFERENCES core.journals(id),
  created_by   bigint REFERENCES iam.users(id),
  created_at   timestamptz NOT NULL DEFAULT now(),
  UNIQUE (kind, party_nip, number)
);
CREATE INDEX invoices_due_idx ON accounting.invoices(status, due_on);
CREATE TABLE accounting.adjustments (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  reason       text NOT NULL CHECK (length(reason) >= 10),
  entries      jsonb NOT NULL,
  reverses     bigint REFERENCES core.journals(id),
  status       text NOT NULL DEFAULT 'IN_APPROVAL' CHECK (status IN ('IN_APPROVAL','POSTED','REJECTED')),
  journal_id   bigint REFERENCES core.journals(id),
  created_by   bigint NOT NULL REFERENCES iam.users(id),
  created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE accounting.external_statements (      -- statements of the bank's own accounts at NBP and correspondents
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  account_id  bigint NOT NULL REFERENCES core.accounts(id),
  statement_date date NOT NULL,
  closing     numeric(20,2) NOT NULL,
  imported_by bigint REFERENCES iam.users(id),
  imported_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (account_id, statement_date)
);
CREATE TABLE accounting.statement_lines (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  statement_id bigint NOT NULL REFERENCES accounting.external_statements(id),
  amount       numeric(20,2) NOT NULL CHECK (amount <> 0),     -- positive increases our balance
  reference    text NOT NULL,
  description  text,
  matched_entry_id bigint UNIQUE REFERENCES core.entries(id),
  status       text NOT NULL DEFAULT 'UNMATCHED' CHECK (status IN ('UNMATCHED','MATCHED','EXPLAINED')),
  note         text
);
CREATE INDEX statement_lines_idx ON accounting.statement_lines(statement_id, status);
CREATE TABLE reporting.reports (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  code        text NOT NULL,
  frequency   text NOT NULL CHECK (frequency IN ('DAILY','MONTHLY','QUARTERLY','ANNUAL','AD_HOC')),
  period_from date NOT NULL,
  period_to   date NOT NULL,
  content     jsonb NOT NULL,
  created_at  timestamptz NOT NULL DEFAULT now(),
  UNIQUE (code, frequency, period_to)
);
