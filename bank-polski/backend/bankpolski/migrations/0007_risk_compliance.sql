-- Bank Polski · 0007 · risk limits and runs, AML/KYC/sanctions, regulatory reporting, GDPR, PSD2
CREATE TABLE risk.limits (
  code       text PRIMARY KEY,
  category   text NOT NULL CHECK (category IN ('CREDIT','MARKET','LIQUIDITY','OPERATIONAL','COUNTERPARTY','FX','INTEREST_RATE','CAPITAL')),
  name_en    text NOT NULL,
  name_pl    text NOT NULL,
  direction  text NOT NULL CHECK (direction IN ('MAX','MIN')),
  unit       text NOT NULL CHECK (unit IN ('PLN','RATIO')),
  warning    numeric(20,4) NOT NULL,
  hard_limit numeric(20,4) NOT NULL,
  updated_at timestamptz NOT NULL DEFAULT now(),
  CHECK ((direction = 'MAX' AND warning <= hard_limit) OR (direction = 'MIN' AND warning >= hard_limit))
);
CREATE TABLE risk.scenarios (
  code     text PRIMARY KEY,
  name_en  text NOT NULL,
  name_pl  text NOT NULL,
  shocks   jsonb NOT NULL      -- {rate_bp, fx_pct, pd_multiplier, property_pct, deposit_runoff_pct, equity_pct}
);
CREATE TABLE risk.runs (
  id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  kind       text NOT NULL CHECK (kind IN ('ECL','VAR','STRESS','CAPITAL','LIQUIDITY')),
  run_date   date NOT NULL,
  params     jsonb NOT NULL DEFAULT '{}',
  results    jsonb NOT NULL,
  created_by bigint REFERENCES iam.users(id),
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX risk_runs_idx ON risk.runs(kind, run_date DESC, id DESC);
CREATE TABLE risk.operational_events (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  category    text NOT NULL CHECK (category IN ('INTERNAL_FRAUD','EXTERNAL_FRAUD','EMPLOYMENT','CLIENTS_PRODUCTS','PHYSICAL_ASSETS','SYSTEM_FAILURE','PROCESS')),
  title       text NOT NULL,
  detail      text,
  occurred_on date NOT NULL,
  gross_loss  numeric(20,2) NOT NULL DEFAULT 0 CHECK (gross_loss >= 0),
  recovered   numeric(20,2) NOT NULL DEFAULT 0 CHECK (recovered >= 0 AND recovered <= gross_loss),
  status      text NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN','MITIGATED','CLOSED')),
  reported_by bigint REFERENCES iam.users(id),
  created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE compliance.kyc_reviews (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  customer_id  bigint NOT NULL REFERENCES crm.customers(id),
  due_diligence text NOT NULL CHECK (due_diligence IN ('SIMPLIFIED','STANDARD','ENHANCED')),
  checklist    jsonb NOT NULL,             -- identity_document, address, source_of_funds, beneficial_owners, purpose
  proposed_risk text NOT NULL CHECK (proposed_risk IN ('LOW','MEDIUM','HIGH','PROHIBITED')),
  notes        text,
  status       text NOT NULL DEFAULT 'IN_APPROVAL' CHECK (status IN ('IN_APPROVAL','APPROVED','REJECTED')),
  created_by   bigint NOT NULL REFERENCES iam.users(id),
  created_at   timestamptz NOT NULL DEFAULT now(),
  decided_by   bigint REFERENCES iam.users(id),
  decided_at   timestamptz,
  CHECK (status = 'IN_APPROVAL' OR decided_by IS NOT NULL),
  CHECK (decided_by IS NULL OR decided_by <> created_by)
);
CREATE INDEX kyc_reviews_customer_idx ON compliance.kyc_reviews(customer_id, id DESC);
-- A customer can never be marked VERIFIED without an approved, fully evidenced review and a completed screening.
CREATE FUNCTION compliance.guard_kyc() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.kyc_status = 'VERIFIED' AND (TG_OP = 'INSERT' OR OLD.kyc_status IS DISTINCT FROM 'VERIFIED') THEN
    IF NOT EXISTS (SELECT 1 FROM compliance.kyc_reviews r WHERE r.customer_id = NEW.id AND r.status = 'APPROVED'
                   AND r.decided_by = NEW.kyc_verified_by
                   AND NOT EXISTS (SELECT 1 FROM jsonb_each(r.checklist) c WHERE c.value <> 'true'::jsonb))
       OR NOT EXISTS (SELECT 1 FROM compliance.screenings s WHERE s.customer_id = NEW.id AND s.status IN ('CLEAR','FALSE_POSITIVE'))
       OR EXISTS (SELECT 1 FROM compliance.screenings s WHERE s.customer_id = NEW.id AND s.status IN ('POTENTIAL_MATCH','CONFIRMED')) THEN
      RAISE EXCEPTION USING ERRCODE = 'BP001', MESSAGE = 'KYC_EVIDENCE_MISSING';
    END IF;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER customers_guard_kyc BEFORE INSERT OR UPDATE OF kyc_status ON crm.customers
  FOR EACH ROW EXECUTE FUNCTION compliance.guard_kyc();

CREATE TABLE compliance.watchlist (          -- synthetic entries in development; EU/UN/OFAC/MSWiA lists in production
  id        bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  list_code text NOT NULL CHECK (list_code IN ('EU','UN','OFAC','MSWIA','PEP')),
  full_name text NOT NULL,
  aliases   text[] NOT NULL DEFAULT '{}',
  country   char(2),
  listed_on date NOT NULL
);
CREATE INDEX watchlist_trgm ON compliance.watchlist USING gin (full_name gin_trgm_ops);
CREATE TABLE compliance.country_risk (
  country char(2) PRIMARY KEY,
  level   text NOT NULL CHECK (level IN ('HIGH','PROHIBITED')),
  source  text NOT NULL
);
CREATE TABLE compliance.screenings (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  subject      text NOT NULL,
  customer_id  bigint REFERENCES crm.customers(id),
  payment_id   bigint REFERENCES payments.payments(id),
  watchlist_id bigint REFERENCES compliance.watchlist(id),
  score        numeric(5,4) NOT NULL DEFAULT 0,
  status       text NOT NULL CHECK (status IN ('CLEAR','POTENTIAL_MATCH','CONFIRMED','FALSE_POSITIVE')),
  resolved_by  bigint REFERENCES iam.users(id),
  resolved_at  timestamptz,
  resolution   text,
  created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX screenings_customer_idx ON compliance.screenings(customer_id, id DESC);
CREATE INDEX screenings_open_idx ON compliance.screenings(status) WHERE status = 'POTENTIAL_MATCH';
CREATE TABLE compliance.alerts (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  rule_code    text NOT NULL,
  severity     text NOT NULL CHECK (severity IN ('LOW','MEDIUM','HIGH','CRITICAL')),
  customer_id  bigint REFERENCES crm.customers(id),
  payment_id   bigint REFERENCES payments.payments(id),
  details      jsonb NOT NULL DEFAULT '{}',
  status       text NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN','INVESTIGATING','DISMISSED','REPORTED')),
  assigned_to  bigint REFERENCES iam.users(id),
  outcome      text,
  sar_reference text UNIQUE,               -- notification to GIIF (General Inspector of Financial Information)
  created_at   timestamptz NOT NULL DEFAULT now(),
  closed_at    timestamptz,
  CHECK (status <> 'REPORTED' OR sar_reference IS NOT NULL)
);
CREATE INDEX alerts_open_idx ON compliance.alerts(status, severity);
CREATE INDEX alerts_customer_idx ON compliance.alerts(customer_id);
CREATE TABLE compliance.regulatory_reports (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  code         text NOT NULL,              -- see bankpolski/services/compliance/regulatory.py
  authority    text NOT NULL CHECK (authority IN ('KNF','NBP','EBA','ECB','GIIF','BFG')),
  period_end   date NOT NULL,
  version      int NOT NULL DEFAULT 1,
  status       text NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT','VALIDATED','IN_APPROVAL','APPROVED','EXPORTED')),
  content      jsonb NOT NULL,
  validation   jsonb NOT NULL DEFAULT '[]',
  created_by   bigint REFERENCES iam.users(id),
  created_at   timestamptz NOT NULL DEFAULT now(),
  UNIQUE (code, period_end, version)
);
CREATE TABLE compliance.gdpr_requests (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  customer_id bigint NOT NULL REFERENCES crm.customers(id),
  kind        text NOT NULL CHECK (kind IN ('ACCESS','RECTIFICATION','ERASURE','PORTABILITY','OBJECTION')),
  detail      text,
  status      text NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN','COMPLETED','REFUSED')),
  due_on      date NOT NULL,               -- one month, Art. 12(3) GDPR
  outcome     text,
  created_at  timestamptz NOT NULL DEFAULT now(),
  closed_at   timestamptz
);
CREATE TABLE compliance.psd2_consents (    -- third-party access under PSD2; PSR/PSD3 permission dashboard
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  customer_id  bigint NOT NULL REFERENCES crm.customers(id),
  tpp_name     text NOT NULL,
  tpp_id       text NOT NULL,              -- eIDAS authorisation number
  scope        text NOT NULL CHECK (scope IN ('AIS','PIS','CAF')),
  account_ids  bigint[] NOT NULL,
  granted_at   timestamptz NOT NULL DEFAULT now(),
  expires_at   timestamptz NOT NULL,
  revoked_at   timestamptz,
  CHECK (expires_at <= granted_at + interval '180 days')
);
CREATE INDEX consents_customer_idx ON compliance.psd2_consents(customer_id);
