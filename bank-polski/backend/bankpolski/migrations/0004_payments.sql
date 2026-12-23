-- Bank Polski · 0004 · payments, standing orders, direct debits, bulk files, rail messages
CREATE TABLE payments.banks (               -- directory used for routing and BIC lookup
  bic       text PRIMARY KEY CHECK (bic ~ '^[A-Z]{6}[A-Z0-9]{2}([A-Z0-9]{3})?$'),
  name      text NOT NULL,
  country   char(2) NOT NULL,
  sort_prefix text,                         -- leading digits of the Polish sort code
  sepa      boolean NOT NULL DEFAULT false,
  express_elixir boolean NOT NULL DEFAULT false
);
CREATE UNIQUE INDEX banks_prefix_idx ON payments.banks(sort_prefix) WHERE sort_prefix IS NOT NULL;

CREATE TABLE payments.batches (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  reference    text NOT NULL UNIQUE,
  kind         text NOT NULL CHECK (kind IN ('BULK','SALARY')),
  account_id   bigint NOT NULL REFERENCES core.accounts(id),
  item_count   int NOT NULL CHECK (item_count > 0),
  total_amount numeric(20,2) NOT NULL CHECK (total_amount > 0),
  currency     char(3) NOT NULL REFERENCES core.currencies(code),
  status       text NOT NULL DEFAULT 'PENDING_APPROVAL' CHECK (status IN ('PENDING_APPROVAL','PROCESSING','COMPLETED','PARTIAL','REJECTED')),
  file_hash    text NOT NULL,
  created_by   bigint NOT NULL REFERENCES iam.users(id),
  created_at   timestamptz NOT NULL DEFAULT now(),
  UNIQUE (account_id, file_hash)            -- the same file cannot be submitted twice
);
CREATE TABLE payments.standing_orders (
  id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  account_id    bigint NOT NULL REFERENCES core.accounts(id),
  creditor_name text NOT NULL,
  creditor_iban text NOT NULL,
  amount        numeric(20,2) NOT NULL CHECK (amount > 0),
  currency      char(3) NOT NULL DEFAULT 'PLN' REFERENCES core.currencies(code),
  title         text NOT NULL,
  frequency     text NOT NULL CHECK (frequency IN ('WEEKLY','MONTHLY','QUARTERLY','YEARLY')),
  start_on      date NOT NULL,
  next_run      date NOT NULL,
  runs          int NOT NULL DEFAULT 0,
  end_on        date CHECK (end_on >= start_on),
  status        text NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE','PAUSED','ENDED')),
  created_by    bigint REFERENCES iam.users(id),
  created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX standing_due_idx ON payments.standing_orders(next_run) WHERE status = 'ACTIVE';
CREATE TABLE payments.mandates (            -- polecenie zapłaty: consent of the debtor to be debited
  id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  reference     text NOT NULL UNIQUE,
  account_id    bigint NOT NULL REFERENCES core.accounts(id),
  creditor_name text NOT NULL,
  creditor_nip  text NOT NULL CHECK (creditor_nip ~ '^\d{10}$'),
  creditor_iban text NOT NULL,
  max_amount    numeric(20,2) CHECK (max_amount > 0),
  signed_on     date NOT NULL,
  status        text NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE','REVOKED')),
  UNIQUE (account_id, creditor_nip, reference)
);
CREATE INDEX mandates_account_idx ON payments.mandates(account_id);

CREATE SEQUENCE payments.reference_seq;
CREATE TABLE payments.payments (
  id                 bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  reference          text NOT NULL UNIQUE,
  direction          text NOT NULL CHECK (direction IN ('OUT','IN','INTERNAL')),
  kind               text NOT NULL CHECK (kind IN ('TRANSFER','TAX','SOCIAL_INSURANCE','SALARY','STANDING_ORDER','DIRECT_DEBIT','BLIK_P2P','BLIK_CODE')),
  rail               text NOT NULL CHECK (rail IN ('INTERNAL','ELIXIR','EXPRESS_ELIXIR','BLIK','SEPA','SWIFT','TARGET','SORBNET')),
  status             text NOT NULL CHECK (status IN ('PENDING_APPROVAL','HELD','SCHEDULED','ACCEPTED','SENT','SETTLED','REJECTED','FAILED','RETURNED','CANCELLED')),
  debtor_account_id  bigint REFERENCES core.accounts(id),
  creditor_account_id bigint REFERENCES core.accounts(id),
  debtor_name        text NOT NULL,
  debtor_iban        text,
  creditor_name      text NOT NULL,
  creditor_iban      text,
  creditor_bic       text,
  creditor_country   char(2),
  amount             numeric(20,2) NOT NULL CHECK (amount > 0),
  currency           char(3) NOT NULL REFERENCES core.currencies(code),
  debit_amount       numeric(20,2),
  debit_currency     char(3) REFERENCES core.currencies(code),
  fx_rate            numeric(18,8),
  fee                numeric(20,2) NOT NULL DEFAULT 0 CHECK (fee >= 0),
  charge_bearer      text NOT NULL DEFAULT 'SHA' CHECK (charge_bearer IN ('SHA','OUR','BEN')),
  title              text NOT NULL CHECK (length(title) <= 140),
  execute_on         date NOT NULL,
  extra              jsonb NOT NULL DEFAULT '{}',        -- tax form, period, BLIK alias …
  batch_id           bigint REFERENCES payments.batches(id),
  standing_order_id  bigint REFERENCES payments.standing_orders(id),
  mandate_id         bigint REFERENCES payments.mandates(id),
  failure_code       text,
  rail_reference     text,
  journal_id         bigint REFERENCES core.journals(id),
  settlement_journal_id bigint REFERENCES core.journals(id),
  idempotency_key    text NOT NULL UNIQUE,
  created_by         bigint REFERENCES iam.users(id),
  created_at         timestamptz NOT NULL DEFAULT now(),
  accepted_at        timestamptz,
  completed_at       timestamptz,
  booked_on          date,
  CHECK (direction = 'IN' OR debtor_account_id IS NOT NULL),
  CHECK (status NOT IN ('ACCEPTED','SENT','SETTLED') OR journal_id IS NOT NULL)   -- no payment advances without ledger entries
);
CREATE INDEX payments_status_idx ON payments.payments(status, execute_on);
CREATE INDEX payments_debtor_idx ON payments.payments(debtor_account_id, id DESC);
CREATE INDEX payments_creditor_idx ON payments.payments(creditor_account_id, id DESC);
CREATE INDEX payments_booked_idx ON payments.payments(booked_on, rail);
CREATE INDEX payments_batch_idx ON payments.payments(batch_id) WHERE batch_id IS NOT NULL;
CREATE TABLE payments.events (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  payment_id  bigint NOT NULL REFERENCES payments.payments(id),
  from_status text,
  to_status   text NOT NULL,
  detail      text,
  user_id     bigint REFERENCES iam.users(id),
  at          timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX payment_events_idx ON payments.events(payment_id, id);
CREATE TRIGGER payment_events_immutable BEFORE UPDATE OR DELETE ON payments.events FOR EACH ROW EXECUTE FUNCTION audit.reject_mutation();
CREATE TABLE payments.messages (            -- exact message exchanged with the rail
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  payment_id  bigint NOT NULL REFERENCES payments.payments(id),
  rail        text NOT NULL,
  format      text NOT NULL,
  direction   text NOT NULL CHECK (direction IN ('OUT','IN')),
  body        text NOT NULL,
  at          timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX payment_messages_idx ON payments.messages(payment_id);
CREATE TABLE payments.approval_policies (    -- a company's own signing rules
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  customer_id bigint NOT NULL REFERENCES crm.customers(id),
  from_amount_pln numeric(20,2) NOT NULL CHECK (from_amount_pln >= 0),
  approvals   int NOT NULL CHECK (approvals BETWEEN 0 AND 5),
  UNIQUE (customer_id, from_amount_pln)
);
CREATE TABLE payments.blik_codes (
  code       char(6) NOT NULL,
  account_id bigint NOT NULL REFERENCES core.accounts(id),
  issued_at  timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz NOT NULL,
  used_at    timestamptz,
  PRIMARY KEY (code, issued_at)
);
CREATE TABLE payments.blik_aliases (
  phone      text PRIMARY KEY CHECK (phone ~ '^\+48\d{9}$'),
  account_id bigint NOT NULL REFERENCES core.accounts(id)
);
