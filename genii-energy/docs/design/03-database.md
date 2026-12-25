# 3. Database schema

PostgreSQL in production, SQLite on one computer. Alembic owns the schema. Quantities are stored in the internal unit
system and the column name carries the unit (`p_max_mw`, `length_km`); time series carry the unit in the row's series.

| Group | Tables |
|---|---|
| Identity | `organisations`, `users`, `memberships` (role per organisation), `sessions`, `audit_records` |
| Models | `energy_models`, `model_versions` (immutable document, SHA-256, parent, author), `approvals`, `scenarios` |
| Assets | `assets` with one row per component of each model's current version, and a typed table for each kind: `substations`, `buses`, `transmission_lines`, `transformers`, `interconnectors`, `generators`, `wind_farms`, `solar_arrays`, `storage_units`, `electrolysers`, `hydrogen_stores`, `pipelines`, `loads` (industrial sites are loads with a sector and an industry), `hydrogen_nodes`, `distribution_networks`, `grid_connections`, `shunts`, `switches` |
| Studies | `study_runs` (state, inputs, model version and hash, engine, result, checks, timing), `demonstrations` |
| Work | `jobs` (what a worker has to do, with lease and attempts), `changes` (what open pages should read again) |
| Series | `series` (quantity, unit, mode, source, model, asset), `measurements` (series, time, value, quality) |
| Market and weather | rows in `series`, with `market_products` for region, currency, delivery period and product |
| Operations | `maintenance_records`, `operational_events`, `emission_factors`, `documents`, `reports` |
| Integration | `connectors` (configuration, encrypted credential, last test), `ingestions` (request, rows, quality, provenance) |
| Conversation | `conversations`, `messages` (instruction, twelve-stage trace, version and runs it produced) |

**The asset tables are a projection.** The model document is the authority. Committing a version rewrites its asset rows in
the same transaction, so SQL always describes the current version and nothing can be edited behind the model's back.

**Isolation.** Every table with customer data has `organisation_id`. The repository is built for one organisation and adds
the condition to every query; a test creates two organisations and tries every route of one with the identifiers of the
other.

**Constraints that carry meaning**: `series.mode` and `series.source` are `NOT NULL` with a check on the four modes;
`model_versions` rows are never updated; `audit_records` form a hash chain.
