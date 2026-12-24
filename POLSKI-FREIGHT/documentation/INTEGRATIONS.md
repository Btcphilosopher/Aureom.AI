# Integrations

| Area | State | To make it real |
|---|---|---|
| Customs, NCTS transit | **Simulated** | Customs representative or PUESC/NCTS access; implement `CustomsGateway` |
| eCMR | **Simulated** | A certified eCMR provider; implement `EcmrProvider` |
| Payment requests | **Simulated**, no money moves | Payment institution; implement `PaymentProvider` |
| Factoring | **Simulated** | Contract with a factor; implement `Factor` |
| CMR as PDF | Real draft, marked as a draft | Must be signed on paper or replaced by an eCMR |
| Telematics | Real signed endpoint; demo vehicles are simulated | Gateway that sends positions |
| Bank statements | Real CSV import | – |
| E-mail | Real, once SMTP is configured | `PF_SMTP_*` |
| Map tiles | Optional | A tile provider whose terms permit the use |
| Exchange rates, fuel, tolls | Planning values in the database | A rate source |
| Traffic, fuel stations | Not available; the app says so | A data provider |

The adapters are in `backend/integrations/registry.py`. Each returns a receipt with `simulated`. Only
a real adapter may set it to `false`.

**A simulated receipt is never treated as acceptance.** A simulated customs submission gets the status
"submitted (simulation)". An official MRN can be entered only by a person who received it, and the entry
is recorded in the audit trail.
