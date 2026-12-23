-- Bank Polski · 0003 · double-entry ledger and accounts
CREATE TABLE core.currencies (
  code        char(3) PRIMARY KEY,
  minor_units smallint NOT NULL CHECK (minor_units BETWEEN 0 AND 2),
  name_en     text NOT NULL,
  name_pl     text NOT NULL
);
CREATE TABLE core.system_state (
  id            boolean PRIMARY KEY DEFAULT true CHECK (id),
  business_date date NOT NULL,
  phase         text NOT NULL DEFAULT 'OPEN' CHECK (phase IN ('OPEN','END_OF_DAY')),
  updated_at    timestamptz NOT NULL DEFAULT now()
);
CREATE FUNCTION core.business_date() RETURNS date LANGUAGE sql STABLE AS
  $$ SELECT business_date FROM core.system_state $$;

CREATE TABLE fx.rates (
  currency  char(3) NOT NULL REFERENCES core.currencies(code),
  rate_date date NOT NULL,
  mid       numeric(18,8) NOT NULL CHECK (mid > 0),    -- PLN per 1 unit
  source    text NOT NULL DEFAULT 'SIMULATED',
  loaded_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (currency, rate_date)
);
CREATE FUNCTION fx.mid(p_currency char(3), p_date date) RETURNS numeric LANGUAGE sql STABLE AS $$
  SELECT CASE WHEN p_currency = 'PLN' THEN 1::numeric
    ELSE (SELECT mid FROM fx.rates WHERE currency = p_currency AND rate_date <= p_date ORDER BY rate_date DESC LIMIT 1) END $$;

CREATE TABLE core.gl_accounts (
  code        text PRIMARY KEY CHECK (code ~ '^\d{4}$'),
  name_en     text NOT NULL,
  name_pl     text NOT NULL,
  type        text NOT NULL CHECK (type IN ('ASSET','LIABILITY','EQUITY','INCOME','EXPENSE','OFF_BALANCE')),
  normal_side char(1) NOT NULL CHECK (normal_side IN ('D','C')),
  line        text NOT NULL,          -- line of the primary financial statements
  cash_flow   text NOT NULL DEFAULT 'OPERATING' CHECK (cash_flow IN ('CASH','OPERATING','INVESTING','FINANCING','NONE')),
  active      boolean NOT NULL DEFAULT true
);
CREATE TABLE core.products (
  code          text PRIMARY KEY,
  family        text NOT NULL CHECK (family IN ('CURRENT','SAVINGS','TERM_DEPOSIT','BUSINESS','CREDIT_CARD','LOAN')),
  audience      text NOT NULL CHECK (audience IN ('INDIVIDUAL','COMPANY','BOTH')),
  name_en       text NOT NULL,
  name_pl       text NOT NULL,
  gl_code       text NOT NULL REFERENCES core.gl_accounts(code),
  interest_rate numeric(9,6) NOT NULL DEFAULT 0,      -- annual, fraction
  term_months   int,
  monthly_fee   numeric(20,2) NOT NULL DEFAULT 0,
  min_opening   numeric(20,2) NOT NULL DEFAULT 0,
  active        boolean NOT NULL DEFAULT true
);

