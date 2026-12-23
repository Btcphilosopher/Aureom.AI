# Payment systems

No adapter in this repository has a connection to a payment system. Each one is a simulator that checks the rules of its system, builds the message and returns an answer. Nothing leaves the process.

| Rail | Currency | Limit | Settlement |
|---|---|---|---|
| Elixir | PLN | 1,000,000 | three sessions on business days |
| Express Elixir | PLN | 100,000 | immediate |
| BLIK | PLN | 20,000 | immediate |
| SORBNET | PLN | above 1,000,000 | immediate, one by one |
| SEPA | EUR | 999,999,999.99 | sessions |
| TARGET | EUR | none | immediate, one by one |
| SWIFT | all others | none | sessions |

SORBNET was added to the list of the specification, because domestic payments above PLN 1 million cannot use Elixir. The limits are configuration of the simulator, not a statement about current scheme rules.

## A payment

| Status | Meaning |
|---|---|
| `HELD` | the beneficiary resembles an entry on a sanctions list; compliance decides |
| `PENDING_APPROVAL` | waits for the signatories of the company, or for the bank from PLN 1 million |
| `SCHEDULED` | has a later date |
| `ACCEPTED` | booked: the account is debited, the amount is in the clearing account GL 2210 |
| `SENT` | the payment system has taken it |
| `SETTLED` | paid from the bank's account with the system; GL 2210 is cleared |
| `REJECTED`, `CANCELLED` | ended before it was booked |
| `FAILED`, `RETURNED` | refused by the system or sent back; the booking is reversed |

The balance of GL 2210 is what the bank still owes to the payment systems. Screening for sanctions happens before the booking and can stop a payment. AML monitoring happens after it and raises an alert for an analyst.

## Testing failures

The last four digits of the beneficiary account choose the answer of the simulator:

| Digits | Answer |
|---|---|
| `0404` | AC04 account closed |
| `0101` | AC01 wrong account |
| `0909` | MS03 no reason given |
| `0606` | AG01 transaction not allowed |

## Adding a certified connection

1. Write a module that implements `Rail` from `services/payments/rails.py`: `validate`, `build` and `submit`. `submit` returns an `Ack` with the reference of the system or an ISO 20022 reason code. It has to be safe to repeat with the same payment reference.
2. Call `rails.register(YourRail())` when the module is imported. With `BP_PAYMENT_RAILS=certified` no simulator is loaded, so payments over a rail without an adapter are refused.
3. Install the module in the image and set `BP_EXTENSIONS=your_module` and `BP_PAYMENT_RAILS=certified`.

```python
from bankpolski.services.payments import rails

class KirElixir(rails.Elixir):
    def submit(self, p, message):
        answer = kir_gateway.send(message, reference=p["reference"])   # mTLS, signature from the HSM
        return rails.Ack(answer.accepted, answer.reference, answer.reason)

rails.register(KirElixir())
```

Certification also needs the session files, returns and recalls of the scheme, its message signatures and its test cases. The message built here is a correct `pacs.008` in structure, but it was not tested against any scheme's validation service.

The same module can register an HSM with `shared.crypto.register_key_provider(...)` and a credit bureau with `services.lending.assessment.register_bureau(...)`.
