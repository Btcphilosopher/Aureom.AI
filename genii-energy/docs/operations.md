# Operations

How to run GENII Energy for more than one person. For one computer, the four commands in the [README](../README.md) are enough.

## Parts

| Part | Task | Needed |
|---|---|---|
| Server | Pages, API, sign-in, announcements of changes | yes |
| Workers | Studies, instructions, reports, imports. Any number, on any machine that reaches the database | at least one |
| Database | Everything that is kept: SQLite for one computer, PostgreSQL for several people | yes |
| Redis | Wakes workers and open pages at once, without it they ask the database several times a second | no |
| Home folder | The encryption key and the SQLite file of a local installation | local only |

Models, results, reports and uploaded documents are in the database. There is no other state to look after.

## With Docker

```bash
cp .env.example .env
```

```bash
docker compose build
```

```bash
docker run --rm genii-energy genii-energy key
```

Put the key and a database password of your choice into `.env`, then start everything and create the first administrator:

```bash
docker compose up -d --wait
```

```bash
docker compose exec server genii-energy setup
```

The server listens on http://127.0.0.1:8440, on this computer only. Cookies are sent over HTTPS only. Browsers usually accept
them on `127.0.0.1` without HTTPS; if yours does not, set `GENII_ENERGY_SECURE_COOKIES=false` while you try things out.

More workers: `docker compose up -d --scale worker=4`. A worker uses `WORKER_THREADS` processor cores (2) and, while it
calculates, roughly 1 GB of memory; a demonstration starts up to three more processes in its worker.

## Without Docker

```bash
.venv/bin/pip install ".[all]"
```

Set at least these in the environment or in `.env` (all settings: [reference/settings.md](reference/settings.md)):

```ini
GENII_ENERGY_ENV=production
GENII_ENERGY_SECRET_KEY=...            # from: genii-energy key
GENII_ENERGY_DATABASE_URL=postgresql+psycopg://genii:...@db.example.org/genii
GENII_ENERGY_REDIS_URL=redis://...     # optional
```

`genii-energy serve --workers 2` starts the server with two workers that end with it. To run them apart, use
`genii-energy serve --workers 0` and as many `genii-energy worker` as you like, each under your service manager. Both end
cleanly on SIGTERM; a worker finishes what it is doing first.

The pages must have been built before the package is installed (`cd frontend && npm ci && npm run build`). Without them the
server still answers the API.

## HTTPS and the reverse proxy

The server speaks HTTP. Put a proxy with a certificate in front, and tell the server who it is:

```ini
GENII_ENERGY_PROXY=10.0.0.5
GENII_ENERGY_TRUSTED_HOSTS=["energy.example.org","127.0.0.1"]
```

`X-Forwarded-For` and `X-Forwarded-Proto` are believed from that address only. Without this setting every visitor seems to
come from the proxy, and the limit on sign-in attempts would be shared by all. The proxy must pass WebSocket upgrades for
`/api/ws`, keep the `Host` header, and allow bodies of 32 MB. For nginx:

```nginx
location / {
    proxy_pass http://127.0.0.1:8440;
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $remote_addr;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection "upgrade";
    proxy_read_timeout 120s;
    client_max_body_size 32m;
}
```

## Database and migrations

The server brings the database to the current schema when it starts. To do it by hand, or to look first:

```bash
genii-energy migrate --check
```

```bash
genii-energy migrate
```

Start one server first after an update, and workers and further servers once it is healthy. The compose file does so.
Migrations are in `src/genii_energy/db/migrations/versions`. After a change of the tables in `db/tables.py`,
`genii-energy migrate --new "what changed"` writes one; read it before you commit it.

## Backup

Two things, kept apart from each other:

1. **The database.** `docker compose exec -T postgres pg_dump -U genii -Fc genii > genii.dump`, or `pg_dump` against your own
   server. For a local installation, copy `.genii-energy/` while the server is stopped.
2. **The secret key.** Stored credentials of data sources and the secrets of second factors are encrypted with it. Without
   it everything else in the backup is readable, but sources need their keys again and people a new second factor.

Restore into an empty database with `pg_restore -U genii -d genii`, start with the same key, and look at
**Administration → Audit**: its check says whether the chain of records is complete.

## Queue

A job belongs to a worker for `GENII_ENERGY_LEASE_SECONDS`, renewed while it calculates. If the worker dies, another one takes
the job when the lease ends, at most three times. A run can be cancelled while it waits and while it calculates.

| Sign | Look at |
|---|---|
| Runs stay *queued* | Is a worker running, and does it use the same `GENII_ENERGY_DATABASE_URL`? |
| Everything is slow | Threads times workers should not exceed the processor cores. `OMP_NUM_THREADS` sets the first |
| *The worker was lost three times* | Usually memory. The log of the system says whether it ended the worker |
| `GET /api/health` fails | The database does not answer |

## Outside data

A source shows *not configured* until an administrator has switched it on and a test from this installation has succeeded.
The server and the workers need HTTPS access to the hosts in [reference/data-sources.md](reference/data-sources.md).

**The connectors have been tested against recorded answers in the format that each service documents, not against the live
services**, because the machine they were written on could not reach them. Test each source under **Data and Integrations**
before you rely on it. If a service has changed its format, the import fails with a message and stores nothing.

`GENII_ENERGY_GENII_FINANCE_URL` and `GENII_ENERGY_GENII_ENTERPRISE_URL` connect the two sister systems. They are empty, and
the adapters say *not configured*. Results are sent there only when a person asks for it. There is no function that trades.

## Interpreting instructions with Claude

Without a key, built-in rules interpret instructions, on your own machine and at no cost. With `ANTHROPIC_API_KEY` set, Claude
does two things:

- It translates an instruction into the same commands as the rules. For that it receives the instruction, the names, kinds and
  identifiers of the components of the open model, and the last study with its inputs.
- It words the reply from the stored results. A reply with a number that is not in the record is thrown away, and the reply
  written by the engines is shown instead.

It never supplies a result: studies run in the engines either way. If Claude cannot be reached, the rules take over and the
page says so. `GENII_ENERGY_LANGUAGE_MODEL=off` switches it off for good.

## Security

- Passwords have at least 12 characters and are stored with scrypt. Six wrong attempts lock an account for 15 minutes. An
  organisation can require a second factor (authenticator app) of everybody.
- Roles: viewer, engineer, reviewer, administrator. Every read and write is limited to the organisation of the sign-in.
- Session cookies are `HttpOnly`, `SameSite=Strict` and, in production, HTTPS only. Writes from other sites are refused.
- Pages run under a strict content security policy and load nothing from elsewhere. The one exception is `/api/docs`.
- Changes, sign-ins, reviews and exports go into an audit record. Each entry carries a hash of the one before, so that a
  removed or altered entry shows.
- Credentials of data sources are encrypted and never sent back to a browser.
- Nothing here is connected to grid control. Keep it on the office side of the boundary to operational networks.

## Update

```bash
git pull && docker compose build && docker compose up -d --wait
```

Make a backup first. Going back to an older programme after a migration needs the backup from before it.
