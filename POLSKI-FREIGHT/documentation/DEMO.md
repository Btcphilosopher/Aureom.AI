# Demo market

Everything here is synthetic. Company names contain "Demo", vehicle registrations and tax numbers are
deliberately invalid, and vehicle positions are marked "Symulacja GPS".

The market has 21 companies, 63 vehicles and drivers, 10 warehouses and about 270 shipments between
Warsaw, Gdańsk, Poznań, Wrocław, Kraków, Łódź, Katowice, Berlin, Prague, Amsterdam and others. Dates
are relative to the day it is loaded.

## Accounts

The password is always `Demo-Freight-2026`.

| E-mail | Who | Workspace |
|---|---|---|
| `zaladowca@demo.example` | Furniture factory, shipping manager | Shipper |
| `przewoznik@demo.example` | Carrier, manager | Carrier |
| `dyspozytor@demo.example` | Same carrier, dispatcher | Dispatcher |
| `kierowca@demo.example` | Same carrier, driver | Driver |
| `ksiegowosc@demo.example` | Same carrier, accountant | Finance |
| `spedytor@demo.example` | Freight forwarder | Forwarder |
| `magazyn@demo.example` | Warehouse operator | Warehouse |
| `admin@demo.example` | Platform administrator | Administrator |
| `nowy@demo.example` | New carrier, not yet verified | Carrier; cannot trade |

There are also `zaladowca2` to `zaladowca7` and `przewoznik2` to `przewoznik10`.

## From publication to payment

1. **Shipper:** *Giełda transportowa → Opublikuj ładunek*. Warsaw to Berlin, 12 000 kg.
2. **Carrier:** find it on the exchange and *Złóż ofertę*.
3. **Shipper:** *Moje ładunki*, open it, compare the offers, *Przyjmij ofertę*. The contract is
   concluded and a shipment number is issued.
4. **Dispatcher:** open the shipment, *Przydziel pojazd i kierowcę*. An unsuitable or busy vehicle or
   driver is refused with the reason.
5. **Driver:** *Oznacz: Odebrano*, *W transporcie*, *W miejscu dostawy*, *Dostarczono*, then
   *Dodaj potwierdzenie dostawy*. Without a connection the reports are queued and sent later.
6. **Customer:** *Śledź przesyłkę* on the sign-in screen or `/track` in a browser, with the number
   only. Neither price, goods nor companies are shown.
7. **Accountant:** open the shipment, *Wystaw fakturę*; then *Finanse → Płatności → Importuj wyciąg CSV*.
   A statement line that names the invoice settles it.

```csv
date;amount;currency;title;reference
2026-12-24;1 377,60;EUR;Zapłata <invoice number>;BANK-0001
```

## The examples from the product brief

- **Pricing:** *Kalkulator stawek* opens with Warsaw–Berlin: 575 km, €1,150, €2.00/km, cost €850,
  contribution €300.
- **Forwarding margin:** `spedytor`, *Finanse → Rentowność*: 1800 − 1250 − 250 − 50 = €250.
- **Commission:** `admin`, *Administracja → Przychody platformy*: 3% of €1,500 = €45.

## Load it again

The demo refuses to load twice. To start afresh with Docker, remove the volumes. **This deletes the
database and all documents of this installation.**

```bash
docker compose -f infrastructure/compose.yaml --profile demo down --volumes
```
