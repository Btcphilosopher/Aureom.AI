# API

The running server describes every endpoint, field and answer at `/docs`, and as OpenAPI at
`/openapi.json`. Everything is below `/api/v1`.

## Session

```bash
curl -s localhost:8000/api/v1/auth/login -H 'Content-Type: application/json' -d '{"email":"zaladowca@demo.example","password":"Demo-Freight-2026"}'
```

Send the `access_token` as `Authorization: Bearer …`. It lasts 15 minutes; `POST /auth/refresh`
exchanges the refresh token for a new pair. Every refresh token works once. Using an old one again ends
the session. If two-factor sign-in is on, `/auth/login` answers `mfa_required` until `mfa_code` is sent.

## Areas

| Path | Purpose |
|---|---|
| `/auth`, `/companies` | Accounts, colleagues, verification, credit, data export and erasure |
| `/cargo`, `/capacity`, `/offers`, `/contracts` | Exchange and negotiation |
| `/matching` | Suggestions, proposals, standing rules |
| `/pricing`, `/routes` | Quotes, simulation, route comparison, tours |
| `/shipments`, `/documents`, `/customs`, `/disputes` | Transport from order to completion |
| `/fleet`, `/drivers`, `/warehouses` | Resources |
| `/finance` | Invoices, payments, statements, profitability, VAT |
| `/analytics`, `/dashboard`, `/map` | Figures, forecast, assistant |
| `/admin`, `/audit`, `/tax-rules`, `/notifications` | Operation |
| `/public/track/{reference}` | Tracking without an account |

## Conventions

- Times are ISO 8601 with an offset. Amounts are numbers with a separate currency code.
- `Accept-Language: pl` or `en` selects the language of messages. Polish is the default.
- Errors: `{"code", "message", "detail"}`. Programs should use `code`. For
  `validation_error`, `detail` lists each `field` and its `problem`.
- A record of another company answers `404`, as if it did not exist.

## Live events

Connect to `/ws` and send the access token as the first message. Events contain only what changed; the
client then fetches it. Tokens never appear in the address.

## Signed endpoints

`POST /telematics/positions` and `POST /finance/provider-webhook` expect `X-Signature`: the HMAC-SHA256
of the raw body in hexadecimal, with `PF_TELEMATICS_SECRET` or `PF_PAYMENT_WEBHOOK_SECRET` as the key.
Repeated deliveries change nothing.
