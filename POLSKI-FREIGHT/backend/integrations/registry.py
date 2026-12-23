import secrets
from decimal import Decimal
from typing import Protocol

from pydantic import BaseModel


class Receipt(BaseModel):
    reference: str
    simulated: bool
    message_pl: str
    message_en: str


class CustomsGateway(Protocol):
    def submit_transit(self, record: dict) -> Receipt: ...


class EcmrProvider(Protocol):
    def issue(self, shipment_reference: str, note: dict) -> Receipt: ...


class PaymentProvider(Protocol):
    def request_payment(self, invoice_number: str, amount: Decimal, currency: str) -> Receipt: ...


class Factor(Protocol):
    def offer(self, invoice_number: str, amount: Decimal, currency: str) -> Receipt: ...


def _simulated(prefix: str, polish: str, english: str) -> Receipt:
    return Receipt(
        reference=f"SIM-{prefix}-{secrets.token_hex(5).upper()}",
        simulated=True,
        message_pl=f"SYMULACJA: {polish}",
        message_en=f"SIMULATION: {english}",
    )


class SimulatedNcts:
    def submit_transit(self, record: dict) -> Receipt:
        return _simulated(
            "NCTS",
            "zgłoszenie nie trafiło do organów celnych; numer MRN nie został nadany.",
            "the declaration was not sent to customs and no MRN was assigned.",
        )


class SimulatedEcmr:
    def issue(self, shipment_reference: str, note: dict) -> Receipt:
        return _simulated(
            "ECMR",
            "elektroniczny list przewozowy nie został zarejestrowany.",
            "no electronic consignment note was registered.",
        )


class SimulatedPayments:
    def request_payment(self, invoice_number: str, amount: Decimal, currency: str) -> Receipt:
        return _simulated("PAY", "żadne środki nie zostały pobrane.", "no money was moved.")


class SimulatedFactor:
    def offer(self, invoice_number: str, amount: Decimal, currency: str) -> Receipt:
        return _simulated(
            "FAC", "faktura nie została przekazana faktorowi.", "the invoice was not assigned to a factor."
        )


customs: CustomsGateway = SimulatedNcts()
ecmr: EcmrProvider = SimulatedEcmr()
payments: PaymentProvider = SimulatedPayments()
factoring: Factor = SimulatedFactor()
