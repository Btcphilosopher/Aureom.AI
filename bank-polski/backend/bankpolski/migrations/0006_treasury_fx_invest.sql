-- Bank Polski · 0006 · treasury, foreign exchange, investment banking
CREATE TABLE treasury.counterparties (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  name        text NOT NULL UNIQUE,
  bic         text,
  country     char(2) NOT NULL,
  rating      text NOT NULL,
  risk_weight numeric(4,2) NOT NULL DEFAULT 0.20,
  limit_pln   numeric(20,2) NOT NULL CHECK (limit_pln >= 0)
);
CREATE TABLE treasury.curves (
  curve      text NOT NULL,                -- e.g. PLN_SWAP, EUR_SWAP, PLN_GOV
  curve_date date NOT NULL,
  tenor_days int NOT NULL CHECK (tenor_days > 0),
  rate       numeric(9,6) NOT NULL,
  PRIMARY KEY (curve, curve_date, tenor_days)
);
CREATE TABLE treasury.deals (
  id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  reference       text NOT NULL UNIQUE,
  kind            text NOT NULL CHECK (kind IN ('MM_PLACEMENT','MM_BORROWING','NBP_BILL','IRS')),
  counterparty_id bigint NOT NULL REFERENCES treasury.counterparties(id),
  currency        char(3) NOT NULL REFERENCES core.currencies(code),
  notional        numeric(20,2) NOT NULL CHECK (notional > 0),
  rate            numeric(9,6) NOT NULL,
  floating_index  text,                    -- IRS only
  pay_fixed       boolean,
  start_date      date NOT NULL,
  maturity_date   date NOT NULL CHECK (maturity_date > start_date),
  status          text NOT NULL DEFAULT 'IN_APPROVAL' CHECK (status IN ('IN_APPROVAL','ACTIVE','MATURED','REJECTED')),
  accrued         numeric(20,8) NOT NULL DEFAULT 0,
  fair_value      numeric(20,2) NOT NULL DEFAULT 0,
  journal_id      bigint REFERENCES core.journals(id),
  created_by      bigint REFERENCES iam.users(id),
  created_at      timestamptz NOT NULL DEFAULT now(),
  CHECK (kind <> 'IRS' OR (floating_index IS NOT NULL AND pay_fixed IS NOT NULL))
);
CREATE INDEX deals_active_idx ON treasury.deals(maturity_date) WHERE status = 'ACTIVE';

CREATE TABLE fx.margins (
  currency        char(3) PRIMARY KEY REFERENCES core.currencies(code),
  customer_spread numeric(9,6) NOT NULL CHECK (customer_spread >= 0),   -- half-spread, fraction of mid
  treasury_spread numeric(9,6) NOT NULL CHECK (treasury_spread >= 0),
  interest_rate   numeric(9,6) NOT NULL DEFAULT 0,                      -- short rate used for forward points
  annual_vol      numeric(9,6) NOT NULL DEFAULT 0.08
);
CREATE TABLE fx.quotes (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id       bigint NOT NULL REFERENCES iam.users(id),
  sell_currency char(3) NOT NULL REFERENCES core.currencies(code),
  buy_currency  char(3) NOT NULL REFERENCES core.currencies(code),
  sell_amount   numeric(20,2) NOT NULL,
  buy_amount    numeric(20,2) NOT NULL,
  rate          numeric(18,8) NOT NULL,
  expires_at    timestamptz NOT NULL,
  used_at       timestamptz,
  CHECK (sell_currency <> buy_currency)
);
CREATE TABLE fx.deals (
  id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  reference     text NOT NULL UNIQUE,
  kind          text NOT NULL CHECK (kind IN ('SPOT','FORWARD')),
  customer_id   bigint REFERENCES crm.customers(id),
  sell_account_id bigint REFERENCES core.accounts(id),
  buy_account_id  bigint REFERENCES core.accounts(id),
  sell_currency char(3) NOT NULL REFERENCES core.currencies(code),
  buy_currency  char(3) NOT NULL REFERENCES core.currencies(code),
  sell_amount   numeric(20,2) NOT NULL CHECK (sell_amount > 0),
  buy_amount    numeric(20,2) NOT NULL CHECK (buy_amount > 0),
  rate          numeric(18,8) NOT NULL CHECK (rate > 0),
  margin_pln    numeric(20,2) NOT NULL DEFAULT 0,       -- bank's margin against mid at dealing time
  trade_date    date NOT NULL,
  value_date    date NOT NULL,
  status        text NOT NULL CHECK (status IN ('OPEN','SETTLED','FAILED','CANCELLED')),
  journal_id    bigint REFERENCES core.journals(id),
  created_by    bigint REFERENCES iam.users(id),
  created_at    timestamptz NOT NULL DEFAULT now(),
  CHECK (sell_currency <> buy_currency)
);
CREATE INDEX fx_deals_open_idx ON fx.deals(value_date) WHERE status = 'OPEN';

