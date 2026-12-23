# Deployment

## Environments

| | Development | Test | Production |
|---|---|---|---|
| `BP_ENV` | `development` | `test` | `production` |
| Data | synthetic | synthetic | real |
| Payment systems, market data | simulated | simulated | certified adapters |
| Keys | in the repository | vault | HSM or KMS |
| Where | one machine | own cluster | own cluster |

In production the services check their configuration at the start and stop with a list of problems if a development setting is left.

## Configuration

| Variable | Meaning |
|---|---|
| `BP_DATABASE_URL` | database, role `bp_app` |
| `BP_OWNER_DATABASE_URL` | database, role `bp_owner`; only for migrations |
| `BP_REDIS_URL` | Redis for rate limits and events |
| `BP_SERVICE` | one service; empty for all |
| `BP_POOL_SIZE` | connections per process, default 10 |
| `BP_KMS_PROVIDER`, `BP_MASTER_KEY`, `BP_INDEX_KEY` | encryption; keys are 32 bytes in base64 |
| `BP_PAYMENT_RAILS`, `BP_MARKET_DATA`, `BP_EXTENSIONS` | the bank's adapters, see [PAYMENT-RAILS](PAYMENT-RAILS.md) |
| `BP_SESSION_MINUTES`, `BP_SESSION_IDLE_MINUTES`, `BP_STEP_UP_MINUTES` | session lifetimes |
| `BP_CORS_ORIGINS` | address of the web interface |
| `FORWARDED_ALLOW_IPS` | who may state the client address; `*` only when nothing but the gateway can connect |

## One machine

```bash
docker compose --profile monitoring up --build
```

The web interface is on port 8080, Prometheus on 9090 and Grafana on 3000. Everything listens on the local machine only.

## Kubernetes

`deploy/k8s/base` holds the thirteen services, gateway, worker, ledger engine, jobs and network policies. The overlays add what differs. The network plugin has to support network policies.

```bash
kubectl apply -k deploy/k8s/overlays/development
```

```bash
kubectl -n bankpolski port-forward service/gateway 8080:80
```

The development overlay expects images with the tag `dev`, as `docker compose build` creates them, and brings its own PostgreSQL and Redis.

`base/services.yaml` is written by `deploy/k8s/generate.py`. Change the template there.

## Test and production

1. Build the images, scan them and push them to the registry of the bank. Enter names and digests in the overlay.
2. Create PostgreSQL 16 (synchronous replica, WAL archive) and Redis. Run `deploy/postgres/10-roles.sh` once as administrator. Allow about 500 connections: 13 services with up to 6 copies of 5 connections, and the jobs.
3. Store the secrets in the vault under the names in `secrets.yaml`. The External Secrets operator copies them.
4. Replace the example addresses: host name, registry, database network and, for production, the networks of the payment systems and the HSM.
5. Install the adapters of the bank in an image derived from `bankpolski/backend` and name the module in `BP_EXTENSIONS`.
6. Apply the overlay. An old migration job has to go first, because jobs cannot be changed:

```bash
kubectl -n bankpolski delete job migrate --ignore-not-found
```

```bash
kubectl apply -k deploy/k8s/overlays/production
```

7. Initialise the empty database once. The command prints the first passwords of two people, an administrator and a security officer. From then on each change of rights needs both.

```bash
kubectl -n bankpolski exec deploy/core -- bankpolski bootstrap
```

8. Load chart details, products, rates and securities of the bank before opening. Synthetic data is not available in production.

## Updates and going back

Services are replaced one copy at a time. Migrations run before them and have to fit the old version too, so that the previous image can be used again at any time. There are no downward migrations: a wrong migration is corrected by a new one.

## Backups

The job `backup` runs every six hours and encrypts for a certificate. Create the pair once, keep the private key offline, and give the certificate to the cluster:

```bash
openssl req -x509 -newkey rsa:4096 -keyout backup-key.pem -out backup.pem -days 3650 -subj "/CN=Bank Polski backup"
```

```bash
kubectl -n bankpolski create configmap backup-certificate --from-file=backup.pem
```

The certificate in the development overlay is for trying it out; its key is not in the repository.

## Monitoring

Each service publishes `/metrics` and logs one JSON line per request with its number, without personal data. The gateway does not pass `/metrics` on. `deploy/monitoring` contains the Prometheus configuration, the alerts and a Grafana dashboard. The two alerts to route to a person at any hour are `LedgerDifference` and `ServiceDown`.

## What was tested

- Compose: both layouts were started. The interface tests and the six business processes passed against one container per service.
- Backup and restore ran against that installation, and the restored ledger was verified.
- Kubernetes: a Kubernetes 1.34 API server accepted all three overlays, including the restricted pod security level. **They have not run in a complete cluster yet.** The first installation in the test environment has to confirm scheduling, network policies, ingress and volumes.
- The CI definition in `deploy/ci/bank-polski.yml` has not run on GitHub. To use it, copy it to `.github/workflows/`.
