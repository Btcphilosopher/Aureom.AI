# Architecture

```mermaid
flowchart LR
  B[Browser: staff, customers, companies] --> G[Gateway: TLS, rate limits, routing]
  G --> S[13 services, Python]
  S -->|bp_app: cannot write the ledger directly| P[(PostgreSQL)]
  S --> R[(Redis: rate limits)]
  W[Worker] --> P
  W -->|events| Q[(Redis stream)]
  L[Ledger engine, Rust] -->|recomputes| P
  M[Prometheus, Grafana] --> S
  M --> L
```

## Services

One code base and one image. `BP_SERVICE` selects the service a process runs; without it one process runs all of them. The boundary is the same in both cases: a router and a database schema for each.

| Service | Paths under `/api/v1` | Responsibility |
|---|---|---|
| identity | `identity` | sign-in, second factor, sessions, roles, approvals, audit trail |
| core | `core` | business date, journals, end of day, integrity |
| accounts | `accounts` | accounts, cards, statements, restrictions, interest and fees |
| payments | `payments` | payments, rails, standing orders, direct debits, bulk files |
| lending | `lending`, `corporate` | applications, assessment, loans, arrears; trade finance, merchant banking |
| treasury | `treasury` | position, curves, money market, swaps, maturities |
| fx | `fx` | rates, quotes, spot and forward deals, exposure |
| investment | `investments` | securities, portfolios, orders, issuance, research |
| compliance | `compliance` | KYC, AML, sanctions, regulatory reports, GDPR, open banking consents |
| risk | `risk` | ECL, VaR, stress tests, limits, capital, liquidity |
| accounting | `accounting` | statements, adjustments, invoices, bank reconciliation, periods |
| customer | `customers`, `portal`, `organisation` | customer records, online banking, branches and staff |
| reporting | `reporting` | dashboards and scheduled reports |

**The services share one database.** This is deliberate. A payment debits an account, posts a journal, records a fee and writes an audit record, and all of it has to happen or none of it. One transaction guarantees that; separate databases would need sagas and a reconciliation for every process. The price is that the database is the common point of failure and that schema changes are released together.

## How money moves

There is one way: the database function `core.post_journal`. The services cannot write to journals, entries or balances themselves; their database role lacks the right.

1. The function takes a journal with an idempotency key. If the key is known, it returns the first result and posts nothing.
2. It locks the balances concerned in a fixed order, so two transfers in opposite directions cannot block each other.
3. It checks restrictions, currency and available funds, then writes the entries and the balances.
4. When the transaction commits, constraint triggers check again that every journal balances per currency and in PLN.

Entries are never changed or deleted. A mistake is corrected by `core.reverse_journal`, which posts the mirror image and links the two. At the end of the day `core.seal_ledger` stores a hash over the day's entries and the previous seal, so a later change becomes visible.

- **Currencies** meet in a position account (GL 1610): a conversion balances in each currency separately, and the open position is the balance of that account.
- **Busy internal accounts** are spread over 16 partial balances, so that payments do not queue for the same row.
- **Money** is `numeric` in the database, `Decimal` in Python and a string in JSON. It is never a binary floating-point number.

The Rust ledger engine does not trust any of this. It reads the entries, recomputes all balances, hashes and seals, and reports any difference to the monitoring.

## Approvals

An action above a limit, a credit decision, a change of rights or an accounting adjustment is stored as a request and carried out when enough authorised people have agreed. The request contains the complete operation, so what was approved is what is executed. A database trigger refuses a vote by the person who made the request. Company customers have the same mechanism with their own rules.

The credit assessment calculates a score and a recommendation. It never decides: a loan can only be created by an approved request.

## End of day

`bankpolski eod`, or Administration > End of day. Every step has its own transaction and is recorded in it, so a run that stops continues where it stopped and no step is applied twice.

Closing covers the last clearing session, interest on deposits, cards, loans and treasury deals, valuation of securities and derivatives, arrears and provisions, monthly fees and capitalisation at the end of a month, currency revaluation, balance snapshots and the seal. Then the next business day opens: reports, rates, maturities, standing orders, scheduled payments and instalments.

Interest for a weekend is posted on the business day before it. When a month ends on that weekend, the days of the new month fall into the old one.

## Events

Services write events into `audit.outbox` in the same transaction as the change. The worker moves them to the Redis stream `bankpolski.events`. Delivery is at least once: consumers ignore an `id` they have already seen.

## Interface

React without a component library. All texts come from dictionaries that hold both languages side by side; the tests fail when one is missing or when the database allows a code that has no name. Selecting Polish also changes dates, numbers and amounts, for input as well as output. What a user may see is decided by the API; the interface only hides what would be refused.