-- ───────────────────────── investment banking ─────────────────────────
CREATE TABLE invest.securities (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  isin        char(12) NOT NULL UNIQUE CHECK (isin ~ '^[A-Z]{2}[A-Z0-9]{9}\d$'),
  ticker      text NOT NULL,
  name        text NOT NULL,
  kind        text NOT NULL CHECK (kind IN ('GOVERNMENT_BOND','TREASURY_BILL','CORPORATE_BOND','EQUITY')),
  issuer      text NOT NULL,
  country     char(2) NOT NULL,
  currency    char(3) NOT NULL REFERENCES core.currencies(code),
  sector      text,
  rating      text,
  risk_weight numeric(4,2) NOT NULL DEFAULT 1,
  hqla_level  text CHECK (hqla_level IN ('L1','L2A','L2B')),
  face_value  numeric(20,2) NOT NULL DEFAULT 1000,
  coupon      numeric(9,6) CHECK (coupon >= 0),
  frequency   int CHECK (frequency IN (0,1,2,4)),
  issue_date  date,
  maturity    date,
  CHECK (kind = 'EQUITY' OR (maturity IS NOT NULL AND coupon IS NOT NULL AND frequency IS NOT NULL))
);
CREATE TABLE invest.prices (
  security_id bigint NOT NULL REFERENCES invest.securities(id),
  price_date  date NOT NULL,
  price       numeric(18,6) NOT NULL CHECK (price > 0),   -- bonds: clean, % of face; equities: per share
  PRIMARY KEY (security_id, price_date)
);
CREATE TABLE invest.portfolios (
  id        bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  code      text NOT NULL UNIQUE,
  name_en   text NOT NULL,
  name_pl   text NOT NULL,
  purpose   text NOT NULL CHECK (purpose IN ('LIQUIDITY','INVESTMENT','TRADING')),
  targets   jsonb NOT NULL DEFAULT '{}'                  -- strategic asset allocation by security kind
);
CREATE TABLE invest.positions (
  portfolio_id bigint NOT NULL REFERENCES invest.portfolios(id),
  security_id  bigint NOT NULL REFERENCES invest.securities(id),
  quantity     numeric(20,4) NOT NULL CHECK (quantity >= 0),
  book_value   numeric(20,2) NOT NULL,                   -- carrying cost in the security's currency
  fair_value_adj numeric(20,2) NOT NULL DEFAULT 0,       -- posted revaluation
  accrued      numeric(20,8) NOT NULL DEFAULT 0,         -- coupon accrued and not yet received
  PRIMARY KEY (portfolio_id, security_id)
);
CREATE TABLE invest.trades (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  reference    text NOT NULL UNIQUE,
  portfolio_id bigint NOT NULL REFERENCES invest.portfolios(id),
  security_id  bigint NOT NULL REFERENCES invest.securities(id),
  side         text NOT NULL CHECK (side IN ('BUY','SELL')),
  quantity     numeric(20,4) NOT NULL CHECK (quantity > 0),
  price        numeric(18,6) NOT NULL CHECK (price > 0),
  gross        numeric(20,2) NOT NULL,
  accrued      numeric(20,2) NOT NULL DEFAULT 0,
  realised_pnl numeric(20,2) NOT NULL DEFAULT 0,
  trade_date   date NOT NULL,
  status       text NOT NULL DEFAULT 'IN_APPROVAL' CHECK (status IN ('IN_APPROVAL','SETTLED','REJECTED')),
  journal_id   bigint REFERENCES core.journals(id),
  created_by   bigint REFERENCES iam.users(id),
  created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX trades_portfolio_idx ON invest.trades(portfolio_id, trade_date);
CREATE TABLE invest.issuances (                -- bonds the bank arranges for its corporate customers
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  reference    text NOT NULL UNIQUE,
  issuer_id    bigint NOT NULL REFERENCES crm.customers(id),
  name         text NOT NULL,
  currency     char(3) NOT NULL REFERENCES core.currencies(code),
  target       numeric(20,2) NOT NULL CHECK (target > 0),
  face_value   numeric(20,2) NOT NULL DEFAULT 1000,
  coupon       numeric(9,6) NOT NULL,
  term_years   int NOT NULL CHECK (term_years BETWEEN 1 AND 30),
  fee_pct      numeric(7,6) NOT NULL DEFAULT 0.0125,
  status       text NOT NULL DEFAULT 'BOOKBUILDING' CHECK (status IN ('BOOKBUILDING','ALLOCATED','SETTLED','WITHDRAWN')),
  security_id  bigint REFERENCES invest.securities(id),
  journal_id   bigint REFERENCES core.journals(id),
  created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE invest.orders (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  issuance_id  bigint NOT NULL REFERENCES invest.issuances(id),
  investor     text NOT NULL,
  account_id   bigint NOT NULL REFERENCES core.accounts(id),
  amount       numeric(20,2) NOT NULL CHECK (amount > 0),
  limit_coupon numeric(9,6),
  allocated    numeric(20,2) NOT NULL DEFAULT 0,
  created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX orders_issuance_idx ON invest.orders(issuance_id);
CREATE TABLE invest.research (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  security_id  bigint REFERENCES invest.securities(id),
  title        text NOT NULL,
  body         text NOT NULL,
  rating       text NOT NULL CHECK (rating IN ('OVERWEIGHT','NEUTRAL','UNDERWEIGHT')),
  target_price numeric(18,6),
  author_id    bigint REFERENCES iam.users(id),
  published_on date NOT NULL
);
