"""Payment system adapters.

Every rail implements `Rail`. In this repository all of them are simulators: they build the real message, check the rail's own
rules and return an acknowledgement, but nothing leaves the process. A certified connection (KIR, SWIFT, TARGET, BLIK) is
added by registering an adapter with the same interface through `register`.
"""
import uuid
import xml.etree.ElementTree as ET  # noqa: S405 - used to build messages, never to parse input
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Protocol

from ...shared.config import settings
from ...shared.errors import DomainError
from ...shared.validators import SEPA_COUNTRIES


@dataclass
class Ack:
    accepted: bool
    reference: str
    code: str | None = None  # ISO 20022 external reason code when refused


class Rail(Protocol):
    code: str
    instant: bool                 # settles in the same call
    def validate(self, p: dict, bank: dict | None) -> None: ...
    def build(self, p: dict) -> tuple[str, str]: ...
    def submit(self, p: dict, message: str) -> Ack: ...


# Beneficiary accounts whose last four digits trigger a sandbox outcome.
SANDBOX_OUTCOMES = {"0404": "AC04", "0101": "AC01", "0909": "MS03", "0606": "AG01"}  # closed, incorrect, not specified, forbidden


def pacs008(p: dict, service_level: str, clearing: str) -> str:
    ns = "urn:iso:std:iso:20022:tech:xsd:pacs.008.001.08"
    ET.register_namespace("", ns)

    def el(parent, tag, text=None, **attrs):
        e = ET.SubElement(parent, f"{{{ns}}}{tag}", attrs)
        e.text = None if text is None else str(text)
        return e
    doc = ET.Element(f"{{{ns}}}Document")
    root = el(doc, "FIToFICstmrCdtTrf")
    head = el(root, "GrpHdr")
    el(head, "MsgId", p["reference"])
    el(head, "CreDtTm", datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"))
    el(head, "NbOfTxs", 1)
    inf = el(head, "SttlmInf")
    el(inf, "SttlmMtd", "CLRG" if clearing else "INDA")
    if clearing:
        el(el(inf, "ClrSys"), "Prtry", clearing)
    tx = el(root, "CdtTrfTxInf")
    ids = el(tx, "PmtId")
    el(ids, "InstrId", p["reference"])
    el(ids, "EndToEndId", p["reference"])
    el(ids, "UETR", str(uuid.uuid5(uuid.NAMESPACE_URL, p["reference"])))
    el(el(el(tx, "PmtTpInf"), "SvcLvl"), "Cd", service_level)
    el(tx, "IntrBkSttlmAmt", p["amount"], Ccy=p["currency"])
    el(tx, "IntrBkSttlmDt", p["execute_on"])
    el(tx, "ChrgBr", {"SHA": "SHAR", "OUR": "DEBT", "BEN": "CRED"}[p["charge_bearer"]])
    el(el(tx, "Dbtr"), "Nm", p["debtor_name"][:140])
    el(el(el(tx, "DbtrAcct"), "Id"), "IBAN", p["debtor_iban"])
    el(el(el(tx, "DbtrAgt"), "FinInstnId"), "BICFI", settings().bank_bic)
    if p["creditor_bic"]:
        el(el(el(tx, "CdtrAgt"), "FinInstnId"), "BICFI", p["creditor_bic"])
    el(el(tx, "Cdtr"), "Nm", p["creditor_name"][:140])
    acct = el(el(tx, "CdtrAcct"), "Id")
    if p["creditor_iban"][:2].isalpha():
        el(acct, "IBAN", p["creditor_iban"])
    else:
        el(el(acct, "Othr"), "Id", p["creditor_iban"])
    el(el(tx, "RmtInf"), "Ustrd", p["title"])
    ET.indent(doc)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(doc, encoding="unicode")


def elixir_line(p: dict) -> str:
    """Domestic credit transfer record in the comma-separated layout used between Polish banks and their customers."""
    def q(s):
        return '"' + str(s).replace('"', "'").replace("|", " ")[:140] + '"'
    kind = {"TAX": "71", "SOCIAL_INSURANCE": "51"}.get(p["kind"], "51")
    return ",".join(["110", p["execute_on"].strftime("%Y%m%d"), str(int(p["amount"] * 100)), p["debtor_iban"][4:12], "0", q(p["debtor_iban"][2:]), q(p["creditor_iban"][2:]),
                     q(p["debtor_name"]), q(p["creditor_name"]), "0", p["creditor_iban"][4:12], q(p["title"]), '""', '""', q(kind), q(p["reference"])])


class Simulated:
    instant = False
    currencies: set[str] | None = None
    maximum: Decimal | None = None

    def validate(self, p, bank):
        if self.currencies and p["currency"] not in self.currencies:
            raise DomainError("RAIL_CURRENCY", rail=self.code)
        if self.maximum and p["amount"] > self.maximum:
            raise DomainError("RAIL_LIMIT", rail=self.code, limit=self.maximum)

    def submit(self, p, message):
        code = SANDBOX_OUTCOMES.get((p["creditor_iban"] or "")[-4:])
        return Ack(code is None, f"{self.code[:3]}{uuid.uuid4().hex[:13].upper()}", code)


class Elixir(Simulated):
    """KIR Elixir: three clearing sessions each business day."""
    code, currencies, maximum = "ELIXIR", {"PLN"}, Decimal(1_000_000)
    sessions = ("10:30", "14:30", "17:30")

    def validate(self, p, bank):
        super().validate(p, bank)
        if not p["creditor_iban"].startswith("PL"):
            raise DomainError("RAIL_UNREACHABLE_BANK", rail=self.code)

    def build(self, p):
        return "ELIXIR-110", elixir_line(p)


class ExpressElixir(Simulated):
    code, instant, currencies, maximum = "EXPRESS_ELIXIR", True, {"PLN"}, Decimal(100_000)

    def validate(self, p, bank):
        super().validate(p, bank)
        if not bank or not bank["express_elixir"]:
            raise DomainError("RAIL_UNREACHABLE_BANK", rail=self.code)

    def build(self, p):
        return "pacs.008.001.08", pacs008(p, "URGP", "EXPRESS")


class Blik(Simulated):
    code, instant, currencies, maximum = "BLIK", True, {"PLN"}, Decimal(20_000)

    def build(self, p):
        return "pacs.008.001.08", pacs008(p, "URGP", "BLIK")


class Sepa(Simulated):
    code, currencies, maximum = "SEPA", {"EUR"}, Decimal("999999999.99")

    def validate(self, p, bank):
        super().validate(p, bank)
        if p["creditor_iban"][:2] not in SEPA_COUNTRIES:
            raise DomainError("RAIL_UNREACHABLE_BANK", rail=self.code)

    def build(self, p):
        return "pacs.008.001.08", pacs008(p, "SEPA", "ST2")


class Swift(Simulated):
    code = "SWIFT"

    def validate(self, p, bank):
        super().validate(p, bank)
        if not p["creditor_bic"]:
            raise DomainError("INVALID_BIC")

    def build(self, p):
        return "pacs.008.001.08", pacs008(p, "NURG", "")


class Target(Simulated):
    """TARGET Services (T2 RTGS): high-value euro payments settled individually."""
    code, instant, currencies = "TARGET", True, {"EUR"}

    def validate(self, p, bank):
        super().validate(p, bank)
        if p["creditor_iban"][:2] not in SEPA_COUNTRIES:
            raise DomainError("RAIL_UNREACHABLE_BANK", rail=self.code)

    def build(self, p):
        return "pacs.008.001.08", pacs008(p, "URGP", "TGT")


class Sorbnet(Simulated):
    """SORBNET (RTGS of Narodowy Bank Polski): zloty payments above the Elixir limit, settled individually."""
    code, instant, currencies = "SORBNET", True, {"PLN"}

    def validate(self, p, bank):
        super().validate(p, bank)
        if not p["creditor_iban"].startswith("PL"):
            raise DomainError("RAIL_UNREACHABLE_BANK", rail=self.code)

    def build(self, p):
        return "pacs.008.001.08", pacs008(p, "URGP", "SORBNET")


_registry: dict[str, Rail] = {}


def register(rail: Rail):
    _registry[rail.code] = rail


def get(code: str) -> Rail:
    if not _registry and settings().payment_rails == "simulated":
        for cls in (Elixir, ExpressElixir, Blik, Sepa, Swift, Target, Sorbnet):
            register(cls())
    if code not in _registry:
        raise DomainError("RAIL_NOT_CONFIGURED", rail=code)
    return _registry[code]
