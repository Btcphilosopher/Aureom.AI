# Bank Polski: core banking and financial management system

The operating infrastructure of a bank: a double-entry ledger, the products and payments that post to it, and the treasury, risk, compliance and accounting functions that work from the same figures. The interface is in Polish and English.

**The bank is fictitious and all data is synthetic.** The name, crest, BIC `BPSKPLPX` and sort code `9990` belong to no real institution, and the project has no connection to PKO Bank Polski. Payment systems and market data are simulated; [what is missing before real use](#before-real-use) is listed below.

## Start

```bash
docker compose up --build
```

Then open <http://localhost:8080>. The first start creates about six months of synthetic business (around three minutes). For a small data set that is ready in seconds, start with `BP_SEED_PROFILE=test`.

One container per service, behind the same gateway:

```bash
docker compose -f docker-compose.yml -f deploy/docker-compose.services.yml up --build
```

Without containers (PostgreSQL 16, Python 3.12 or later, Node 22; create the roles as in `deploy/postgres/10-roles.sh`):

```bash
cd backend && pip install -e ".[dev]" && bankpolski migrate && bankpolski seed && bankpolski serve
```

```bash
cd frontend && npm ci && npm run dev
```

### Synthetic users

The password is `BankPolski2026` for everyone. The second factor is required; outside production the sign-in page can fill in the current code.

| Area | Users |
|---|---|
| Management | `ceo` `cfo` `cro` `auditor` |
| Retail and corporate | `head.retail` `advisor` `head.corporate` `corporate.advisor` |
| Lending | `credit.analyst` `credit.officer` |
| Payments | `payments.operator` `payments.supervisor` |
| Markets | `head.treasury` `dealer` `invest.analyst` |
| Risk and compliance | `risk.analyst` `head.compliance` `aml.analyst` |
| Accounting and administration | `accountant` `chief.accountant` `it.admin` `security.officer` |
| Customers | `klient` (private), `firma` (company, enters payments), `firma.prezes` and `firma.finanse` (approve them) |

Each user sees only what the role permits. To see four eyes at work, enter a loan application as `klient`, assess it as `credit.analyst` and decide it as `credit.officer`.

## Structure

```
backend/          Python, FastAPI: 13 services, database migrations, synthetic data, tests
ledger-engine/    Rust: verifies the ledger independently of the services; posts large files
frontend/         TypeScript, React: staff workplace, customer and company banking, tests
analytics/r/      R: credit portfolio analysis
deploy/           gateway, Compose, Kubernetes, monitoring, backups, CI definition
docs/             see below
```

| Document | Content |
|---|---|
| [ARCHITECTURE](docs/ARCHITECTURE.md) | services, how money moves, end of day, approvals |
| [DATABASE](docs/DATABASE.md) | schemas, constraints, isolation, migrations |
| [SECURITY](docs/SECURITY.md) | controls, threat model, open points |
| [PAYMENT-RAILS](docs/PAYMENT-RAILS.md) | the sandbox adapters and how to add a certified one |
| [REGULATORY](docs/REGULATORY.md) | KYC, AML, reports, risk models and their limits |
| [DEPLOYMENT](docs/DEPLOYMENT.md) | environments, configuration, Kubernetes, monitoring |
| [DISASTER-RECOVERY](docs/DISASTER-RECOVERY.md) | backups, restore, incidents in the ledger |

The API describes itself at `/docs` of each service (not in production).

## Tests

```bash
cd backend && python -m pytest -n auto && ruff check .
```

```bash
cd frontend && npm test && npm run build
```

```bash
cd ledger-engine && cargo test
```

The backend tests use a real PostgreSQL and cover ledger balancing, account transactions, payments, interest, amortisation, currency conversion, permissions and database consistency. With the application running, `node frontend/e2e/smoke.mjs` opens every page, every tab and the first records of each list as every user in the table; the roles that see the most, and the customers, in both languages, and `node frontend/e2e/flows.mjs` carries out six complete business processes (this changes the data). Both need Playwright and read the address from `BP_WEB`.

The credit report, in `en` or `pl`:

```bash
Rscript analytics/r/credit_portfolio.R en analytics/out
```

## Before real use

This is a working system, not a licensed or certified one. A bank would still have to supply or do the following.

- **Connections.** Certified adapters for KIR, SWIFT, TARGET, SORBNET and BLIK; an HSM or key management service; a credit bureau; sanctions lists; market prices and curves. Production refuses to start with simulated rails, simulated market data or development keys, and refuses credit assessments without a real bureau.
- **Regulatory filing.** The reports hold the figures and their checks. The authorities' file formats (XBRL-CSV, SIS, XML) need certified converters.
- **PSD2 dynamic linking.** Strong authentication confirms the session for five minutes; the code is not yet bound to the amount and payee of one payment.
- **Simplified calculations.** Capital, LCR and NSFR use a standardised approach with fewer classes than the CRR. Penalty interest on arrears is not calculated, origination fees are recognised at once instead of over the life of the loan, all portfolios are measured at fair value through profit or loss, and input VAT is a cost.
- **Models.** The scorecard, PD and LGD values are plausible assumptions, not estimates from a real portfolio, and need independent validation.
- **Review.** Legal, accounting, penetration and load testing by independent parties.
