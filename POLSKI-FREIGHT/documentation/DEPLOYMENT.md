# Deployment and operation

## Server

Create the secrets once. An existing file is never overwritten.

```bash
infrastructure/make-env.sh
```

For a public server set `PF_DOMAIN` in `infrastructure/.env` to a name that points to it. Caddy then
obtains the certificate.

```bash
docker compose -f infrastructure/compose.yaml --profile public --profile monitoring up --build --detach
```

Create the first administrator:

```bash
docker compose -f infrastructure/compose.yaml run --rm api python -m database.seed --reference-admin you@example.com
```

Without the profile `demo`, only roles, places, tax and fee rules and planning rates are loaded. Do not
load the demo into a real installation: its accounts have a published password.

| Setting | Meaning |
|---|---|
| `PF_PORT` | Local port of the API, 8000 |
| `PF_SIMULATE_TELEMATICS` | Moves demo vehicles. Never touches vehicles with real devices |
| `PF_MAP_TILE_URL` | Raster tiles, optional |
| `PF_SMTP_HOST`, `_PORT`, `_USER`, `_PASSWORD`, `_FROM` | E-mail, optional |

In production the server refuses to start with development secrets.

## Operation

- `/health` checks the database, Redis and both engines. `/metrics` is for Prometheus only; the gateway
  blocks it. Logs are JSON, one line per request with its id.
- Alert rules are in `infrastructure/prometheus/alerts.yml`. Prometheus needs an Alertmanager to send them.
- **Back up** the database, the `documents` volume and `.env` together:

```bash
docker compose -f infrastructure/compose.yaml exec -T database pg_dump -U polski -Fc polski_freight > polski-freight.dump
```

- To update, fetch the new version and run `up --build` again. Migrations run before the API starts.
- API, engines and worker keep no state and can run several times. PostgreSQL, Redis and the document
  directory must be shared.

## Apps

<a id="apps"></a>

**Android.** The debug APK permits unencrypted connections to the development machine only. A release
needs the HTTPS address of the server:

```bash
cd android && ./gradlew :app:assembleRelease -Pfreight.server=https://freight.example.com
```

The result, `app/build/outputs/apk/release/app-release-unsigned.apk`, must be signed with your own key
before it can be installed:

```bash
apksigner sign --ks polski-freight.jks --out polski-freight.apk app-release-unsigned.apk
```

**Desktop.** Builds a package for the system it runs on (deb, dmg or msi):

```bash
cd android && ./gradlew :desktop:packageDistributionForCurrentOS
```

`POLSKI_FREIGHT_SERVER` sets the server address, `POLSKI_FREIGHT_HOME` the data folder.