CREATE SEQUENCE core.account_number_seq START 1000001;
CREATE TABLE core.accounts (
  id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  number          text NOT NULL UNIQUE,               -- IBAN for customer accounts, GL-CCY for internal ones
  kind            text NOT NULL CHECK (kind IN ('CUSTOMER','LOAN','INTERNAL')),
  gl_code         text NOT NULL REFERENCES core.gl_accounts(code),
  product_code    text REFERENCES core.products(code),
  currency        char(3) NOT NULL REFERENCES core.currencies(code),
  normal_side     char(1) NOT NULL CHECK (normal_side IN ('D','C')),
  customer_id     bigint REFERENCES crm.customers(id),
  branch_id       bigint REFERENCES org.branches(id),
  name            text NOT NULL,
  status          text NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE','DORMANT','CLOSED')),
  block_debit     boolean NOT NULL DEFAULT false,
  block_credit    boolean NOT NULL DEFAULT false,
  credit_limit    numeric(20,2) NOT NULL DEFAULT 0 CHECK (credit_limit >= 0), -- overdraft, card or facility limit
  interest_rate   numeric(9,6),                       -- overrides the product rate
  matures_on      date,                               -- term deposits
  maturity_action text CHECK (maturity_action IN ('ROLL_OVER','PAY_OUT')),
  payout_account_id bigint REFERENCES core.accounts(id),
  opened_on       date NOT NULL,
  closed_on       date,
  created_by      bigint REFERENCES iam.users(id),
  CHECK (kind = 'INTERNAL' OR customer_id IS NOT NULL),
  CHECK ((status = 'CLOSED') = (closed_on IS NOT NULL))
);
CREATE INDEX accounts_customer_idx ON core.accounts(customer_id) WHERE customer_id IS NOT NULL;
CREATE INDEX accounts_gl_idx ON core.accounts(gl_code, currency);
CREATE INDEX accounts_maturity_idx ON core.accounts(matures_on) WHERE matures_on IS NOT NULL AND status = 'ACTIVE';
CREATE UNIQUE INDEX accounts_internal_idx ON core.accounts(gl_code, currency) WHERE kind = 'INTERNAL';
CREATE TABLE core.account_holders (
  account_id  bigint NOT NULL REFERENCES core.accounts(id),
  customer_id bigint NOT NULL REFERENCES crm.customers(id),
  role        text NOT NULL CHECK (role IN ('OWNER','JOINT_OWNER','PROXY')),
  PRIMARY KEY (account_id, customer_id)
);
CREATE INDEX holders_customer_idx ON core.account_holders(customer_id);

-- Running totals. Internal accounts are hot, so their totals are spread over shards to avoid lock contention.
CREATE TABLE core.balances (
  account_id   bigint NOT NULL REFERENCES core.accounts(id),
  shard        smallint NOT NULL DEFAULT 0,
  debit_total  numeric(24,2) NOT NULL DEFAULT 0,
  credit_total numeric(24,2) NOT NULL DEFAULT 0,
  PRIMARY KEY (account_id, shard)
) WITH (fillfactor = 70);
CREATE TABLE core.holds (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  account_id  bigint NOT NULL REFERENCES core.accounts(id),
  amount      numeric(20,2) NOT NULL CHECK (amount > 0),
  reason      text NOT NULL,
  reference   text,
  status      text NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE','RELEASED')),
  created_by  bigint REFERENCES iam.users(id),
  created_at  timestamptz NOT NULL DEFAULT now(),
  released_at timestamptz
);
CREATE INDEX holds_active_idx ON core.holds(account_id) WHERE status = 'ACTIVE';

