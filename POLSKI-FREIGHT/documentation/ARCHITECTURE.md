# Architecture

```
 Android · desktop (Compose Multiplatform)      browser: /track
            │ REST, WebSocket                        │
            ▼                                        ▼
        gateway (Caddy, TLS) ──────────────► api (FastAPI) ──► route_engine (Rust)
                                              │   │   └──────► matching_engine (Rust)
                                              │   └──► Redis: rate limits, live events
                                              ▼
                        worker (Python) ──► PostgreSQL + PostGIS, encrypted document store
```

## Decisions

**One API, separated by business area.** Contracts, shipments and invoices change together and must
not disagree, so they share one database transaction. Each package in `backend/` owns its routes and
rules. What is computation only (routes, matching) runs in separate stateless Rust services.

**The engines have no fallback.** If one is unreachable, the API answers `503 engine_unavailable`
instead of estimating silently.

**One set of screens.** The Android app and the desktop app differ only in file picker, secure
storage and map renderer. Layouts adapt to width. Below 840 dp, tables turn into cards.

**Maps work offline.** Country outlines (Natural Earth, public domain) and the planning network are
bundled. Android draws with MapLibre, the browser page with MapLibre GL, the desktop with Compose.
Raster tiles are optional (`PF_MAP_TILE_URL`), because public OpenStreetMap servers do not permit
this use.

**Offline work for drivers.** Lists are kept in Room. A status report made without a connection is
stored and sent later, in order. The event carries the time of arrival; its note states when the driver reported it. A
report that no longer fits the shipment is refused by the server.

## Data

UUID keys, amounts as `numeric`, times in UTC with each place's own time zone. The main tables:

| Area | Tables |
|---|---|
| Identity | companies, shippers, carriers, users, company_accounts, roles, permissions, refresh_tokens |
| Market | cargo_listings, vehicle_availability, freight_offers, offer_events, match_proposals, matching_rules, rate_cards, freight_contracts, freight_orders |
| Transport | shipments, shipment_events, routes, route_stops, gps_positions, transport_documents, customs_records |
| Resources | locations, vehicles, maintenance_records, drivers, driver_documents, duty_records, warehouses, warehouse_bookings, stock_units |
| Money | invoices, invoice_lines, payments, expenses, fee_rules, marketplace_fees, tax_rules, fx_rates, fuel_prices |
| Trust | carrier_ratings, disputes, dispute_evidence, audit_logs, notifications |

The migrations in `database/migrations` are authoritative. Offer events, shipment events, duty records and the audit trail
are append-only: triggers refuse changes and deletions.

## Concurrency

Accepting an offer locks the listing and the shipper's credit; assigning locks vehicle and driver.
Two people accepting at once therefore get one contract and one refusal. The tests cover this.

## Background work

The worker sends notifications, closes expired listings, runs automatic matching and deletes data past
its retention period. Each job takes a database lock, so several workers can run side by side.

## Known limits

- The network contains major corridors with rounded distances entered by hand. It is for planning and
  pricing, **not navigation**. The driver opens an ordinary navigation app from the job.
- Vehicle positions come from telematics gateways only. The phone does not report its own location.
- Rail, port and distribution centre locations are for orientation; rail and sea transport are not
  planned.
- The demand forecast and price model learn from the platform's own history. With demo data they
  describe the demo only. Each states its measured error next to the result.
- The assistant recognises a set of question types in Polish and English by rules. It uses no external
  language model and has no access to any action.
