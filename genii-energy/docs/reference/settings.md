<!-- Written by `genii-energy reference`. Change the code, not this page. -->

# Settings

Read from the environment or from a file `.env` in the folder where the program starts.

| Variable | Default | Meaning |
|---|---|---|
| `GENII_ENERGY_ENV` | `local` | production: a secret key is required and cookies are sent over HTTPS only. |
| `GENII_ENERGY_HOME` | `.genii-energy` | Database file, encryption key and reports of a local installation. |
| `GENII_ENERGY_HOST` | `127.0.0.1` | Address the server listens on. 0.0.0.0 makes it reachable from other computers. |
| `GENII_ENERGY_PORT` | `8440` | Port the server listens on. |
| `GENII_ENERGY_CORS_ORIGINS` |  | JSON list of other web addresses whose pages may call the API. Normally empty. |
| `GENII_ENERGY_DATABASE_URL` |  | SQLAlchemy URL. Empty: SQLite in the home folder. |
| `GENII_ENERGY_REDIS_URL` |  | Wakes workers and open pages sooner. Nothing depends on it. |
| `GENII_ENERGY_SECRET_KEY` |  | Fernet key for stored credentials. In production it must be set; locally one is made in the home folder. |
| `GENII_ENERGY_SESSION_HOURS` | `12` | How long a sign-in lasts. |
| `GENII_ENERGY_SECURE_COOKIES` |  | Send the session cookie over HTTPS only. Empty: yes in production. |
| `GENII_ENERGY_TRUSTED_HOSTS` |  | JSON list of host names the server answers to. Empty: any. |
| `GENII_ENERGY_PROXY` |  | Address of a reverse proxy in front of the server. Its X-Forwarded headers are then believed; nobody else's are. |
| `GENII_ENERGY_WORKERS` | `1` | Worker processes that `serve` starts. 0 when workers run on their own. |
| `GENII_ENERGY_INLINE` | `False` | Run jobs in the request instead of a worker. For tests and notebooks. |
| `GENII_ENERGY_LEASE_SECONDS` | `900` | After this time without a sign of life from its worker, a job is given to another one. |
| `GENII_ENERGY_PARALLEL` | `0` | Processes that calculate the independent steps of a demonstration side by side. 0: up to three, one fewer than the processors. 1: one after the other in the worker itself. |
| `GENII_ENERGY_LANGUAGE_MODEL` | `auto` | auto: use Claude when the SDK is installed and finds a credential. |
| `GENII_ENERGY_ANTHROPIC_MODEL` | see `config.py` | Model that interprets instructions when Claude is used. |
| `GENII_ENERGY_GENII_FINANCE_URL` |  | Address of GENII FINANCE. Empty: shown as not configured. |
| `GENII_ENERGY_GENII_ENTERPRISE_URL` |  | Address of GENII ENTERPRISE. Empty: shown as not configured. |
| `GENII_ENERGY_CONNECTOR_TIMEOUT` | `30.0` | Seconds to wait for an outside data source. |
