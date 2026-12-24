# POLSKI FREIGHT

**Polski transport. Europejski zasięg.** · *Polish logistics. European reach.*

A freight exchange and transport management system for the Polish market and its European
corridors, by POLSKI TECHNOLOGIES. Polish is the default language; everything is also in English.

A manufacturer publishes a consignment, carriers quote, the manufacturer accepts, a dispatcher
assigns a vehicle and a driver, the customer follows the shipment, and finance invoices and
reconciles the payment. One test performs exactly that on the real screens.

![Dashboard and live map](documentation/images/overview.png)

| Offers and matching | Pricing engine |
|---|---|
| ![Offers and matching](documentation/images/matches.png) | ![Pricing](documentation/images/pricing.png) |

| Shipment, in English | Driver's phone |
|---|---|
| ![Shipment](documentation/images/shipment.png) | <img src="documentation/images/driver.png" width="300" alt="Driver's jobs"> |

> **Demonstration data and simulated integrations.** The companies, people, vehicles, prices and
> tax numbers of the demo market are invented and labelled as such in the app. Customs (NCTS),
> eCMR, payments and factoring are simulations: their references begin with `SIM-` and have no
> legal effect. See [Integrations](documentation/INTEGRATIONS.md).

## Start the server

Needs Docker with Compose.

```bash
infrastructure/make-env.sh
```

```bash
PF_SIMULATE_TELEMATICS=true docker compose -f infrastructure/compose.yaml --profile demo up --build
```

- API and its interactive reference: <http://localhost:8000/docs>
- Public tracking page: <http://localhost:8000/track>

Sign in with one of the [demo accounts](documentation/DEMO.md), for example `przewoznik@demo.example`
with the password `Demo-Freight-2026`.

## Start the app

The Android and desktop apps are the same Compose Multiplatform application. JDK 21 is needed, and
the Android SDK for the APK.

```bash
cd android && ./gradlew :desktop:run
```

```bash
cd android && ./gradlew :app:assembleDebug
```

The APK is written to `android/app/build/outputs/apk/debug/app-debug.apk`. On an emulator it finds
the server on the development machine by itself; elsewhere enter the address under *Serwer* on the
sign-in screen. Release builds are described in [Deployment](documentation/DEPLOYMENT.md#apps).

## What is where

| Folder | Contents |
|---|---|
| `android/` | Kotlin: `app` (Android), `desktop`, `ui`, `maps`, `tracking`, `navigation`, `localisation`, `data` (Ktor, Room), `domain`, `core` |
| `backend/` | Python: FastAPI, one package per business area |
| `services/` | Rust `route_engine` and `matching_engine`; Python `notification_engine` (background worker) |
| `database/` | Migrations, reference data, demo market |
| `tests/` | API, business-rule, security and performance tests |
| `infrastructure/` | Docker, TLS gateway, monitoring |

## Documentation

- [Demo accounts and a guided tour](documentation/DEMO.md)
- [Architecture](documentation/ARCHITECTURE.md)
- [Business rules](documentation/BUSINESS_RULES.md): matching, pricing, driving time, money
- [API](documentation/API.md)
- [Integrations](documentation/INTEGRATIONS.md): what is real, what is simulated
- [Security and compliance](documentation/SECURITY.md)
- [Deployment and operation](documentation/DEPLOYMENT.md)
- [Development and tests](documentation/DEVELOPMENT.md)

## Before real use

This is a complete working application, not an approved commercial service. It still needs:

- **Contracts with authorised providers** for customs, eCMR, payments and factoring.
- **Legal and tax review**, in particular of the VAT rules, terms and privacy notices.
- **Real rates.** Fuel prices, tolls, exchange rates and distances are planning values. There is no
  live traffic, fuel-station or exchange-rate feed.
- **Signing keys** for the Android release and an independent security test.
