# Database

PostgreSQL 16, with one schema per area. The migrations in `backend/bankpolski/migrations` are the full definition.

| Schema | Content |
|---|---|
| `core` | accounts, GL accounts, journals, entries, balances, holds, cards, interest, seals, end-of-day runs |
| `payments` | payments, their events and messages, batches, standing orders, mandates, BLIK, bank directory |
| `lending`, `corporate` | products, applications, assessments, loans, schedules, provisions; trade finance, mandates |
| `treasury`, `fx`, `invest` | counterparties, curves, deals; rates, quotes; securities, portfolios, orders, trades |
| `crm` | customers, individuals, companies, owners, financial statements, messages, cases |
| `compliance`, `risk` | KYC, screenings, alerts, reports, consents, data requests; limits, scenarios, runs, incidents |
| `accounting`, `reporting` | periods, adjustments, invoices, bank statements, daily balances; generated reports |
| `iam`, `org`, `audit` | users, roles, sessions, approvals; branches, employees, tasks; audit records, outbox |

## What the database itself guarantees

These rules hold even if a service has a bug.

| Rule | Mechanism |
|---|---|
| Every journal balances, per currency and in PLN | constraint triggers on journals and entries, checked at commit |
| Journals, entries, seals, audit records and payment events do not change | triggers refuse update, delete and truncate; the service role has no right to |
| Only `core.post_journal` writes the ledger | privileges; the function runs with the rights of the owner |
| Nothing is posted into a closed period | trigger on journals |
| Nobody approves their own request | trigger on votes |
| A customer becomes verified only through a KYC decision by a person | trigger on customers |
| The audit trail has no gaps or later changes | each record holds the hash of the one before |

## Isolation

| Work | Level | Why |
|---|---|---|
| Posting and all other changes | `READ COMMITTED` with explicit row locks | Balances are locked in the order of their ids before they are checked. The check therefore sees the current value, and deadlocks cannot arise from the order. |
| Decisions on one record (approval, quote, payment, KYC) | `SELECT … FOR UPDATE` on that record | The second of two simultaneous decisions sees the first. |
| Reports made of several queries | `REPEATABLE READ READ ONLY` | All figures come from the same moment. |
| Outbox | `FOR UPDATE SKIP LOCKED` | Several workers never take the same event. |

`SERIALIZABLE` is not used. It would protect the same rules at the price of repeated transactions on busy accounts. The tests run concurrent transfers against one account to show that it cannot be overdrawn.

Lock waits end after 10 seconds and statements after 120. A repeated request with the same `Idempotency-Key` returns the first result.

## Roles

`bp_owner` owns the schema and is used only by migrations and backups. `bp_app` is used by the services: it can read and write ordinary tables, cannot delete except in two places, and cannot change permissions, the chart of accounts or the ledger.

All services use the same role. A role for each service, limited to its own schemas, would be stricter; it requires moving the shared operations into functions like `core.post_journal`.

## Migrations

`bankpolski migrate` applies new files in order and stores a checksum of each. An applied file must never be edited: the command stops if its content has changed. Add a new file instead. Keep changes compatible with the running version (add a column first, remove the old one a release later), because old and new services run side by side during an update.

## Synthetic data

`bankpolski seed` creates branches, staff, customers, loans, securities and about six months of transactions by calling the same functions as the services, then closes every business day with the normal end of day. The books therefore balance for the same reason they would in operation. `--profile test` is a small version. Both refuse to run in production. The clock times of the past transactions are filled in afterwards.