-- ───────────────────────── journals & entries (append-only) ─────────────────────────
CREATE SEQUENCE core.txn_seq;
CREATE TABLE core.journals (
  id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  txn_id          text NOT NULL UNIQUE,
  kind            text NOT NULL,
  description     text NOT NULL,
  booking_date    date NOT NULL,
  value_date      date NOT NULL,
  reference       text,
  source_service  text NOT NULL,
  reversal_of     bigint UNIQUE REFERENCES core.journals(id),
  idempotency_key text NOT NULL UNIQUE,
  request_hash    text NOT NULL,
  content_hash    text NOT NULL,
  audit_ref       uuid NOT NULL DEFAULT gen_random_uuid(),
  created_by      bigint REFERENCES iam.users(id),
  created_at      timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX journals_booking_idx ON core.journals(booking_date, id);
CREATE INDEX journals_reference_idx ON core.journals(reference);
CREATE TABLE core.entries (
  id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  journal_id    bigint NOT NULL REFERENCES core.journals(id),
  line_no       int NOT NULL,
  account_id    bigint NOT NULL REFERENCES core.accounts(id),
  side          char(1) NOT NULL CHECK (side IN ('D','C')),
  amount        numeric(20,2) NOT NULL CHECK (amount > 0),
  currency      char(3) NOT NULL REFERENCES core.currencies(code),
  fx_rate       numeric(18,8) NOT NULL CHECK (fx_rate > 0),   -- PLN per unit on the booking date
  amount_pln    numeric(20,2) NOT NULL,
  balance_after numeric(24,2),                                -- customer and loan accounts only
  booking_date  date NOT NULL,
  UNIQUE (journal_id, line_no)
);
CREATE INDEX entries_account_idx ON core.entries(account_id, id DESC);
CREATE INDEX entries_booking_idx ON core.entries(booking_date);

CREATE TRIGGER journals_immutable BEFORE UPDATE OR DELETE ON core.journals FOR EACH ROW EXECUTE FUNCTION audit.reject_mutation();
CREATE TRIGGER entries_immutable  BEFORE UPDATE OR DELETE ON core.entries  FOR EACH ROW EXECUTE FUNCTION audit.reject_mutation();
CREATE TRIGGER journals_no_truncate BEFORE TRUNCATE ON core.journals FOR EACH STATEMENT EXECUTE FUNCTION audit.reject_mutation();
CREATE TRIGGER entries_no_truncate  BEFORE TRUNCATE ON core.entries  FOR EACH STATEMENT EXECUTE FUNCTION audit.reject_mutation();

-- Second line of defence: whatever wrote the rows, an unbalanced journal cannot commit.
CREATE FUNCTION core.assert_journal_balanced() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE v_id bigint := CASE TG_TABLE_NAME WHEN 'journals' THEN (to_jsonb(NEW)->>'id')::bigint ELSE (to_jsonb(NEW)->>'journal_id')::bigint END;
BEGIN
  IF EXISTS (SELECT 1 FROM core.entries WHERE journal_id = v_id GROUP BY currency
             HAVING sum(CASE side WHEN 'D' THEN amount ELSE -amount END) <> 0)
     OR (SELECT count(*) FROM core.entries WHERE journal_id = v_id) < 2 THEN
    RAISE EXCEPTION USING ERRCODE = 'BP001', MESSAGE = 'UNBALANCED_JOURNAL';
  END IF;
  RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER journals_balanced AFTER INSERT ON core.journals
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION core.assert_journal_balanced();
CREATE CONSTRAINT TRIGGER entries_balanced AFTER INSERT ON core.entries
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION core.assert_journal_balanced();

CREATE VIEW core.account_balances AS
  SELECT a.id AS account_id,
    COALESCE(b.balance, 0) AS balance,
    COALESCE(h.held, 0) AS held,
    CASE a.normal_side WHEN 'C' THEN COALESCE(b.balance, 0) - COALESCE(h.held, 0) + a.credit_limit
                       ELSE a.credit_limit - COALESCE(b.balance, 0) END AS available
  FROM core.accounts a
  LEFT JOIN LATERAL (SELECT CASE a.normal_side WHEN 'C' THEN sum(credit_total - debit_total) ELSE sum(debit_total - credit_total) END AS balance
                     FROM core.balances WHERE account_id = a.id) b ON true
  LEFT JOIN LATERAL (SELECT sum(amount) AS held FROM core.holds WHERE account_id = a.id AND status = 'ACTIVE') h ON true;

-- ───────────────────────── posting engine ─────────────────────────
-- The single entry point through which money moves. Every service calls this function;
-- the application role holds no INSERT privilege on journals, entries or balances.
--   p = { idempotency_key, kind, description, source_service, value_date?, reference?, created_by?, reversal_of?,
--         force?, entries: [{account_id, side, amount, currency}] }
-- force skips the funds and block checks (bank-initiated reversals, seizures, loan write-offs).
CREATE FUNCTION core.post_journal(p jsonb) RETURNS core.journals
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, core AS $$
DECLARE
  v_key   text := p->>'idempotency_key';
  v_force boolean := COALESCE((p->>'force')::boolean, false);
  v_hash  text;
  v_j     core.journals;
  v_date  date;
  v_value date;
  v_canon text;
  v_bad   record;
  r       record;
  v_bal   numeric;
  v_held  numeric;
  v_rate  numeric;
  v_shard smallint;
  v_n     int;
BEGIN
  IF v_key IS NULL OR length(v_key) < 4 THEN
    RAISE EXCEPTION USING ERRCODE = 'BP001', MESSAGE = 'IDEMPOTENCY_KEY_REQUIRED';
  END IF;
  v_hash := md5((p - 'created_by' - 'description')::text);

  -- Shared lock: ledger sealing takes the exclusive counterpart, so a seal never misses an in-flight journal.
  PERFORM pg_advisory_xact_lock_shared(7001);
  -- Serialise concurrent requests that carry the same key.
  PERFORM pg_advisory_xact_lock(7002, hashtext(v_key));
  SELECT * INTO v_j FROM core.journals WHERE idempotency_key = v_key;
  IF FOUND THEN
    IF v_j.request_hash <> v_hash THEN
      RAISE EXCEPTION USING ERRCODE = 'BP001', MESSAGE = 'IDEMPOTENCY_CONFLICT';
    END IF;
    RETURN v_j;
  END IF;

  SELECT business_date INTO STRICT v_date FROM core.system_state;
  v_value := COALESCE((p->>'value_date')::date, v_date);

  -- NB: a temp table would be slower; the entry set is re-read from JSON where needed.
  SELECT count(*) INTO v_n FROM jsonb_array_elements(p->'entries');
  IF v_n < 2 THEN RAISE EXCEPTION USING ERRCODE = 'BP001', MESSAGE = 'UNBALANCED_JOURNAL'; END IF;

  FOR r IN SELECT e.*, a.id AS found_id, a.currency AS acc_ccy, a.status, a.number, c.minor_units
           FROM jsonb_to_recordset(p->'entries') AS e(account_id bigint, side text, amount numeric, currency text)
           LEFT JOIN core.accounts a ON a.id = e.account_id LEFT JOIN core.currencies c ON c.code = e.currency LOOP
    IF r.found_id IS NULL THEN
      RAISE EXCEPTION USING ERRCODE = 'BP001', MESSAGE = 'ACCOUNT_NOT_FOUND', DETAIL = json_build_object('account_id', r.account_id)::text;
    ELSIF r.side IS NULL OR r.side NOT IN ('D','C') OR r.amount IS NULL OR r.amount <= 0 OR r.minor_units IS NULL OR r.amount <> round(r.amount, r.minor_units) THEN
      RAISE EXCEPTION USING ERRCODE = 'BP001', MESSAGE = 'INVALID_AMOUNT', DETAIL = json_build_object('amount', r.amount, 'currency', r.currency)::text;
    ELSIF r.acc_ccy <> r.currency THEN
      RAISE EXCEPTION USING ERRCODE = 'BP001', MESSAGE = 'CURRENCY_MISMATCH', DETAIL = json_build_object('account', r.number, 'account_currency', r.acc_ccy, 'currency', r.currency)::text;
    ELSIF r.status = 'CLOSED' THEN
      RAISE EXCEPTION USING ERRCODE = 'BP001', MESSAGE = 'ACCOUNT_CLOSED', DETAIL = json_build_object('account', r.number)::text;
    END IF;
  END LOOP;
  SELECT currency, sum(CASE side WHEN 'D' THEN amount ELSE -amount END) AS diff INTO v_bad
    FROM jsonb_to_recordset(p->'entries') AS e(side text, amount numeric, currency text)
    GROUP BY currency HAVING sum(CASE side WHEN 'D' THEN amount ELSE -amount END) <> 0 LIMIT 1;
  IF FOUND THEN
    RAISE EXCEPTION USING ERRCODE = 'BP001', MESSAGE = 'UNBALANCED_JOURNAL', DETAIL = json_build_object('currency', v_bad.currency, 'difference', v_bad.diff)::text;
  END IF;

  INSERT INTO core.journals (txn_id, kind, description, booking_date, value_date, reference, source_service, reversal_of,
      idempotency_key, request_hash, content_hash, created_by)
    SELECT t.txn, p->>'kind', p->>'description', v_date, v_value, p->>'reference', p->>'source_service', (p->>'reversal_of')::bigint,
      v_key, v_hash,
      encode(sha256(convert_to(t.txn || '|' || (p->>'kind') || '|' || v_date || '|' || v_value || '|' || COALESCE(p->>'reversal_of','') || '|' || v_key || '|' ||
        (SELECT string_agg(e.ord || ':' || (e.v->>'account_id') || ':' || (e.v->>'side') || ':' || ((e.v->>'amount')::numeric(20,2))::text || ':' || (e.v->>'currency'), ';' ORDER BY e.ord)
         FROM jsonb_array_elements(p->'entries') WITH ORDINALITY AS e(v, ord)), 'UTF8')), 'hex'),
      (p->>'created_by')::bigint
    FROM (SELECT 'BP' || to_char(v_date, 'YYMMDD') || lpad(nextval('core.txn_seq')::text, 10, '0') AS txn) t
    RETURNING * INTO v_j;

  -- Customer and loan accounts: lock in id order, check, then apply. Locking on the account row also
  -- serialises against holds, restrictions and closures.
  FOR r IN SELECT a.id, a.normal_side, a.kind, a.number, a.credit_limit, a.block_debit, a.block_credit, a.status
           FROM core.accounts a
           WHERE a.kind <> 'INTERNAL' AND a.id IN (SELECT (x->>'account_id')::bigint FROM jsonb_array_elements(p->'entries') x)
           ORDER BY a.id FOR UPDATE LOOP
    INSERT INTO core.balances(account_id, shard) VALUES (r.id, 0) ON CONFLICT DO NOTHING;
    SELECT CASE r.normal_side WHEN 'C' THEN credit_total - debit_total ELSE debit_total - credit_total END INTO v_bal
      FROM core.balances WHERE account_id = r.id AND shard = 0 FOR UPDATE;
    SELECT COALESCE(sum(amount), 0) INTO v_held FROM core.holds WHERE account_id = r.id AND status = 'ACTIVE';
    IF r.status = 'CLOSED' THEN
      RAISE EXCEPTION USING ERRCODE = 'BP001', MESSAGE = 'ACCOUNT_CLOSED', DETAIL = json_build_object('account', r.number)::text;
    END IF;
    FOR v_bad IN SELECT e.ord, e.v->>'side' AS side, (e.v->>'amount')::numeric AS amount, e.v->>'currency' AS ccy
                 FROM jsonb_array_elements(p->'entries') WITH ORDINALITY AS e(v, ord)
                 WHERE (e.v->>'account_id')::bigint = r.id ORDER BY e.ord LOOP
      IF NOT v_force THEN
        IF (v_bad.side = 'D' AND r.block_debit) OR (v_bad.side = 'C' AND r.block_credit) THEN
          RAISE EXCEPTION USING ERRCODE = 'BP001', MESSAGE = 'ACCOUNT_BLOCKED', DETAIL = json_build_object('account', r.number)::text;
        END IF;
      END IF;
      v_bal := v_bal + CASE WHEN v_bad.side = r.normal_side THEN v_bad.amount ELSE -v_bad.amount END;
      IF NOT v_force AND v_bad.side = 'D' THEN
        IF r.normal_side = 'C' AND v_bal - v_held + r.credit_limit < 0 THEN
          RAISE EXCEPTION USING ERRCODE = 'BP001', MESSAGE = 'INSUFFICIENT_FUNDS', DETAIL = json_build_object('account', r.number)::text;
        ELSIF r.normal_side = 'D' AND v_bal > r.credit_limit THEN
          RAISE EXCEPTION USING ERRCODE = 'BP001', MESSAGE = 'CREDIT_LIMIT_EXCEEDED', DETAIL = json_build_object('account', r.number)::text;
        END IF;
      END IF;
      IF v_bad.side = 'C' AND r.normal_side = 'D' AND v_bal < 0 AND NOT v_force THEN
        RAISE EXCEPTION USING ERRCODE = 'BP001', MESSAGE = 'LOAN_OVERPAYMENT', DETAIL = json_build_object('account', r.number)::text;
      END IF;
      v_rate := fx.mid(v_bad.ccy, v_date);
      IF v_rate IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = 'BP001', MESSAGE = 'RATE_UNAVAILABLE', DETAIL = json_build_object('currency', v_bad.ccy)::text;
      END IF;
      INSERT INTO core.entries (journal_id, line_no, account_id, side, amount, currency, fx_rate, amount_pln, balance_after, booking_date)
        VALUES (v_j.id, v_bad.ord, r.id, v_bad.side, v_bad.amount, v_bad.ccy, v_rate, round(v_bad.amount * v_rate, 2), v_bal, v_date);
      UPDATE core.balances SET debit_total = debit_total + CASE v_bad.side WHEN 'D' THEN v_bad.amount ELSE 0 END,
                               credit_total = credit_total + CASE v_bad.side WHEN 'C' THEN v_bad.amount ELSE 0 END
        WHERE account_id = r.id AND shard = 0;
    END LOOP;
  END LOOP;

  -- Internal (general ledger) accounts: no funds check, sharded totals.
  v_shard := (pg_backend_pid() % 16)::smallint;
  FOR r IN SELECT e.ord, a.id, e.v->>'side' AS side, (e.v->>'amount')::numeric AS amount, a.currency AS ccy
           FROM jsonb_array_elements(p->'entries') WITH ORDINALITY AS e(v, ord)
           JOIN core.accounts a ON a.id = (e.v->>'account_id')::bigint WHERE a.kind = 'INTERNAL' ORDER BY a.id, e.ord LOOP
    v_rate := fx.mid(r.ccy, v_date);
    IF v_rate IS NULL THEN
      RAISE EXCEPTION USING ERRCODE = 'BP001', MESSAGE = 'RATE_UNAVAILABLE', DETAIL = json_build_object('currency', r.ccy)::text;
    END IF;
    INSERT INTO core.entries (journal_id, line_no, account_id, side, amount, currency, fx_rate, amount_pln, booking_date)
      VALUES (v_j.id, r.ord, r.id, r.side, r.amount, r.ccy, v_rate, round(r.amount * v_rate, 2), v_date);
    INSERT INTO core.balances AS b (account_id, shard, debit_total, credit_total)
      VALUES (r.id, v_shard, CASE r.side WHEN 'D' THEN r.amount ELSE 0 END, CASE r.side WHEN 'C' THEN r.amount ELSE 0 END)
      ON CONFLICT (account_id, shard) DO UPDATE SET debit_total = b.debit_total + EXCLUDED.debit_total,
                                                    credit_total = b.credit_total + EXCLUDED.credit_total;
  END LOOP;
  RETURN v_j;
END $$;

-- Corrections are compensating journals; the original is never touched.
CREATE FUNCTION core.reverse_journal(p_journal_id bigint, p_reason text, p_user bigint, p_source text) RETURNS core.journals
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, core AS $$
DECLARE v_o core.journals; v_entries jsonb;
BEGIN
  SELECT * INTO v_o FROM core.journals WHERE id = p_journal_id;
  IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE = 'BP001', MESSAGE = 'NOT_FOUND'; END IF;
  IF v_o.reversal_of IS NOT NULL THEN RAISE EXCEPTION USING ERRCODE = 'BP001', MESSAGE = 'CANNOT_REVERSE_REVERSAL'; END IF;
  IF EXISTS (SELECT 1 FROM core.journals WHERE reversal_of = p_journal_id) THEN
    RAISE EXCEPTION USING ERRCODE = 'BP001', MESSAGE = 'ALREADY_REVERSED';
  END IF;
  SELECT jsonb_agg(jsonb_build_object('account_id', account_id, 'side', CASE side WHEN 'D' THEN 'C' ELSE 'D' END,
           'amount', amount, 'currency', currency) ORDER BY line_no) INTO v_entries
    FROM core.entries WHERE journal_id = p_journal_id;
  RETURN core.post_journal(jsonb_build_object('idempotency_key', 'reversal:' || p_journal_id, 'kind', 'REVERSAL',
    'description', p_reason, 'source_service', p_source, 'reference', v_o.txn_id, 'created_by', p_user,
    'reversal_of', p_journal_id, 'force', true, 'entries', v_entries));
END $$;

-- Tamper evidence: seals chain the content hashes of consecutive journals. Recomputed by ledger-engine (Rust).
CREATE TABLE core.ledger_seals (
  id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  business_date date NOT NULL,
  from_journal  bigint NOT NULL,
  to_journal    bigint NOT NULL UNIQUE,
  journal_count int NOT NULL CHECK (journal_count > 0),
  prev_hash     text NOT NULL,
  seal_hash     text NOT NULL,
  sealed_at     timestamptz NOT NULL DEFAULT now(),
  CHECK (to_journal >= from_journal)
);
CREATE TRIGGER seals_immutable BEFORE UPDATE OR DELETE ON core.ledger_seals FOR EACH ROW EXECUTE FUNCTION audit.reject_mutation();
CREATE FUNCTION core.seal_ledger() RETURNS core.ledger_seals
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, core AS $$
DECLARE v_prev core.ledger_seals; v_new core.ledger_seals;
BEGIN
  PERFORM pg_advisory_xact_lock(7001);
  SELECT * INTO v_prev FROM core.ledger_seals ORDER BY id DESC LIMIT 1;
  INSERT INTO core.ledger_seals (business_date, from_journal, to_journal, journal_count, prev_hash, seal_hash)
    SELECT core.business_date(), min(id), max(id), count(*), COALESCE(v_prev.seal_hash, repeat('0', 64)),
      encode(sha256(convert_to(COALESCE(v_prev.seal_hash, repeat('0', 64)) || string_agg(content_hash, '' ORDER BY id), 'UTF8')), 'hex')
    FROM core.journals WHERE id > COALESCE(v_prev.to_journal, 0) HAVING count(*) > 0
    RETURNING * INTO v_new;
  RETURN v_new;
END $$;

-- ───────────────────────── interest, statements, end of day ─────────────────────────
CREATE TABLE core.interest_accruals (
  account_id   bigint NOT NULL REFERENCES core.accounts(id),
  accrual_date date NOT NULL,
  balance      numeric(20,2) NOT NULL,
  annual_rate  numeric(9,6) NOT NULL,
  amount       numeric(20,8) NOT NULL,       -- unrounded; rounded only when posted
  capitalised_by bigint REFERENCES core.journals(id),
  PRIMARY KEY (account_id, accrual_date)     -- makes a re-run of the day a no-op
);
CREATE INDEX accruals_open_idx ON core.interest_accruals(account_id) WHERE capitalised_by IS NULL;
CREATE TABLE core.gl_accrual_state (        -- carries sub-grosz remainders between daily GL accrual postings
  scope text NOT NULL, gl_debit text NOT NULL, gl_credit text NOT NULL, currency char(3) NOT NULL,
  accrued numeric(24,8) NOT NULL DEFAULT 0,
  posted  numeric(24,2) NOT NULL DEFAULT 0,
  PRIMARY KEY (scope, gl_debit, gl_credit, currency)
);
CREATE TABLE core.eod_runs (
  business_date date NOT NULL,
  step          text NOT NULL,
  status        text NOT NULL CHECK (status IN ('DONE','FAILED')),
  result        jsonb NOT NULL DEFAULT '{}',
  started_at    timestamptz NOT NULL DEFAULT now(),
  finished_at   timestamptz,
  PRIMARY KEY (business_date, step)
);
CREATE TABLE core.statements (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  account_id   bigint NOT NULL REFERENCES core.accounts(id),
  number       int NOT NULL,
  period_from  date NOT NULL,
  period_to    date NOT NULL CHECK (period_to >= period_from),
  opening      numeric(20,2) NOT NULL,
  closing      numeric(20,2) NOT NULL,
  debits       numeric(20,2) NOT NULL,
  credits      numeric(20,2) NOT NULL,
  created_at   timestamptz NOT NULL DEFAULT now(),
  UNIQUE (account_id, number), UNIQUE (account_id, period_from, period_to)
);

-- ───────────────────────── cards ─────────────────────────
CREATE TABLE core.cards (
  id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  account_id    bigint NOT NULL REFERENCES core.accounts(id),
  customer_id   bigint NOT NULL REFERENCES crm.customers(id),
  kind          text NOT NULL CHECK (kind IN ('DEBIT','CREDIT')),
  token         text NOT NULL UNIQUE,         -- PAN lives with the card processor; only a token is held here
  last4         char(4) NOT NULL,
  embossed_name text NOT NULL,
  expires_on    date NOT NULL,
  status        text NOT NULL DEFAULT 'ORDERED' CHECK (status IN ('ORDERED','ACTIVE','FROZEN','BLOCKED','EXPIRED')),
  daily_limit   numeric(20,2) NOT NULL DEFAULT 5000 CHECK (daily_limit >= 0),
  online_enabled      boolean NOT NULL DEFAULT true,
  contactless_enabled boolean NOT NULL DEFAULT true,
  created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX cards_customer_idx ON core.cards(customer_id);
CREATE TABLE core.card_transactions (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  card_id     bigint NOT NULL REFERENCES core.cards(id),
  merchant    text NOT NULL,
  mcc         text NOT NULL,
  amount      numeric(20,2) NOT NULL CHECK (amount > 0),
  currency    char(3) NOT NULL REFERENCES core.currencies(code),
  channel     text NOT NULL CHECK (channel IN ('POS','CONTACTLESS','ONLINE','ATM')),
  status      text NOT NULL CHECK (status IN ('APPROVED','DECLINED')),
  decline_code text,
  journal_id  bigint REFERENCES core.journals(id),
  booked_on   date NOT NULL,
  at          timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX card_txn_card_idx ON core.card_transactions(card_id, id DESC);
