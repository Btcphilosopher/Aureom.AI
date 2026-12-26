# @{title}

@{tables|length} tables, an HTTP API over them, and migrations for PostgreSQL and SQLite.

[Schema and diagram](docs/schema.md)

## Use

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e "python[dev]"
export DATABASE_URL=postgresql://user@localhost/@{pkg}     # default: a local SQLite file
@{dist} migrate
@{dist} seed      # optional: a few invented rows
@{dist} serve     # http://127.0.0.1:8200/docs
```

Every table has the same five operations:

| Request | Effect |
|---|---|
| `GET /@{tables[0].name}?limit=100&offset=0` | List rows; any column works as a filter |
| `POST /@{tables[0].name}` | Create |
| `GET`, `PUT`, `DELETE /@{tables[0].name}/{id}` | Read, replace, delete |

Duplicates and links to missing rows are answered with 409, values that break a rule with 422.

## Change the schema

Add a new file to both `migrations/` folders and adjust `models.py`. Never edit a migration that has been applied: the checksum is compared, and a changed one is refused.

## Test

```bash
python -m pytest python
```

The tests run on both databases. PostgreSQL is started temporarily when it is installed, or taken from `TEST_DATABASE_URL`; otherwise that half is reported as skipped.

## Before you rely on it

- The API has no authentication and listens on this computer only.
- Columns and relationships were derived from a short description. Check the assumptions in [docs/schema.md](docs/schema.md) with the people who know the business.
